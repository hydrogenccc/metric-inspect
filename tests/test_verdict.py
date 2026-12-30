"""合成结论：最重要的是“判断不了”和“正常”不能混。"""

from builders import MISSING, build_series, build_snapshot, wave
from metric_inspect.rounds import inspect_snapshot
from metric_inspect.snapshot import Metric
from metric_inspect.verdict import duration

ROUND = 30


def verdict_of(values, rounds=1, others=5, metric=None):
    """把一条曲线和几台正常机器放在一起，返回它最后一轮的结论。"""
    series = [build_series(wave(ROUND * rounds, seed=n), f"ok-{n}") for n in range(others)]
    snapshot = build_snapshot(
        [*series, build_series(values, "it")],
        metrics={"cpu": metric or Metric()},
        end=ROUND * rounds,
    )
    return next(v for v in inspect_snapshot(snapshot)[-1].verdicts if v.member == "it")


def test_dead_collector_is_undecidable_not_normal():
    verdict = verdict_of(wave(10))
    assert verdict.status == "undecidable"
    assert verdict.peer is None
    assert "有 20 秒没有数据，到这一轮结束还没恢复" in verdict.summary


def test_too_few_peers_is_undecidable_not_normal():
    verdict = verdict_of(wave(ROUND), others=2)
    assert verdict.status == "undecidable"
    assert "至少要 4 台" in verdict.summary


def test_missing_points_are_mentioned_next_to_the_conclusion():
    values = [value * 3 for value in wave(ROUND)]
    values[5:9] = [MISSING] * 4
    verdict = verdict_of(values)
    assert verdict.status == "abnormal"
    assert "有 4 秒没有数据" in verdict.summary


def test_zero_gets_both_explanations():
    verdict = verdict_of([0.0] * ROUND)
    assert verdict.status == "abnormal"
    assert "没有流量" in verdict.summary and "计数器" in verdict.summary


def test_evidence_does_not_contradict_itself_for_a_drop_to_zero():
    """差距没超过允许的范围时，不能写“每个点都差……以上”。"""
    noisy = [[4.0 + (slot * 5 + n * 7) % 13 for slot in range(ROUND)] for n in range(5)]
    series = [build_series(values, f"ok-{n}") for n, values in enumerate(noisy)]
    snapshot = build_snapshot([*series, build_series([0.0] * ROUND, "it")])
    verdict = inspect_snapshot(snapshot)[0].verdicts[-1]
    assert verdict.status == "abnormal"
    assert "都没出现过 0" in verdict.evidence[1].threshold


def test_abnormal_then_silent_is_pointed_out():
    values = [value * 3 for value in wave(ROUND)] + [MISSING] * ROUND
    assert "先看这台" in verdict_of(values, rounds=2).summary


def test_every_conclusion_carries_its_evidence():
    abnormal = verdict_of([30.0 + slot % 3 for slot in range(ROUND)])
    assert [item.rule for item in abnormal.evidence] == ["数据够不够", "和同组比", "和前几轮比"]
    assert all(item.threshold and item.why for item in abnormal.evidence)


def test_numbers_are_written_with_units():
    metric = Metric(unit="percent")
    verdict = verdict_of([0.3 + slot % 3 / 100 for slot in range(ROUND)], metric=metric)
    assert "31.0%" in verdict.summary
    assert Metric(unit="seconds").text(0.0123) == "12.3 毫秒"
    assert Metric(unit="seconds").text(2) == "2.00 秒"
    assert Metric(unit="bytes").text(3 * 1024**3) == "3.0 GB"
    assert Metric().text(1234.5) == "1.23e+03"


def test_duration_reads_like_a_person_wrote_it():
    assert [duration(s) for s in (28, 840, 150, 19560)] == [
        "28 秒",
        "14 分钟",
        "2.5 分钟",
        "5.4 小时",
    ]
