"""基本形状：造得对不对、错的数据拦不拦得住、存了再读是不是一样。"""

import pytest

from metric_inspect.series import MetricSeries, Sample, Window


def cpu(**changes) -> MetricSeries:
    fields = {
        "name": "cpu",
        "labels": {"job": "web", "instance": "host-1"},
        "step_seconds": 60,
        "samples": (Sample(1000, 0.5), Sample(1060, 0.6), Sample(1120, None)),
    }
    return MetricSeries(**{**fields, **changes})


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_nan_and_inf_are_rejected(bad):
    with pytest.raises(ValueError):
        Sample(1000, bad)


@pytest.mark.parametrize(("timestamp", "value"), [(1000, "0.5"), (1000.5, 0.5), (True, 0.5)])
def test_wrong_types_are_rejected(timestamp, value):
    with pytest.raises(TypeError):
        Sample(timestamp, value)


@pytest.mark.parametrize("second", [1000, 940])
def test_repeated_or_backward_time_is_rejected(second):
    with pytest.raises(ValueError, match="严格递增"):
        cpu(samples=(Sample(1000, 0.5), Sample(second, 0.6)))


@pytest.mark.parametrize(
    ("changes", "error", "message"),
    [
        ({"samples": ()}, ValueError, "不能为空"),
        ({"step_seconds": 0}, ValueError, "大于 0"),
        ({"name": "  "}, ValueError, "name"),
        ({"labels": {"job": 1}}, TypeError, "必须是字符串"),
        ({"labels": {"": "web"}}, ValueError, "标签名"),
    ],
)
def test_bad_series_is_rejected(changes, error, message):
    with pytest.raises(error, match=message):
        cpu(**changes)


def test_series_id_tells_machines_apart():
    assert cpu().series_id == 'cpu{instance="host-1",job="web"}'
    assert cpu(labels={}).series_id == "cpu"


def test_group_id_never_mixes_two_metrics():
    assert cpu().group_id(("job",)) == 'cpu{job="web"}'
    assert cpu(name="memory").group_id(("job",)) != cpu().group_id(("job",))


def test_member_name_drops_the_group_labels():
    assert cpu().member_name(("job",)) == "host-1"


def test_save_then_load_gives_the_same_series():
    assert MetricSeries.from_mapping(cpu().to_mapping()) == cpu()


def test_missing_field_is_reported():
    with pytest.raises(ValueError, match="缺少字段"):
        MetricSeries.from_mapping({"name": "cpu", "labels": {}, "step_seconds": 60})


def test_window_counts_slots_and_excludes_the_end():
    window = Window(start=1000, end=1180, step=60)
    assert window.slots == 3
    assert window.slot_of(1120) == 2
    assert window.slot_of(1180) is None


def test_window_tolerates_small_jitter():
    window = Window(start=1000, end=1180, step=60)
    assert window.slot_of(1058) == window.slot_of(1062) == 1
    assert window.slot_of(960) is None


def test_window_rejects_backward_range():
    with pytest.raises(ValueError):
        Window(start=1000, end=1000, step=60)
