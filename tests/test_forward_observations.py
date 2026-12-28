import json
from decimal import Decimal

import pytest

from scripts.forward_observations import VERSIONS, report, write


@pytest.fixture
def sample(tmp_path):
    write(tmp_path / "sessions.csv", "日期 下一交易日", [["20261225", "20261228"]])
    folder = tmp_path / "original_20261225"
    folder.mkdir()
    rows = [["20261225", v, "无候选", "", "", "", ""] for v in VERSIONS]
    rows[0][2:] = ["部分模拟成交", "sz003010", 3100, 27.26, 84570.24]
    rows[-1][2] = "缺同分钟广度"
    write(folder / "entry_replay.csv", "日期 版本 模拟状态 证券 成交股数 分钟价 含费支出元", rows)
    return folder


def tape(folder, date="20261228", volume=18786):
    raw = {"date": date, "data": ["0944 27.47 18192", f"0945 27.50 {volume}",
                                 "0959 26.73 19000", "1000 26.75 19340"]}
    (folder / "next_sz003010.json").write_text(json.dumps(
        {"data": {"sz003010": {"data": raw}}}), encoding="utf8")


def test_forward_summary(sample):
    tape(sample)
    rows = report(sample.parent)
    assert len(rows) == 16
    assert rows[2][-1] == Decimal("572.38")
    assert rows[3][-1] == Decimal("-1749.69")
    assert rows[0][-2:] == [1, None]
    assert rows[4][3:6] == [1, 0, 0]
    assert rows[-1][3:6] == [0, 1, 0]


def test_pending(sample):
    assert report(sample.parent)[2][-2:] == [1, None]
    tape(sample, volume=18501)
    assert report(sample.parent)[2][-2:] == [1, None]


def test_wrong_date(sample):
    tape(sample, date="20261229")
    with pytest.raises(ValueError, match="退出日"):
        report(sample.parent)


def test_duplicate(sample):
    path = sample / "entry_replay.csv"
    with path.open("a", encoding="utf8") as f:
        f.write("20261225,V1.0,部分模拟成交,sz003010,3100,27.26,84570.24\n")
    with pytest.raises(ValueError, match="重复"):
        report(sample.parent)
