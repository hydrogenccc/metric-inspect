"""把前面几步串起来，一轮一轮往下走。整个工具的主流程在这里，想看全貌先读这个文件。

每一轮：
1. 每条曲线先查数据能不能用（coverage）
2. 能用的按组放在一起比（peers）
3. 和它自己前几轮的结论比（lifecycle）
4. 合成结论（verdict），再记住这一轮，留给下一轮用
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from metric_inspect.coverage import judge
from metric_inspect.lifecycle import compare_rounds
from metric_inspect.peers import compare_group
from metric_inspect.series import MetricSeries, Sample, Window
from metric_inspect.snapshot import Snapshot
from metric_inspect.verdict import Verdict, build_verdict, is_abnormal

# “它平时最长重复几个点”看最近 3 轮。
USUAL_ROUNDS = 3
# 整组的水平比上一轮变了 30% 以上，就提一句。
GROUP_SHIFT_RATIO = 0.3


@dataclass(frozen=True)
class GroupLevel:
    """一组机器这一轮的整体水平。

    为什么要单独看：同组对比有个盲区，大家一起变坏时，谁和谁比都差不多，不会点名任何一台。
    """

    group_id: str
    metric: str
    members: int
    usable: int
    abnormal: int
    level: float | None
    previous_level: float | None
    shifted: bool


@dataclass(frozen=True)
class Round:
    """一轮巡检的全部结果。number 从 1 开始。"""

    number: int
    window: Window
    verdicts: tuple[Verdict, ...]
    groups: tuple[GroupLevel, ...]


class Memory:
    """跨轮要记住的三样东西，都从空的开始。"""

    def __init__(self) -> None:
        # 每条曲线以前各轮的结论，最近的在最前面
        self.states: dict[str, list[bool | None]] = defaultdict(list)
        # 每条曲线最近几轮，正常时最长重复几个点
        self.runs: dict[str, deque[int]] = defaultdict(lambda: deque(maxlen=USUAL_ROUNDS))
        # 每组上一轮的整体水平
        self.levels: dict[str, float] = {}


def inspect_snapshot(snapshot: Snapshot) -> list[Round]:
    """从头到尾走一遍，返回每一轮的结果。同一份快照每次跑，结果都一样。"""
    windows = snapshot.windows()
    parts = {series.series_id: split_samples(series, windows) for series in snapshot.series}
    memory = Memory()
    rounds = []
    for index, window in enumerate(windows):
        samples = {series_id: part[index] for series_id, part in parts.items()}
        rounds.append(inspect_round(snapshot, window, index + 1, samples, memory))
    return rounds


def split_samples(series: MetricSeries, windows: Sequence[Window]) -> list[list[Sample]]:
    """把一条曲线的点分到各轮。只走一遍：如果每轮都从头找一次，数据多十倍，时间会多一百倍。"""
    first = windows[0]
    length = first.end - first.start
    parts: list[list[Sample]] = [[] for _ in windows]
    for sample in series.samples:
        # 加半步，和 Window.slot_of 一样取最近的格子，点在边界上抖一下也不会分错轮
        index = (sample.timestamp - first.start + first.step // 2) // length
        if 0 <= index < len(windows):
            parts[index].append(sample)
    return parts


def inspect_round(
    snapshot: Snapshot,
    window: Window,
    number: int,
    samples: dict[str, list[Sample]],
    memory: Memory,
) -> Round:
    # 1. 数据能不能用。快照里的每条曲线都要过一遍：整轮没数据的也会得到“不能用”，
    #    而不是从报告里悄悄消失。
    coverages = {}
    groups = defaultdict(list)
    for series in snapshot.series:
        usual_run = max(memory.runs[series.series_id], default=0)
        coverages[series.series_id] = judge(samples[series.series_id], window, usual_run)
        groups[series.group_id(snapshot.group_by)].append(series)

    # 2. 同组对比。数据不能用的不参加，免得把大家的水平带偏。
    peers = {}
    levels = []
    for group_id, members in groups.items():
        usable = [s.series_id for s in members if coverages[s.series_id].status != "unusable"]
        rows = [coverages[series_id].values for series_id in usable]
        metric = snapshot.metric(members[0].name)
        results = compare_group(rows, window, metric.min_difference)
        peers.update(zip(usable, results))
        level = median([_typical(row) for row in rows]) if rows else None
        before = memory.levels.get(group_id)
        levels.append(
            GroupLevel(
                group_id=group_id,
                metric=members[0].name,
                members=len(members),
                usable=len(usable),
                abnormal=sum(result.is_outlier is True for result in results),
                level=level,
                previous_level=before,
                shifted=_shifted(level, before, metric.min_difference),
            )
        )
        if level is not None:
            memory.levels[group_id] = level

    # 3 和 4. 和前几轮比，合成结论，然后记住这一轮。
    verdicts = []
    for series in snapshot.series:
        key = series.series_id
        coverage, peer = coverages[key], peers.get(key)
        current = is_abnormal(peer)
        lifecycle = compare_rounds(current, memory.states[key])
        verdicts.append(build_verdict(snapshot, series, window, coverage, peer, lifecycle))
        memory.states[key].insert(0, current)
        # 整轮都卡住时 longest_run 是 0，不记：否则卡得够久以后，就没有“平时”可比了。
        if coverage.longest_run:
            memory.runs[key].append(coverage.longest_run)
    return Round(number, window, tuple(verdicts), tuple(levels))


def _typical(row: tuple[float | None, ...]) -> float:
    return median([value for value in row if value is not None])


def _shifted(level: float | None, before: float | None, min_difference: float) -> bool:
    if level is None or before is None:
        return False
    change = abs(level - before)
    return change > min_difference and change > GROUP_SHIFT_RATIO * abs(before)
