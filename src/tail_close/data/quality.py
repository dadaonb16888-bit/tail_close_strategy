"""数据质量检查（Phase 0 第 10-11 项）。

所有检查都是"判定型"，返回 CheckResult(status, metrics, notes)，不做静默修复。
status 取值：PASS / SKIP / FAIL。SKIP 表示条件不足无法判定（禁止当成 PASS）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

REQUIRED_COLUMNS = {
    "trade_date",
    "timestamp",
    "security_id",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
}


@dataclass
class CheckResult:
    name: str
    status: str  # PASS / SKIP / FAIL
    metrics: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.status not in {"PASS", "SKIP", "FAIL"}:
            raise ValueError(f"非法状态 {self.status}")


def validate_schema(df: pd.DataFrame, required: set[str] | None = None) -> CheckResult:
    required = required or REQUIRED_COLUMNS
    missing = sorted(required - set(df.columns))
    if missing:
        return CheckResult("schema", "FAIL", {"missing": missing}, [f"缺少列: {missing}"])
    return CheckResult("schema", "PASS", {"columns": len(df.columns)}, [])


def check_duplicate_keys(df: pd.DataFrame) -> CheckResult:
    dup = int(df.duplicated(subset=["security_id", "timestamp"]).sum())
    status = "PASS" if dup == 0 else "FAIL"
    notes = [] if dup == 0 else [f"(security_id, timestamp) 重复 {dup} 行"]
    return CheckResult("duplicate_keys", status, {"duplicates": dup}, notes)


def check_bars_per_security(df: pd.DataFrame, expected: int = 241) -> CheckResult:
    counts = df.groupby("security_id").size()
    bad = counts[counts != expected]
    status = "PASS" if bad.empty else "FAIL"
    notes = [] if bad.empty else [f"{len(bad)} 只股票 bar 数不等于 {expected}"]
    return CheckResult(
        "bars_per_security",
        status,
        {"securities": int(counts.size), "bad": int(bad.size), "min": int(counts.min()), "max": int(counts.max())},
        notes,
    )


def check_ohlc(df: pd.DataFrame) -> CheckResult:
    o, h, l, c = (pd.to_numeric(df[k], errors="coerce") for k in ("open", "high", "low", "close"))
    bad_high = (h < o) | (h < c) | (h < l)
    bad_low = (l > o) | (l > c)
    bad_rows = int((bad_high | bad_low).sum())
    status = "PASS" if bad_rows == 0 else "FAIL"
    notes = [] if bad_rows == 0 else [f"{bad_rows} 行 OHLC 关系非法"]
    return CheckResult("ohlc", status, {"bad_rows": bad_rows}, notes)


def check_nonpositive_flow(df: pd.DataFrame) -> CheckResult:
    v = pd.to_numeric(df["volume"], errors="coerce")
    a = pd.to_numeric(df["amount"], errors="coerce")
    bad = int(((v < 0) | (a < 0)).sum())
    status = "PASS" if bad == 0 else "FAIL"
    return CheckResult("nonpositive_flow", status, {"negatives": bad}, [] if bad == 0 else [f"量额为负 {bad} 行"])


def check_zero_volume_price_move(df: pd.DataFrame) -> CheckResult:
    """volume=0 但价格发生变动 → 说明填充 bar 被写进了假价格。"""
    v = pd.to_numeric(df["volume"], errors="coerce").fillna(0)
    o = pd.to_numeric(df["open"], errors="coerce")
    c = pd.to_numeric(df["close"], errors="coerce")
    bad = int(((v == 0) & (o.notna()) & (c.notna()) & (c != o)).sum())
    status = "PASS" if bad == 0 else "FAIL"
    notes = [] if bad == 0 else [f"{bad} 行零成交量却价格变动（疑似填充 bar 造假）"]
    return CheckResult("zero_volume_price_move", status, {"bad_rows": bad}, notes)


@dataclass
class Reconciliation:
    status: str  # PASS / SKIP / FAIL
    metrics: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.status not in {"PASS", "SKIP", "FAIL"}:
            raise ValueError(f"非法状态 {self.status}")


def reconcile_minute_vs_daily(
    minute_df: pd.DataFrame,
    daily_amount: float | None,
    daily_volume: float | None,
    tol: float = 1e-3,
) -> Reconciliation:
    """分钟合计 vs 日线。

    规则：
      - minute 为空 → SKIP
      - 日线缺失 / 为 0 → **SKIP**（不得判 PASS，否则会把缺口洗成合格）
      - 偏离 ≤ tol → PASS；否则 FAIL
    """
    if minute_df.empty:
        return Reconciliation("SKIP", {"reason": "empty"})

    m_amount = float(pd.to_numeric(minute_df["amount"], errors="coerce").fillna(0).sum())
    m_volume = float(pd.to_numeric(minute_df["volume"], errors="coerce").fillna(0).sum())

    if not daily_amount or not daily_volume:
        return Reconciliation(
            "SKIP",
            {
                "reason": "日线成交额/成交量为 0 或缺失，无法对账",
                "daily_amount": float(daily_amount or 0.0),
                "daily_volume": float(daily_volume or 0.0),
                "minute_amount": m_amount,
                "minute_volume": m_volume,
            },
            ["缺日线时不得用分钟数据反推日线值"],
        )

    amt_diff = (m_amount - float(daily_amount)) / float(daily_amount)
    vol_diff = (m_volume - float(daily_volume)) / float(daily_volume)
    ok = abs(amt_diff) <= tol and abs(vol_diff) <= tol
    metrics = {
        "minute_amount": m_amount,
        "daily_amount": float(daily_amount),
        "amount_diff_pct": amt_diff,
        "minute_volume": m_volume,
        "daily_volume": float(daily_volume),
        "volume_diff_pct": vol_diff,
    }
    if ok:
        return Reconciliation("PASS", metrics, [])
    notes = []
    if abs(amt_diff) > tol:
        notes.append(f"成交额偏离 {amt_diff:.4%}（>{tol:.2%}），疑似单位不一致")
    if abs(vol_diff) > tol:
        notes.append(f"成交量偏离 {vol_diff:.4%}（>{tol:.2%}），疑似单位不一致")
    return Reconciliation("FAIL", metrics, notes)


def auction_profile(minute_df: pd.DataFrame, clocks: tuple[str, ...] = ("14:58", "14:59", "15:00")) -> dict:
    """统计尾盘集合竞价相关分钟的非零成交占比。"""
    t = minute_df["timestamp"].dt.strftime("%H:%M")
    out = {}
    for c in clocks:
        seg = minute_df[t == c]
        vol = pd.to_numeric(seg["volume"], errors="coerce").fillna(0)
        out[c] = {
            "securities": int(len(seg)),
            "nonzero": int((vol > 0).sum()),
            "nonzero_share": float((vol > 0).mean()) if len(seg) else None,
        }
    return out


def summarize(results: list[CheckResult]) -> dict:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return {"counts": counts, "failed": [r.name for r in results if r.status == "FAIL"]}