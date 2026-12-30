"""数据能不能用。每个测试对应一种真实会遇到的情况。"""

import pytest

from builders import MISSING, build_samples, wave, window
from metric_inspect.coverage import equal_runs, find_runs, find_stuck, judge


@pytest.mark.parametrize(
    ("flags", "runs"),
    [
        ([], []),
        ([False, False], []),
        ([True, True], [(0, 2)]),
        ([False, True, True, False, True], [(1, 2), (4, 1)]),
    ],
)
def test_find_runs(flags, runs):
    assert find_runs(flags) == runs


@pytest.mark.parametrize(
    ("values", "runs"),
    [
        ([], []),
        ([3, 3, 3], [(0, 3)]),
        ([3, 3, None, 3], [(0, 2), (3, 1)]),  # 中间没有值，不能接起来
        ([0, 0, 0, 5], [(3, 1)]),  # 0 不算
        ([1, 2, 2], [(0, 1), (1, 2)]),
    ],
)
def test_equal_runs(values, runs):
    assert equal_runs(values) == runs


def test_complete_data_is_ok():
    verdict = judge(build_samples(wave(30)), window(30))
    assert (verdict.status, verdict.usable_ratio, verdict.issues) == ("ok", 1.0, ())


def test_collector_that_died_is_not_complete():
    """采到一半停了。只看曲线自己的首尾，会以为一个不缺。"""
    verdict = judge(build_samples(wave(15)), window(30))
    assert verdict.status == "unusable"
    assert [(i.kind, i.points, i.ongoing) for i in verdict.issues] == [("gap", 15, True)]


def test_whole_round_without_data():
    earlier = build_samples(wave(30))
    verdict = judge(earlier, window(30, start=100))
    assert (verdict.status, verdict.usable_ratio) == ("unusable", 0.0)


def test_a_few_missing_points_degrade_but_do_not_block():
    values = wave(30)
    values[10:13] = [MISSING] * 3
    verdict = judge(build_samples(values), window(30))
    assert verdict.status == "degraded"
    assert not verdict.issues[0].ongoing


@pytest.mark.parametrize(
    ("missing", "status"), [(4, "ok"), (10, "degraded"), (20, "degraded"), (25, "unusable")]
)
def test_missing_share_decides_the_status(missing, status):
    """100 个点里缺几个。点数都够 20 个，只看缺的比例。"""
    values = wave(100)
    for slot in range(missing):
        values[slot * 4] = MISSING  # 隔开缺，不连成一段
    assert judge(build_samples(values), window(100)).status == status


def test_short_tail_gap_is_reported_even_if_the_share_is_tiny():
    verdict = judge(build_samples(wave(97)), window(100))
    assert verdict.status == "degraded"
    assert verdict.issues[0].ongoing


def test_none_is_a_null_not_a_gap():
    values = wave(30)
    values[5:7] = [None, None]
    verdict = judge(build_samples(values), window(30))
    assert [(i.kind, i.points) for i in verdict.issues] == [("null", 2)]


def test_frozen_value_is_stuck_and_removed():
    values = wave(30)
    values[20:] = [values[19]] * 10
    verdict = judge(build_samples(values), window(30))
    assert [(i.kind, i.points, i.ongoing) for i in verdict.issues] == [("stuck", 11, True)]
    assert verdict.values[19:] == (None,) * 11
    assert verdict.status == "unusable"


def test_slow_updating_metric_is_not_stuck():
    """每 15 秒才更新一次的指标，每秒去采，重复 15 次很正常。"""
    values = [100 + slot // 15 for slot in range(60)]
    assert judge(build_samples(values), window(60)).status == "ok"


def test_constant_metric_without_history_is_not_judged():
    """内存总量本来就不变。整轮不变又没有以前可比，不猜。"""
    assert judge(build_samples([16] * 30), window(30)).status == "ok"


def test_history_reveals_a_whole_frozen_round():
    frozen = build_samples([12.3] * 30)
    assert judge(frozen, window(30), usual_run=1).status == "unusable"
    assert judge(frozen, window(30), usual_run=30).status == "ok"


def test_zero_is_not_stuck():
    """夜里没有流量，请求数一直是 0，这是正常数据。"""
    values = wave(10) + [0] * 20
    assert judge(build_samples(values), window(30)).status == "ok"


def test_step_from_zero_to_one_is_not_stuck():
    """坏盘数从 0 变成 1 并保持，是真信号，不能当成“数值不动了”丢掉。"""
    values = [0] * 10 + [1] * 20
    assert judge(build_samples(values), window(30)).status == "ok"


def test_stuck_run_does_not_raise_its_own_bar():
    values = wave(30)
    values[10:20] = [values[10]] * 10
    assert judge(build_samples(values), window(30)).longest_run == 1


def test_find_stuck_needs_both_length_and_ratio():
    assert find_stuck([(0, 1), (1, 4)], usual_run=1) is None  # 是平时的 4 倍，但只有 4 个点
    assert find_stuck([(0, 3), (3, 8)], usual_run=0) is None  # 有 8 个点，但不到平时的 3 倍
    assert find_stuck([(0, 3), (3, 9)], usual_run=0) == (3, 9)
    assert find_stuck([], usual_run=0) is None
