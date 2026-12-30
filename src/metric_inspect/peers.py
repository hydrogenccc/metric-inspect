"""第二步：和同组的其他机器比，它是不是不一样。

为什么和同组比，而不是写死“CPU 超过 80% 就报”：流量涨了，所有机器一起涨，这不是哪一台的问题；
只有一台和大家不一样，才说明问题在它自己身上。

做法：
1. 每个时刻，取同组的中位数当“大家的水平”，再算大家平时差多少。
2. 差距超过允许的范围，这个时刻记一次偏离。
3. 偏离要连成一段、足够长，才算异常。单独一个尖刺不算。

用中位数而不是平均数：6 台里有 1 台涨到 100 倍，平均数会被它带跑，中位数不会。

阅读顺序：median_and_mad → group_baselines → merge_events → judge_member → compare_group
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from metric_inspect.coverage import find_runs
from metric_inspect.series import Window

# 少于 4 台时“大家的水平”不可靠：3 台里有 2 台碰巧接近，第 3 台就会被冤枉。
MIN_PEERS = 4
# 把 MAD 换算到和标准差同一个尺度的系数（数据接近正态分布时成立）。
MAD_SCALE = 1.4826
# 允许的差距取三个数里最大的：平时波动的 4 倍、中位数的 40%、指标自己规定的最小差距。
# 后两个是为了防止“大家几乎一模一样，差一点点就被点名”。
OUTLIER_TIMES = 4.0
MIN_RELATIVE_GAP = 0.4
# 两段偏离中间只断开 3 个点以内，算同一件事。
MERGE_BREAK_POINTS = 3
# 一段偏离至少 5 个点，并且占能对比时刻的 20%，才算异常。
MIN_EVENT_POINTS = 5
MIN_EVENT_SHARE = 0.2
# 能对比的时刻不到一半，就不下结论。
MIN_COMPARABLE_SHARE = 0.5


@dataclass(frozen=True)
class Baseline:
    """某个时刻同组的情况。"""

    middle: float  # 大家的水平（中位数）
    limit: float  # 允许差多少


@dataclass(frozen=True)
class PeerEvent:
    """一段连续的偏离。"""

    direction: str  # high 偏高 / low 偏低
    started_at: int
    ended_at: int
    points: int
    ongoing: bool  # 到这一轮结束时还没恢复


@dataclass(frozen=True)
class PeerVerdict:
    """和同组对比的结论。

    is_outlier  True 不一样 / False 差不多 / None 条件不够，判断不了
    observed、expected、limit  最长那段里：它自己的水平、大家的水平、允许差多少
    """

    is_outlier: bool | None
    reason: str
    group_size: int
    comparable_points: int
    needed_points: int
    event: PeerEvent | None = None
    observed: float | None = None
    expected: float | None = None
    limit: float | None = None


def median_and_mad(values: Sequence[float]) -> tuple[float, float]:
    """返回（中位数，波动大小）。

    波动 = 每个数离中位数多远，这些距离的中位数（MAD），再乘 1.4826。
    median_and_mad([10, 11, 12, 13, 100]) 里的 100 几乎不影响结果，换成平均数和标准差就会。
    """
    middle = median(values)
    return middle, median([abs(value - middle) for value in values]) * MAD_SCALE


def group_baselines(
    rows: Sequence[Sequence[float | None]], min_difference: float = 0.0
) -> list[Baseline | None]:
    """每个时刻算一次大家的水平。rows 每台一行、每个时刻一列。人数不够的时刻是 None。"""
    moments: list[tuple[float, float] | None] = []
    for column in zip(*rows):
        valid = [value for value in column if value is not None]
        moments.append(median_and_mad(valid) if len(valid) >= MIN_PEERS else None)
    # 某个时刻大家碰巧很接近，波动会小得不真实，这一刻谁都容易被冤枉。
    # 所以波动不能低于这一轮的典型值。
    typical = median([moment[1] for moment in moments if moment] or [0.0])
    return [
        None
        if moment is None
        else Baseline(
            middle=moment[0],
            limit=max(
                OUTLIER_TIMES * max(moment[1], typical),
                MIN_RELATIVE_GAP * abs(moment[0]),
                min_difference,
            ),
        )
        for moment in moments
    ]


def merge_events(
    flags: Sequence[bool], max_break: int = MERGE_BREAK_POINTS
) -> list[tuple[int, int]]:
    """把断开不超过 max_break 格的几段连成一段，返回 [(从第几格开始, 一共几格)]。

    不合并的话，偏离 10 秒、正常 1 秒、再偏离 10 秒，会变成两件事，每一件都显得不够长。
    """
    merged: list[tuple[int, int]] = []
    for start, length in find_runs(flags):
        if merged:
            last_start, last_length = merged[-1]
            if start - (last_start + last_length) <= max_break:
                merged[-1] = (last_start, start + length - last_start)
                continue
        merged.append((start, length))
    return merged


def judge_member(
    row: Sequence[float | None],
    baselines: Sequence[Baseline | None],
    window: Window,
    group_size: int,
    min_difference: float = 0.0,
    zero_is_rare: bool = False,
) -> PeerVerdict:
    """判断同组里的一台。zero_is_rare 表示同组其他机器这一轮从没出现过 0。"""
    comparable = [
        slot
        for slot, (value, base) in enumerate(zip(row, baselines))
        if value is not None and base is not None
    ]
    needed = max(MIN_EVENT_POINTS, math.ceil(MIN_EVENT_SHARE * len(comparable)))
    facts = {
        "group_size": group_size,
        "comparable_points": len(comparable),
        "needed_points": needed,
    }
    if group_size < MIN_PEERS:
        reason = f"同组只有 {group_size} 台有可用数据，至少要 {MIN_PEERS} 台才能比"
        return PeerVerdict(is_outlier=None, reason=reason, **facts)
    if len(comparable) < MIN_COMPARABLE_SHARE * window.slots:
        reason = f"{window.slots} 个时刻里只有 {len(comparable)} 个能对比，不到一半"
        return PeerVerdict(is_outlier=None, reason=reason, **facts)

    # 偏高和偏低分开找：一会儿高一会儿低是抖动，不能拼成一段。
    high = [False] * len(row)
    low = [False] * len(row)
    for slot in comparable:
        difference = row[slot] - baselines[slot].middle
        high[slot] = difference > baselines[slot].limit
        # 掉到 0 要单独看。大家波动大时，允许的差距可能比“大家的水平”还大，这样连 0 都不算偏低。
        # 别的机器都没出现过 0，说明 0 不是这个指标该有的样子，不能放过去。
        dropped_to_zero = zero_is_rare and row[slot] == 0 and -difference > min_difference
        low[slot] = -difference > baselines[slot].limit or dropped_to_zero
    events = [("high", *run) for run in merge_events(high)]
    events += [("low", *run) for run in merge_events(low)]
    if not events:
        reason = "一直在允许的差距以内"
        return PeerVerdict(is_outlier=False, reason=reason, **facts)

    direction, start, length = max(events, key=lambda event: event[2])
    event = PeerEvent(
        direction=direction,
        started_at=window.timestamp(start),
        ended_at=window.timestamp(start + length - 1),
        points=length,
        ongoing=start + length == window.slots,
    )
    inside = [slot for slot in comparable if start <= slot < start + length]
    is_outlier = length >= needed
    word = "偏高" if direction == "high" else "偏低"
    return PeerVerdict(
        is_outlier=is_outlier,
        reason=f"最长一段{word}有 {length} 个点" + ("" if is_outlier else "，太短，不算异常"),
        event=event,
        observed=median([row[slot] for slot in inside]),
        expected=median([baselines[slot].middle for slot in inside]),
        limit=median([baselines[slot].limit for slot in inside]),
        **facts,
    )


def compare_group(
    rows: Sequence[Sequence[float | None]], window: Window, min_difference: float = 0.0
) -> list[PeerVerdict]:
    """同组一起比，每台一个结论。数据不能用的那台不要放进来，它会把大家的水平带偏。"""
    baselines = group_baselines(rows, min_difference)
    has_zero = [0 in row for row in rows]
    return [
        judge_member(
            row,
            baselines,
            window,
            group_size=len(rows),
            min_difference=min_difference,
            zero_is_rare=not any(has_zero[:index] + has_zero[index + 1 :]),
        )
        for index, row in enumerate(rows)
    ]
