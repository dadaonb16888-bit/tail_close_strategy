"""Acceptance tests for the two follow-up cases on 8ba69f9."""
import pandas as pd
import pytest

from tail_close.backtest.engine import CostModel
from tail_close.backtest.ledger import PortfolioLedger
from tail_close.data.universe import suspension_flags


def test_missing_morning_cannot_be_fixed_by_another_symbol():
    frame = pd.DataFrame({
        "security_id": ["A", "A", "B"],
        "volume": [100, 0, 0],
        "timestamp": ["2024-01-02 09:30", "2024-01-02 14:30", "2024-01-02 14:30"],
    })

    def complete(data):
        flags = suspension_flags(data, cutoff="14:30").set_index("security_id")
        return bool(flags.loc["B", "volume_window_complete"])

    assert not complete(frame[frame.security_id == "B"])
    assert not complete(frame)


def split_replay(adj):
    book = PortfolioLedger(CostModel(0, 0, 0, 0, 0), initial_cash=10000)
    book.open_positions("20240102", ["A"], {"A": 10}, None, 10000,
                        entry_volume={"A": 10000}, entry_adj={"A": 1})
    book.record_nav("20240102", {"A": 10})
    book.try_close("20240103", {"A": 5}, {"A": True}, exit_adj=adj)
    book.record_nav("20240103", {"A": 5})
    book.try_close("20240104", {"A": 5}, None, exit_adj={"A": 2})
    book.record_nav("20240104", {"A": 5})
    assert book.cash == pytest.approx(10000)
    return book.nav_frame().set_index("trade_date")


def test_complete_split_has_no_drawdown():
    nav = split_replay({"A": 2})
    assert nav.equity.tolist() == pytest.approx([10000] * 3)


@pytest.mark.parametrize("adj", [None, {}], ids=["missing_column", "missing_symbol"])
def test_missing_split_cannot_publish_false_daily_returns(adj):
    nav = split_replay(adj)
    # Accept corrected returns after verified backfill, or explicitly missing returns.
    for day in ("20240103", "20240104"):
        value = nav.loc[day, "daily_return"]
        assert pd.isna(value) or value == pytest.approx(0), (day, value)
