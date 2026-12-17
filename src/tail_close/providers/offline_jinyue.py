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
            out["trade_date"] = out["timestamp"].dt.strftime("%Y%m%d")
        out["trade_date"] = out["trade_date"].astype(str).str.replace("-", "", regex=False)
        out["security_id"] = out["security_id"].astype(str)
        out["board"] = out["security_id"].map(lambda s: board_of(s).value)
        out["convention"] = BarTimestampConvention.INTERVAL_END.value
        out["source"] = "offline_jinyue"
        return out

    def _apply_scope(self, df: pd.DataFrame) -> pd.DataFrame:
        if not self.exclude_bse or df.empty:
            return df
        return df[df["security_id"].map(lambda s: board_of(s) in IN_SCOPE_BOARDS)].copy()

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
