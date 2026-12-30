"""同组对比。"""

import pytest

from builders import wave, window
from metric_inspect.peers import compare_group, group_baselines, median_and_mad, merge_events

POINTS = 30


def group(*changed_rows, normal=5):
    """normal 台正常的机器，加上几台有变化的。返回变化的那几台的结论。"""
    rows = [wave(POINTS, seed=seed) for seed in range(normal)] + list(changed_rows)
    return compare_group(rows, window(POINTS))[normal:]


def test_median_and_mad_ignore_one_extreme_value():
    middle, spread = median_and_mad([10, 11, 12, 13, 100])
    assert middle == 12
    assert spread == pytest.approx(1.4826)


@pytest.mark.parametrize(
    ("flags", "events"),
    [
        ("", []),
        ("1110111", [(0, 7)]),  # 断开 1 格，算同一段
        ("1110001", [(0, 7)]),  # 断开 3 格，还算
        ("11100001", [(0, 3), (7, 1)]),  # 断开 4 格，算两段
        ("0100100", [(1, 4)]),
    ],
)
def test_merge_events(flags, events):
    assert merge_events([flag == "1" for flag in flags]) == events


def test_similar_machines_are_all_normal():
    rows = [wave(POINTS, seed=seed) for seed in range(6)]
    assert [v.is_outlier for v in compare_group(rows, window(POINTS))] == [False] * 6


def test_one_high_machine_is_named_with_numbers():
    (verdict,) = group([30.0] * POINTS)
    assert verdict.is_outlier is True
    assert (verdict.event.direction, verdict.event.points) == ("high", POINTS)
    assert verdict.event.ongoing
    assert verdict.observed == 30.0
    assert verdict.expected == pytest.approx(10.5, abs=0.5)


def test_low_machine_is_named_too():
    (verdict,) = group([1.0] * POINTS)
    assert (verdict.is_outlier, verdict.event.direction) == (True, "low")


def noisy(seed, zeros=()):
    """波动很大的指标：在 4 和 16 之间跳。允许的差距比中位数还大。"""
    row = [4.0 + (slot * 5 + seed * 7) % 13 for slot in range(POINTS)]
    for slot in zeros:
        row[slot] = 0.0
    return row


def test_dropping_to_zero_is_low_even_when_everyone_is_noisy():
    """真实出现过：计数器冻住，CPU 变成 0，但组里波动太大，一开始被判成了正常。"""
    rows = [noisy(seed) for seed in range(5)] + [[0.0] * POINTS]
    assert group_baselines(rows)[0].limit > group_baselines(rows)[0].middle
    verdict = compare_group(rows, window(POINTS))[-1]
    assert (verdict.is_outlier, verdict.event.direction) == (True, "low")


def test_zero_is_fine_when_others_have_zeros_too():
    """有些指标本来就常常是 0，比如没人写磁盘的时候。"""
    rows = [noisy(seed, zeros=(3, 9)) for seed in range(5)] + [[0.0] * POINTS]
    assert compare_group(rows, window(POINTS))[-1].is_outlier is False


def test_dropping_to_zero_still_respects_min_difference():
    rows = [noisy(seed) for seed in range(5)] + [[0.0] * POINTS]
    assert compare_group(rows, window(POINTS), min_difference=50)[-1].is_outlier is False


def test_everyone_rising_together_names_nobody():
    rows = [[value * 3 for value in wave(POINTS, seed=seed)] for seed in range(6)]
    assert not any(v.is_outlier for v in compare_group(rows, window(POINTS)))


def test_two_bad_machines_do_not_hide_each_other():
    first, second = group([30.0] * POINTS, [40.0] * POINTS)
    assert first.is_outlier and second.is_outlier


def test_single_spike_is_not_an_outlier():
    row = wave(POINTS)
    row[12:15] = [50.0] * 3
    (verdict,) = group(row)
    assert verdict.is_outlier is False
    assert "太短" in verdict.reason
    assert verdict.event.points == 3  # 尖刺还是记下来了，只是不算异常


def test_high_and_low_are_not_joined_into_one_event():
    row = wave(POINTS)
    row[10:14] = [50.0] * 4
    row[14:18] = [0.0] * 4
    (verdict,) = group(row)
    assert verdict.is_outlier is False


def test_too_few_machines_means_no_conclusion_not_normal():
    rows = [wave(POINTS), wave(POINTS, seed=1), [50.0] * POINTS]
    assert [v.is_outlier for v in compare_group(rows, window(POINTS))] == [None] * 3


def test_too_few_comparable_moments_means_no_conclusion():
    (verdict,) = group([None] * 16 + wave(14))
    assert verdict.is_outlier is None
    assert "不到一半" in verdict.reason


def test_nearly_identical_machines_do_not_flag_a_tiny_difference():
    """5 台都是 10，一台是 10.5。波动是 0，但差 5% 不值得报。"""
    rows = [[10.0] * POINTS for _ in range(5)] + [[10.5] * POINTS]
    assert compare_group(rows, window(POINTS))[-1].is_outlier is False


def test_min_difference_is_respected():
    rows = [[0.01] * POINTS for _ in range(5)] + [[0.03] * POINTS]
    assert compare_group(rows, window(POINTS))[-1].is_outlier is True
    assert compare_group(rows, window(POINTS), min_difference=0.05)[-1].is_outlier is False


def test_one_nonzero_among_zeros_is_named():
    rows = [[0.0] * POINTS for _ in range(5)] + [[1.0] * POINTS]
    assert compare_group(rows, window(POINTS))[-1].is_outlier is True


def test_quiet_moment_uses_the_typical_spread():
    """某一刻大家碰巧完全相同，允许的差距不能跟着变成 0。"""
    rows = [wave(POINTS, seed=seed) for seed in range(5)]
    for row in rows:
        row[7] = 1.0
    baselines = group_baselines(rows)
    assert baselines[7].limit > 1.0


def test_empty_group():
    assert compare_group([], window(POINTS)) == []
