"""指标数据的基本形状。

阅读顺序：Sample（一个点）→ MetricSeries（一条曲线）→ Window（一轮巡检看哪段时间）。

后面的判断只认识这三样东西，不关心数据是从 Prometheus 查来的、从文件读的，
还是测试里手写的。换数据来源时，判断的代码不用动。

约定：
- 时间戳是整数秒。毫秒和秒混着用，是“查出来一片空白”的常见原因。
- value 是 None：这个时刻采到了，但值没法用（比如 0 除以 0）。
- 时间戳根本没出现：这个时刻没采到。缺了哪些时刻由 coverage.py 判断。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Sample:
    """一个采样点。"""

    timestamp: int
    value: float | None

    def __post_init__(self) -> None:
        # bool 在 Python 里也算 int，要单独排除，否则 True 会被当成 1。
        if isinstance(self.timestamp, bool) or not isinstance(self.timestamp, int):
            raise TypeError(f"timestamp 必须是整数秒: {self.timestamp!r}")
        if self.value is None:
            return
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise TypeError(f"value 必须是数字或 None: {self.value!r}")
        # NaN 和任何数比较都是 False，混进来会让后面的判断悄悄失效，所以在入口拦住。
        if math.isnan(self.value) or math.isinf(self.value):
            raise ValueError(f"value 不能是 NaN 或无穷大: {self.value!r}")


@dataclass(frozen=True)
class MetricSeries:
    """一条带标签的指标曲线。

    name          指标名，例如 cpu
    labels        标签，例如 {"job": "worker", "instance": "worker-2"}
    step_seconds  正常情况下隔几秒一个点
    samples       按时间从早到晚排列的点
    """

    name: str
    labels: Mapping[str, str]
    step_seconds: int
    samples: tuple[Sample, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"name 不能为空: {self.name!r}")
        if isinstance(self.step_seconds, bool) or not isinstance(self.step_seconds, int):
            raise TypeError(f"step_seconds 必须是整数秒: {self.step_seconds!r}")
        if self.step_seconds <= 0:
            raise ValueError(f"step_seconds 必须大于 0: {self.step_seconds!r}")
        # frozen=True 的类不能直接赋值，只能这样写入检查过的内容。
        object.__setattr__(self, "labels", _checked_labels(self.labels))
        object.__setattr__(self, "samples", _checked_samples(self.samples))

    @property
    def series_id(self) -> str:
        """名字加全部标签，例如 cpu{instance="worker-2",job="worker"}。跨轮对照时靠它认人。"""
        labels = ",".join(f'{key}="{value}"' for key, value in sorted(self.labels.items()))
        return f"{self.name}{{{labels}}}" if labels else self.name

    def group_id(self, group_by: Sequence[str]) -> str:
        """它和谁比。指标名一定要算进去，不然会拿 CPU 和内存放在一起比。"""
        labels = ",".join(f'{key}="{self.labels.get(key, "")}"' for key in group_by)
        return f"{self.name}{{{labels}}}" if labels else self.name

    def member_name(self, group_by: Sequence[str]) -> str:
        """在同组里怎么称呼它：去掉分组用的标签，剩下的就是能区分它的部分。"""
        rest = [value for key, value in sorted(self.labels.items()) if key not in group_by]
        return " ".join(rest) or self.name

    def to_mapping(self) -> dict[str, Any]:
        """变成能存进 JSON 的样子。点写成 [时间, 值]，和 Prometheus 返回的格式一样。"""
        return {
            "name": self.name,
            "labels": dict(self.labels),
            "step_seconds": self.step_seconds,
            "samples": [[sample.timestamp, sample.value] for sample in self.samples],
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> MetricSeries:
        """to_mapping 的反操作。字段少了或类型不对就直接报错，不猜。"""
        if not isinstance(data, Mapping):
            raise TypeError(f"一条曲线必须是字典: {data!r}")
        missing = {"name", "labels", "step_seconds", "samples"} - set(data)
        if missing:
            raise ValueError(f"曲线缺少字段: {sorted(missing)}")
        return cls(
            name=data["name"],
            labels=data["labels"],
            step_seconds=data["step_seconds"],
            samples=tuple(Sample(timestamp, value) for timestamp, value in data["samples"]),
        )


@dataclass(frozen=True)
class Window:
    """一轮巡检看的时间：从 start（含）到 end（不含），每 step 秒一个格子。

    为什么要有它：如果拿曲线自己的第一个点和最后一个点当范围，采集中途停掉、
    再也没恢复的那台，看起来就是“从头到尾一个不缺”。范围必须由外面给。
    """

    start: int
    end: int
    step: int

    def __post_init__(self) -> None:
        if self.step <= 0 or self.end <= self.start:
            raise ValueError(f"时间范围不对: {self.start} ~ {self.end}，每 {self.step} 秒一个点")

    @property
    def slots(self) -> int:
        """一共有几个格子，也就是应该有几个点。"""
        return (self.end - self.start) // self.step

    def timestamp(self, slot: int) -> int:
        return self.start + slot * self.step

    def slot_of(self, timestamp: int) -> int | None:
        """这个时间落在第几格。采样时间会前后抖一点，所以找最近的格子；范围外返回 None。"""
        slot = (timestamp - self.start + self.step // 2) // self.step
        return slot if 0 <= slot < self.slots else None


def _checked_labels(labels: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(labels, Mapping):
        raise TypeError(f"labels 必须是字典: {labels!r}")
    for key, value in labels.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"标签名不能为空: {key!r}")
        if not isinstance(value, str):
            raise TypeError(f"标签 {key} 的值必须是字符串: {value!r}")
    return dict(labels)


def _checked_samples(samples: Sequence[Sample]) -> tuple[Sample, ...]:
    samples = tuple(samples)
    if not samples:
        raise ValueError("samples 不能为空：一个点都没有，说明采集没开始")
    for sample in samples:
        if not isinstance(sample, Sample):
            raise TypeError(f"samples 只能放 Sample: {sample!r}")
    # 乱序直接报错，不偷偷排序：排好了反而看不出采集端有问题。
    for previous, current in zip(samples, samples[1:]):
        if current.timestamp <= previous.timestamp:
            raise ValueError(
                f"时间戳必须严格递增: {previous.timestamp} 之后出现 {current.timestamp}"
            )
    return samples
