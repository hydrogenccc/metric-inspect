"""快照：把一段时间的数据连同“怎么查的、怎么分轮、怎么分组”一起存成一个文件。

为什么先存快照再判断，而不是边查边判断：
- 同一份快照，今天判断和明年判断，结论一样。改了门槛，能立刻看出哪些结论变了。
- 出了问题，可以把快照发给别人复查，对方不需要有 Prometheus 的权限。
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from metric_inspect.coverage import MIN_USABLE_POINTS
from metric_inspect.series import MetricSeries, Window

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Metric:
    """一个指标怎么查、怎么显示。

    query           PromQL。判断时用不到，留着是为了让人知道数从哪来
    unit            percent（0.24 显示成 24.0%）/ seconds / bytes / 空字符串（普通数字）
    min_difference  差得比这还小就不算偏离。比如 CPU 写 0.02，差不到 2 个百分点就不管
    """

    query: str = ""
    unit: str = ""
    min_difference: float = 0.0

    def text(self, value: float) -> str:
        """把数写成人看的样子。"""
        if self.unit == "percent":
            return f"{value * 100:.1f}%"
        if self.unit == "seconds":
            return f"{value * 1000:.1f} 毫秒" if abs(value) < 1 else f"{value:.2f} 秒"
        if self.unit == "bytes":
            for name in ("B", "KB", "MB", "GB"):
                if abs(value) < 1024:
                    return f"{value:.1f} {name}"
                value /= 1024
            return f"{value:.1f} TB"
        return f"{value:.3g}"


@dataclass(frozen=True)
class Snapshot:
    """一份快照。start 含，end 不含。"""

    source: str
    start: int
    end: int
    step_seconds: int
    round_seconds: int
    group_by: tuple[str, ...]
    series: tuple[MetricSeries, ...]
    metrics: Mapping[str, Metric] = field(default_factory=dict)

    def __post_init__(self) -> None:
        points = self.round_seconds // self.step_seconds
        if points < MIN_USABLE_POINTS:
            raise ValueError(
                f"一轮 {self.round_seconds} 秒、每 {self.step_seconds} 秒一个点，"
                f"只有 {points} 个点，至少要 {MIN_USABLE_POINTS} 个：把 round_seconds 调大"
            )
        if self.end - self.start < self.round_seconds:
            raise ValueError(f"数据只有 {self.end - self.start} 秒，不够一轮")
        counts = Counter(series.series_id for series in self.series)
        repeated = [series_id for series_id, count in counts.items() if count > 1]
        if repeated:
            raise ValueError(f"有重复的曲线，分不清谁是谁: {repeated[:3]}")

    def windows(self) -> list[Window]:
        """切成一轮一轮，从早到晚。从结尾往前切：凑不满一轮时丢掉最旧的，不丢最新的。"""
        count = (self.end - self.start) // self.round_seconds
        first = self.end - count * self.round_seconds
        return [
            Window(begin, begin + self.round_seconds, self.step_seconds)
            for begin in range(first, self.end, self.round_seconds)
        ]

    def metric(self, name: str) -> Metric:
        return self.metrics.get(name, Metric())

    def to_mapping(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "source": self.source,
            "start": self.start,
            "end": self.end,
            "step_seconds": self.step_seconds,
            "round_seconds": self.round_seconds,
            "group_by": list(self.group_by),
            "metrics": {name: asdict(metric) for name, metric in self.metrics.items()},
            "series": [series.to_mapping() for series in self.series],
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> Snapshot:
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(f"快照格式版本是 {version!r}，这个程序只认识 {SCHEMA_VERSION}")
        return cls(
            source=data["source"],
            start=data["start"],
            end=data["end"],
            step_seconds=data["step_seconds"],
            round_seconds=data["round_seconds"],
            group_by=tuple(data["group_by"]),
            metrics={name: Metric(**metric) for name, metric in data["metrics"].items()},
            series=tuple(MetricSeries.from_mapping(item) for item in data["series"]),
        )


def load_snapshot(path: str | Path) -> Snapshot:
    return Snapshot.from_mapping(json.loads(Path(path).read_text(encoding="utf-8")))


def save_snapshot(path: str | Path, snapshot: Snapshot) -> None:
    """每条曲线占一行：文件不大，用 git 比较时也看得出是哪条变了。"""
    data = snapshot.to_mapping()
    lines = [json.dumps(item, ensure_ascii=False) for item in data.pop("series")]
    head = json.dumps(data, ensure_ascii=False, indent=2)
    text = head[:-2] + ',\n  "series": [\n    ' + ",\n    ".join(lines) + "\n  ]\n}\n"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
