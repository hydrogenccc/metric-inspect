"""报告：先说结论，顺序对，断档看得见。"""

import json

from builders import MISSING, build_series, build_snapshot, wave
from metric_inspect.report import render_report, sparkline, to_json
from metric_inspect.rounds import inspect_snapshot

ROUND = 30


def example():
    """old 两轮都坏，new 第二轮才坏，gone 第二轮没数据。"""
    high = [value * 3 for value in wave(ROUND)]
    snapshot = build_snapshot(
        [
            *(build_series(wave(ROUND * 2, seed=n), f"ok-{n}") for n in range(6)),
            build_series(high * 2, "old"),
            build_series(wave(ROUND) + high, "new"),
            build_series(wave(ROUND) + [MISSING] * ROUND, "gone"),
        ],
        end=ROUND * 2,
    )
    return snapshot, inspect_snapshot(snapshot)


def test_headline_and_order():
    snapshot, rounds = example()
    text = render_report(snapshot, rounds, 2)
    assert "**3 台要看：2 条异常，1 条判断不了，6 条正常。**" in text
    assert text.index("| new | cpu（新出现）") < text.index("| old | cpu（持续中）")
    assert "| cpu | gone | · | ? |" in text
    assert "| cpu | old | ✕ | ✕ |" in text


def test_nothing_wrong_is_said_plainly():
    snapshot = build_snapshot([build_series(wave(ROUND, seed=n), f"ok-{n}") for n in range(5)])
    text = render_report(snapshot, inspect_snapshot(snapshot), 1)
    assert "**没有发现问题：0 条异常，0 条判断不了，5 条正常。**" in text
    assert "## 异常" not in text


def test_pipe_in_a_label_does_not_break_the_table():
    snapshot = build_snapshot(
        [
            *(build_series(wave(ROUND, seed=n), f"ok-{n}") for n in range(5)),
            build_series([99.0 + slot % 2 for slot in range(ROUND)], "a|b"),
        ]
    )
    assert "a\\|b" in render_report(snapshot, inspect_snapshot(snapshot), 1)


def test_sparkline_shows_gaps_and_keeps_spikes():
    assert sparkline([0, None, 10], 0, 10) == "▁ █"
    assert sparkline([5, 5], 5, 5) == "▁▁"
    long = [0.0] * 120
    long[50] = 10.0
    assert len(sparkline(long, 0, 10)) == 60
    assert "█" in sparkline(long, 0, 10)


def test_json_has_everything_but_the_raw_points():
    snapshot, rounds = example()
    data = json.loads(json.dumps(to_json(snapshot, rounds)))
    verdict = data["rounds"][1]["verdicts"][-1]
    assert (verdict["member"], verdict["status"]) == ("gone", "undecidable")
    assert "values" not in verdict["coverage"]


def test_machine_that_just_went_silent_is_visible():
    """最后 4 秒没有数据，前面的点还够用，结论是正常。但报告里要看得见。"""
    machines = [build_series(wave(ROUND, seed=n), f"ok-{n}") for n in range(5)]
    snapshot = build_snapshot([*machines, build_series(wave(ROUND - 4), "silent")], end=ROUND)
    text = render_report(snapshot, inspect_snapshot(snapshot), 1)
    assert "## 正常，但数据有缺" in text
    assert "| silent | 和同组差不多（有 4 秒没有数据，到这一轮结束还没恢复） |" in text


def test_overview_hides_what_was_always_normal():
    snapshot, rounds = example()
    text = render_report(snapshot, rounds, 2)
    assert "另外 6 条一直正常，没有列出。" in text
    assert "| cpu | ok-0 |" not in text
