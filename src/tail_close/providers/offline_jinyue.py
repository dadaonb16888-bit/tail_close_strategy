"""本地离线行情数据提供者（金玥 / Tushare 衍生，位于数据根目录）。

数据布局（由 Phase 0 实测确认）：
    {root}/A股分钟数据/1m_price_zip/{year}.zip    成员名 YYYYMMDD.parquet（1 分钟，241 根/股）
    {root}/A股分钟数据/1d_price.zip               成员名 1d_price/YYYYMMDD.parquet（日线）

口径要点（见 docs/DATA_AUDIT.md）：
    - 时间戳标签 = 区间结束，每交易日 241 根（沪深）
    - volume 单位 = 股，amount 单位 = 元
    - 北交所默认排除（exclude_bse=True）
    - 停牌在分钟侧表现为"241 根全 0 且 OHLC=前收"，日线侧整段缺失
    - 无涨跌停价、无停牌 flag、无收盘竞价明细、无订单队列
"""
from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path

import pandas as pd

from tail_close.data.sessions import (
    IN_SCOPE_BOARDS,
    BarTimestampConvention,
    board_of,
)

DEFAULT_ROOT = Path(os.getenv("TAIL_CLOSE_DATA_ROOT", r"D:\BaiduNetdiskDownload\股票"))


class OfflineDataset:
    def __init__(
        self,
        root: Path | str = DEFAULT_ROOT,
        minute_dir: Path | None = None,
        daily_zip: Path | None = None,
        exclude_bse: bool = True,
    ) -> None:
        self.root = Path(root)
        self.minute_dir = Path(minute_dir) if minute_dir else self.root / "A股分钟数据" / "1m_price_zip"
        self.daily_zip = Path(daily_zip) if daily_zip else self.root / "A股分钟数据" / "1d_price.zip"
        self.exclude_bse = exclude_bse
        self._zip_cache: dict[str, zipfile.ZipFile] = {}

    # ------------------------------------------------------------ 基础
    def available(self) -> bool:
        return self.minute_dir.exists() and self.daily_zip.exists()

    def _zip(self, path: Path) -> zipfile.ZipFile:
        key = str(path)
        if key not in self._zip_cache:
            self._zip_cache[key] = zipfile.ZipFile(path)
        return self._zip_cache[key]

    def minute_years(self) -> list[int]:
        if not self.minute_dir.exists():
            return []
        return sorted(int(p.stem) for p in self.minute_dir.glob("*.zip") if p.stem.isdigit())

    def minute_days(self, year: int) -> list[str]:
        zp = self.minute_dir / f"{year}.zip"
        if not zp.exists():
            return []
        return sorted(
            m.rsplit("/", 1)[-1][:-8] for m in self._zip(zp).namelist() if m.endswith(".parquet")
        )

    def daily_days(self) -> list[str]:
        if not self.daily_zip.exists():
            return []
        names = self._zip(self.daily_zip).namelist()
        return sorted(m.rsplit("/", 1)[-1][:-8] for m in names if m.endswith(".parquet"))

    # ------------------------------------------------------------ 读取
    def _read_member(self, zp: Path, member: str) -> pd.DataFrame:
        z = self._zip(zp)
        return pd.read_parquet(io.BytesIO(z.read(member)))

    def load_minute_day(self, day: str, year: int | None = None) -> pd.DataFrame:
        year = year or int(day[:4])
        zp = self.minute_dir / f"{year}.zip"
        df = self._read_member(zp, f"{day}.parquet")
        out = self._standardize_minute(df)
        return self._apply_scope(out)

    def load_minute_tail(
        self, day: str, year: int | None = None, start_clock: str = "14:20", end_clock: str = "15:00"
    ) -> pd.DataFrame:
        """只返回尾盘切片时段的标准化分钟数据（供回测/因子面板使用，避免标准化全天 120 万行）。"""
        year = year or int(day[:4])
        zp = self.minute_dir / f"{year}.zip"
        raw = self._read_member(zp, f"{day}.parquet")
        raw.columns = [c.lower() for c in raw.columns]
        if "trade_time" in raw.columns:
            clock = raw["trade_time"].astype(str).str.slice(11, 16)
            lo, hi = start_clock, end_clock
            raw = raw[(clock >= lo) & (clock <= hi)]
        elif "timestamp" in raw.columns:
            ts = pd.to_datetime(raw["timestamp"])
            mins = ts.dt.hour * 60 + ts.dt.minute
            lo_h, lo_m = (int(x) for x in start_clock.split(":"))
            hi_h, hi_m = (int(x) for x in end_clock.split(":"))
            raw = raw[(mins >= lo_h * 60 + lo_m) & (mins <= hi_h * 60 + hi_m)]
        out = self._standardize_minute(raw)
        return self._apply_scope(out)

    def load_daily_day(self, day: str) -> pd.DataFrame:
        df = self._read_member(self.daily_zip, f"1d_price/{day}.parquet")
        out = df.copy()
        out.columns = [c.lower() for c in out.columns]
        if "security_id" not in out.columns and "code" in out.columns:
            out = out.rename(columns={"code": "security_id"})
        if "volume" not in out.columns and "vol" in out.columns:
            out = out.rename(columns={"vol": "volume"})
        out["security_id"] = out["security_id"].astype(str)
        out["trade_date"] = out["date"].astype(str) if "date" in out.columns else day
        out["trade_date"] = out["trade_date"].str.replace("-", "", regex=False)
        out["source"] = "offline_jinyue"
        return self._apply_scope(out)

    def load_minute_prefix(
        self, day: str, year: int | None = None, end_clock: str = "14:30"
    ) -> pd.DataFrame:
        """只返回 09:30..end_clock 的分钟数据，用于全天累计 VWAP 等 as-of 因子。

        先在原始表上按时间字符串过滤再标准化，避免对尾盘之后的数据做任何处理。
        """
        year = year or int(day[:4])
        zp = self.minute_dir / f"{year}.zip"
        raw = self._read_member(zp, f"{day}.parquet")
        raw.columns = [c.lower() for c in raw.columns]
        if "trade_time" in raw.columns:
            clock = raw["trade_time"].astype(str).str.slice(11, 16)
            raw = raw[clock <= end_clock]
        elif "timestamp" in raw.columns:
            ts = pd.to_datetime(raw["timestamp"])
            mins = ts.dt.hour * 60 + ts.dt.minute
            h, m = (int(x) for x in end_clock.split(":"))
            raw = raw[mins <= h * 60 + m]
        out = self._standardize_minute(raw)
        return self._apply_scope(out)

    def load_minute_at_clocks(
        self, day: str, year: int | None = None, clocks: list[str] | tuple[str, ...] | set[str] = ()
    ) -> pd.DataFrame:
        """只返回指定时钟标签的分钟 bar（用于 T+1 多个退出时点）。"""
        year = year or int(day[:4])
        zp = self.minute_dir / f"{year}.zip"
        raw = self._read_member(zp, f"{day}.parquet")
        raw.columns = [c.lower() for c in raw.columns]
        wanted = set(clocks)
        if not wanted:
            return self._standardize_minute(raw.iloc[0:0])
        if "trade_time" in raw.columns:
            clock = raw["trade_time"].astype(str).str.slice(11, 16)
            raw = raw[clock.isin(wanted)]
        elif "timestamp" in raw.columns:
            raw = raw[pd.to_datetime(raw["timestamp"]).dt.strftime("%H:%M").isin(wanted)]
        out = self._standardize_minute(raw)
        return self._apply_scope(out)

    def load_minute_range(self, start: str, end: str) -> pd.DataFrame:
        frames = []
        for year in self.minute_years():
            for day in self.minute_days(year):
                if start <= day <= end:
                    frames.append(self.load_minute_day(day, year))
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    # ------------------------------------------------------------ 标准化
    def _standardize_minute(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        out.columns = [c.lower() for c in out.columns]
        if "security_id" not in out.columns:
            for cand in ("code", "ts_code", "symbol"):
                if cand in out.columns:
                    out = out.rename(columns={cand: "security_id"})
                    break
        if "timestamp" not in out.columns:
            for cand in ("trade_time", "trade_datetime", "datetime"):
                if cand in out.columns:
                    out = out.rename(columns={cand: "timestamp"})
                    break
        if "timestamp" not in out.columns and "date" in out.columns:
            out = out.rename(columns={"date": "timestamp"})
        if "volume" not in out.columns and "vol" in out.columns:
            out = out.rename(columns={"vol": "volume"})
        out["timestamp"] = pd.to_datetime(out["timestamp"])
        if "trade_date" not in out.columns:
            if "date" in out.columns:
                out["trade_date"] = out["date"].astype(str).str.replace("-", "", regex=False)
            else:
                out["trade_date"] = out["timestamp"].dt.year.astype(str) + out["timestamp"].dt.month.astype(str).str.zfill(2) + out["timestamp"].dt.day.astype(str).str.zfill(2)
        out["trade_date"] = out["trade_date"].astype(str).str.replace("-", "", regex=False)
        out["security_id"] = out["security_id"].astype(str)
        # 按唯一代码映射，避免对千万级逐行 Python 调用 board_of
        uniq = pd.unique(out["security_id"])
        board_map = {s: board_of(s).value for s in uniq}
        out["board"] = out["security_id"].map(board_map).astype("category")
        out["convention"] = BarTimestampConvention.INTERVAL_END.value
        out["source"] = "offline_jinyue"
        return out

    def _apply_scope(self, df: pd.DataFrame) -> pd.DataFrame:
        if not self.exclude_bse or df.empty:
            return df
        if "board" in df.columns:
            keep = df["board"].map(lambda b: b in {x.value for x in IN_SCOPE_BOARDS})
            return df[keep].copy()
        ids = pd.unique(df["security_id"])
        keep_ids = {s for s in ids if board_of(s) in IN_SCOPE_BOARDS}
        if len(keep_ids) == len(ids):
            return df
        return df[df["security_id"].isin(keep_ids)].copy()

    # ------------------------------------------------------------ 能力声明
    def capabilities(self) -> dict:
        return {
            "minute_bar": True,
            "daily_bar": True,
            "adj_factor": True,
            "limit_price": False,       # 需从 股票全量数据.zip 补
            "suspension_flag": False,   # 只能靠 241 根全 0 推断
            "call_auction_detail": False,
            "order_queue": False,
            "post_close_fixed_price": False,
            "bars_per_day_sse_szse": 241,
            "exclude_bse": self.exclude_bse,
        }

    def summarize_coverage(self) -> dict:
        years = self.minute_years()
        return {
            "root": str(self.root),
            "minute_years": years,
            "minute_days_total": sum(len(self.minute_days(y)) for y in years),
            "daily_days_total": len(self.daily_days()),
        }