"""仓库里的示例：快照是 Docker 里真跑出来的，结论要和当时的故障计划对得上。"""

from pathlib import Path

import pytest

from metric_inspect import inspect_snapshot, load_snapshot, save_snapshot
from metric_inspect.cli import main
from metric_inspect.report import MARKS

EXAMPLE = Path(__file__).parent.parent / "examples" / "lab"


@pytest.fixture(scope="module")
def marks():
    """{(指标, 机器): 每一轮的记号}"""
    rounds = inspect_snapshot(load_snapshot(EXAMPLE / "snapshot.json"))
    return {
        (verdict.metric, verdict.member): "".join(
            MARKS[item.verdicts[index].status] for item in rounds
        )
        for index, verdict in enumerate(rounds[0].verdicts)
    }


# 故障计划在 lab/run.py：2 号第 3~6 轮变慢，4 号第 5、6 轮挂掉，
# 5 号从第 6 轮起指标页面冻住，6 号在第 3、5、7 轮变慢，第 8 轮所有机器流量翻倍。
@pytest.mark.parametrize("metric", ["cpu", "latency", "load"])
def test_conclusions_match_the_fault_plan(marks, metric):
    assert marks[metric, "worker-1"] == "········"
    assert marks[metric, "worker-2"] == "··✕✕✕✕··"
    assert marks[metric, "worker-3"] == "········"
    assert marks[metric, "worker-4"] == "····??··"
    assert marks[metric, "worker-6"] == "··✕·✕·✕·"


def test_one_frozen_page_looks_different_in_each_metric(marks):
    assert marks["cpu", "worker-5"] == "·····✕✕✕"  # 累计值不动，增长速度变成 0
    assert marks["latency", "worker-5"] == "·····???"  # 0 除以 0，没有值
    assert marks["load", "worker-5"] == "·····???"  # 停在最后一个数


def test_report_in_the_repo_is_up_to_date(tmp_path):
    out = tmp_path / "report.md"
    assert main(["replay", str(EXAMPLE / "snapshot.json"), "--round", "6", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == (EXAMPLE / "report.md").read_text(encoding="utf-8")


def test_saving_again_gives_the_same_file(tmp_path):
    save_snapshot(tmp_path / "again.json", load_snapshot(EXAMPLE / "snapshot.json"))
    assert (tmp_path / "again.json").read_bytes() == (EXAMPLE / "snapshot.json").read_bytes()


def test_mistakes_get_a_message_and_a_failing_exit_code(capsys):
    assert main(["replay", "没有这个文件.json"]) == 1
    assert main(["replay", str(EXAMPLE / "snapshot.json"), "--round", "99"]) == 1
    assert "只有 8 轮" in capsys.readouterr().err


def test_broken_config_is_explained(tmp_path, capsys):
    (tmp_path / "bad.json").write_text("{}", encoding="utf-8")
    assert main(["replay", str(tmp_path / "bad.json")]) == 1
    options = ["--config", str(tmp_path / "bad.json"), "--out", str(tmp_path / "x.json")]
    assert main(["export", "--url", "http://127.0.0.1:1", *options]) == 1
    assert "缺少 'step_seconds'" in capsys.readouterr().err
