"""第一步：这份数据能不能用。

为什么放在第一步：采集停了，图上就没有异常的点。不先检查，报告会写“一切正常”，
而这恰好是最需要有人去看的时候。

查三件事：
- gap    断档：这个时刻没有点
- null   空值：有点，但值没法用
- stuck  卡住：同一个数重复得异常久（页面还能打开，里面的数不动了）

阅读顺序：lay_out → find_runs → equal_runs → find_stuck → judge
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from metric_inspect.series import Sample, Window

# 能用的点太少，算出来的中间值不可靠，不下结论。
MIN_USABLE_POINTS = 20
# 缺的超过 20% 就不下结论；超过 5% 照常判断，但在报告里注明。
MAX_MISSING_RATIO = 0.2
DEGRADED_MISSING_RATIO = 0.05
# 结尾连着缺 3 个点，说明此刻可能就没在采。比例再小也要提醒。
TAIL_GAP_POINTS = 3
# 重复多久算卡住：至少 5 个点，并且是它平时最长重复的 3 倍。
# 不用固定的“10 个点不变就算卡住”，因为有些指标本来就很少变（比如内存总量）。
# 两种做法在真实服务器数据上的误报差多少，见 docs/evaluation.md。
STUCK_MIN_POINTS = 5
STUCK_TIMES = 3


@dataclass(frozen=True)
class CoverageIssue:
    """数据上的一处问题。"""

    kind: str
    started_at: int
    ended_at: int
    points: int
    ongoing: bool  # 到这一轮结束时还没恢复


@dataclass(frozen=True)
class CoverageVerdict:
    """这条曲线这一轮的数据情况。

    status       ok 能用 / degraded 能用但要注明 / unusable 不能用
    values       每个格子一个值，没有就是 None；卡住的那段已经去掉
    longest_run  这一轮正常情况下最长重复几个点，留给以后几轮当参照
    """

    status: str
    usable_ratio: float
    issues: tuple[CoverageIssue, ...]
    values: tuple[float | None, ...]
    longest_run: int


def lay_out(samples: Sequence[Sample], window: Window) -> tuple[list[bool], list[float | None]]:
    """把点放进这一轮的格子里，返回两个列表：这一格有没有点、点的值是多少。"""
    present = [False] * window.slots
    values: list[float | None] = [None] * window.slots
    for sample in samples:
        slot = window.slot_of(sample.timestamp)
        if slot is not None:
            present[slot] = True
            values[slot] = sample.value
    return present, values


def find_runs(flags: Sequence[bool]) -> list[tuple[int, int]]:
    """找出每一段连续的 True，返回 [(从第几格开始, 有几格)]。

    find_runs([False, True, True, False, True]) == [(1, 2), (4, 1)]
    """
    runs = []
    start = None
    for slot, flag in enumerate(flags):
        if flag and start is None:
            start = slot
        elif not flag and start is not None:
            runs.append((start, slot - start))
            start = None
    if start is not None:  # 一直连到最后一格，循环里没有机会收尾
        runs.append((start, len(flags) - start))
    return runs


def equal_runs(values: Sequence[float | None]) -> list[tuple[int, int]]:
    """找出每一段连续相同的值，返回 [(从第几格开始, 有几格)]。

    没有值的格子会把一段断开。0 也跳过：没有流量时，请求数本来就一直是 0，不能算卡住。

    equal_runs([3, 3, None, 3, 0, 0, 5]) == [(0, 2), (3, 1), (6, 1)]
    """
    runs: list[tuple[int, int]] = []
    previous = None
    for slot, value in enumerate(values):
        if value:  # None 和 0 都不进来
            if value == previous:
                start, length = runs[-1]
                runs[-1] = (start, length + 1)
            else:
                runs.append((slot, 1))
        previous = value
    return runs


def find_stuck(runs: Sequence[tuple[int, int]], usual_run: int) -> tuple[int, int] | None:
    """最长的那段重复，长得不正常吗？不正常就返回那一段，正常返回 None。

    要和“它平时”比，不能只看绝对长度：一分钟才更新一次的指标，每秒去采，重复 60 次很正常。
    平时有两个来源，取大的：这一轮里第二长的重复，和前几轮最长的重复（usual_run，不知道就是 0）。

    find_stuck([(0, 1), (1, 2), (3, 9)], usual_run=2) == (3, 9)
    find_stuck([(0, 1), (1, 2), (3, 9)], usual_run=8) is None
    """
    if not runs:
        return None
    ordered = sorted(runs, key=lambda run: run[1], reverse=True)
    longest = ordered[0]
    second = ordered[1][1] if len(ordered) > 1 else 0
    reference = max(second, usual_run)
    if reference == 0:
        # 整轮没变过，又没有以前可比：说不清是卡住了，还是它本来就不变。不猜。
        return None
    if longest[1] >= STUCK_MIN_POINTS and longest[1] >= STUCK_TIMES * reference:
        return longest
    return None


def judge(samples: Sequence[Sample], window: Window, usual_run: int = 0) -> CoverageVerdict:
    """检查一条曲线在这一轮里的点，一个点都没有也可以。

    usual_run 是它平时最长重复几个点，由 rounds.py 一轮一轮记下来。
    """
    present, values = lay_out(samples, window)
    empty = [here and value is None for here, value in zip(present, values)]
    issues = [_issue("gap", run, window) for run in find_runs([not here for here in present])]
    issues += [_issue("null", run, window) for run in find_runs(empty)]

    runs = equal_runs(values)
    stuck = find_stuck(runs, usual_run)
    if stuck:
        start, length = stuck
        issues.append(_issue("stuck", stuck, window))
        values[start : start + length] = [None] * length

    usable = sum(value is not None for value in values)
    missing_ratio = 1 - usable / window.slots
    tail_gap = any(issue.ongoing and issue.points >= TAIL_GAP_POINTS for issue in issues)
    if usable < MIN_USABLE_POINTS or missing_ratio > MAX_MISSING_RATIO:
        status = "unusable"
    elif missing_ratio > DEGRADED_MISSING_RATIO or tail_gap:
        status = "degraded"
    else:
        status = "ok"
    return CoverageVerdict(
        status=status,
        usable_ratio=usable / window.slots,
        issues=tuple(sorted(issues, key=lambda issue: issue.started_at)),
        values=tuple(values),
        # 卡住的那段不能当成“平时”，否则卡过一次以后，门槛会被它自己抬高。
        longest_run=max((run[1] for run in runs if run != stuck), default=0),
    )


def _issue(kind: str, run: tuple[int, int], window: Window) -> CoverageIssue:
    start, length = run
    return CoverageIssue(
        kind=kind,
        started_at=window.timestamp(start),
        ended_at=window.timestamp(start + length - 1),
        points=length,
        ongoing=start + length == window.slots,
    )
