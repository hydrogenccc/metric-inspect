"""整个流程：几台机器、几轮，从头走到尾。"""

import pytest

from builders import MISSING, build_series, build_snapshot, wave
from metric_inspect.rounds import inspect_snapshot, split_samples
from metric_inspect.snapshot import Metric

ROUND = 30


def fleet(rounds, count=5, scale=lambda number: 1.0):
    """count 台正常机器。scale 可以让某一轮所有机器一起变。"""
    result = []
    for seed in range(count):
        values = wave(ROUND * rounds, seed=seed)
        values = [value * scale(slot // ROUND + 1) for slot, value in enumerate(values)]
        result.append(build_series(values, instance=f"ok-{seed}"))
    return result


def history(rounds, member):
    """某台机器每一轮的 (结论, 阶段)。"""
    found = [next(v for v in item.verdicts if v.member == member) for item in rounds]
    return [(v.status, v.lifecycle.state) for v in found]


def test_bad_for_two_rounds_then_recovers():
    values = wave(ROUND * 4)
    values[ROUND : ROUND * 3] = [value * 3 for value in values[ROUND : ROUND * 3]]
    rounds = inspect_snapshot(build_snapshot([*fleet(4), build_series(values, "bad")]))
    assert history(rounds, "bad") == [
        ("normal", "normal"),
        ("abnormal", "new"),
        ("abnormal", "persistent"),
        ("normal", "recovered"),
    ]
    assert all(status == "normal" for status, _ in history(rounds, "ok-0"))


def test_machine_without_data_does_not_vanish():
    values = wave(ROUND * 3)
    values[ROUND : ROUND * 2] = [MISSING] * ROUND
    rounds = inspect_snapshot(build_snapshot([*fleet(3), build_series(values, "gone")]))
    assert [status for status, _ in history(rounds, "gone")] == ["normal", "undecidable", "normal"]


def test_frozen_machine_is_still_reported_after_many_rounds():
    """卡住 6 轮，每一轮都要说。只记最近 3 轮的话，从第 4 轮起就没有“平时”可比了。"""
    values = wave(ROUND) + [12.34] * (ROUND * 6)
    rounds = inspect_snapshot(build_snapshot([*fleet(7), build_series(values, "frozen")]))
    assert [s for s, _ in history(rounds, "frozen")] == ["normal"] + ["undecidable"] * 6


def test_frozen_machine_does_not_join_the_group():
    values = wave(ROUND) + [12.34] * ROUND
    rounds = inspect_snapshot(build_snapshot([*fleet(2), build_series(values, "frozen")]))
    assert (rounds[1].groups[0].members, rounds[1].groups[0].usable) == (6, 5)


def test_everyone_doubling_is_a_group_shift_and_names_nobody():
    machines = fleet(3, scale=lambda number: 2.0 if number == 3 else 1.0)
    rounds = inspect_snapshot(build_snapshot(machines))
    assert [item.groups[0].shifted for item in rounds] == [False, False, True]
    assert all(verdict.status == "normal" for verdict in rounds[2].verdicts)


def test_two_metrics_are_never_compared_with_each_other():
    memory = [build_series(wave(ROUND, level=900, seed=n), f"ok-{n}", "memory") for n in range(5)]
    metrics = {"cpu": Metric(), "memory": Metric()}
    rounds = inspect_snapshot(build_snapshot([*fleet(1), *memory], metrics=metrics))
    assert {group.metric for group in rounds[0].groups} == {"cpu", "memory"}
    assert all(verdict.status == "normal" for verdict in rounds[0].verdicts)


def test_same_snapshot_gives_the_same_result():
    snapshot = build_snapshot(fleet(3))
    assert inspect_snapshot(snapshot) == inspect_snapshot(snapshot)


def test_split_samples_keeps_every_point_once():
    snapshot = build_snapshot(fleet(3))
    parts = split_samples(snapshot.series[0], snapshot.windows())
    assert [len(part) for part in parts] == [ROUND] * 3
    assert tuple(sample for part in parts for sample in part) == snapshot.series[0].samples


def test_incomplete_first_round_is_dropped_not_the_last():
    snapshot = build_snapshot([build_series(wave(70))])
    assert [(w.start, w.end) for w in snapshot.windows()] == [(10, 40), (40, 70)]


def test_snapshot_rejects_rounds_that_are_too_short():
    with pytest.raises(ValueError, match="至少要 20 个"):
        build_snapshot(fleet(1), round_seconds=10)


def test_snapshot_rejects_duplicate_series():
    with pytest.raises(ValueError, match="重复"):
        build_snapshot([build_series(wave(30)), build_series(wave(30))])
