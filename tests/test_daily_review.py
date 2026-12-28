import json

import pytest

from scripts import daily_review as dr


def test_snapshot_grid_and_threshold():
    r = dict(symbol="sz000001", name="测试", trade="10.4", settlement="10",
             volume=2400000, turnoverratio=8, mktcap=1000000, nmc=700000)
    bars = [{"volume": 1000000}] * 6
    raw = {"date": "20261228", "data": [
        f"{t} 10.4 {i*100} {i*104000}" for i, t in enumerate(dr.GRID, 1)]}
    rows = dr.snapshot(r, bars, raw, "20261228", "2026-12-24")
    assert len(rows) == 21 and all(x[16] for x in rows)
    raw["data"].pop(5)
    with pytest.raises(ValueError, match="覆盖"):
        dr.snapshot(r, bars, raw, "20261228", "2026-12-24")


def test_duplicate_page(tmp_path):
    (tmp_path / "sina1.json").write_text(json.dumps([{"symbol": "bj000001"}]*2))
    with pytest.raises(ValueError, match="重复"):
        dr.universe(tmp_path, True)


def test_gap_does_not_publish(tmp_path, monkeypatch):
    dr.write(tmp_path / "sessions.csv", "日期 下一交易日", [["20261224", ""]])
    monkeypatch.setattr(dr, "screen", lambda *args: "20261225")
    with pytest.raises(ValueError, match="交易日缺口"):
        dr.run(tmp_path, "20261228", True)
    assert not (tmp_path / "original_20261228").exists()
    assert dr.read(tmp_path / "sessions.csv")[0]["下一交易日"] == ""


def test_online_exit_and_rerun(tmp_path, monkeypatch):
    def screen(folder, date, offline):
        rows = [[date, v, "无候选", "", "", "", ""] for v in ("V1.0","V1.1","V1.2","V1.3")]
        if date == "20261225":
            rows[0][2:] = ["部分模拟成交", "sz003010", 3100, 27.26, 84570.24]
        dr.write(folder / "entry_replay.csv", "日期 版本 模拟状态 证券 成交股数 分钟价 含费支出元", rows)
        return "20261224" if date == "20261225" else "20261225"

    def fetch(path, url, offline):
        assert not offline and url.endswith("sz003010")
        raw = {"date": "20261228", "data": ["0944 27.47 18192", "0945 27.50 18786"]}
        path.write_text(json.dumps({"data": {"sz003010": {"data": raw}}}))

    monkeypatch.setattr(dr, "screen", screen)
    monkeypatch.setattr(dr, "fetch", fetch)
    dr.run(tmp_path, "20261225")
    dr.run(tmp_path, "20261228")
    dr.run(tmp_path, "20261228")
    dr.run(tmp_path, "20261228", True)
    assert len(dr.read(tmp_path / "sessions.csv")) == 2
    assert dr.read(tmp_path / "forward_exits.csv")[2]["参考净盈亏元"] == "572.38"
