"""测试里造数据用的小工具。"""

from __future__ import annotations

from metric_inspect.series import MetricSeries, Sample, Window
from metric_inspect.snapshot import Metric, Snapshot

# 表示“这个时刻没有点”。None 表示“有点，但值没法用”，两者不一样。
MISSING = "missing"


def build_samples(values, start=0, step=1) -> tuple[Sample, ...]:
    """values 里每个元素对应一个时刻。"""
    return tuple(
        Sample(start + slot * step, value)
        for slot, value in enumerate(values)
        if value is not MISSING
    )


def build_series(values, instance="a", name="cpu") -> MetricSeries:
    return MetricSeries(name, {"instance": instance, "job": "web"}, 1, build_samples(values))


def window(points: int, start=0, step=1) -> Window:
    return Window(start, start + points * step, step)


def wave(points: int, level=10.0, seed=0) -> list[float]:
    """在 level 上下小幅抖动，每个点都不同。不用随机数，测试每次结果一样。"""
    return [level + ((slot * 7 + seed * 3) % 11) / 10 for slot in range(points)]


def build_snapshot(series, round_seconds=30, metrics=None, end=None) -> Snapshot:
    return Snapshot(
        source="测试",
        start=0,
        end=end or max(item.samples[-1].timestamp for item in series) + 1,
        step_seconds=1,
        round_seconds=round_seconds,
        group_by=("job",),
        series=tuple(series),
        metrics=metrics or {"cpu": Metric()},
    )
