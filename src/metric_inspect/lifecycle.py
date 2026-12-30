"""第三步：和前几轮比，这件事是新的，还是一直在。

为什么要有这一步：同一台机器坏了一整天，每小时巡检一次就会报 24 次。
值班的人真正想先看的是“刚刚变坏的”，而不是第 24 次看到同一条。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

# 最近 6 轮里，正常和异常来回换了 3 次以上，叫时好时坏。
# 定 3 次是因为：坏一轮又好了，只会换 2 次，那是“出现过又恢复”，不是反复。
FLAP_ROUNDS = 6
FLAP_FLIPS = 3


@dataclass(frozen=True)
class LifecycleVerdict:
    """这件事到哪个阶段了。

    state          new 新出现 / persistent 持续中 / flapping 时好时坏 /
                   recovered 已恢复 / normal 一直正常 / unknown 没法比
    abnormal_rounds  连续异常了几轮，包括这一轮；中间判断不了的轮不算在内
    at_least       True 表示有记录以来一直异常，实际可能更久
    last_known     上一次能判断的那轮是不是异常；从来没判断出来过就是 None
    """

    state: str
    reason: str
    abnormal_rounds: int = 0
    at_least: bool = False
    last_known: bool | None = None


def count_flips(states: Sequence[bool]) -> int:
    """相邻两轮不一样的次数。count_flips([True, False, False, True]) == 2"""
    return sum(now != before for now, before in zip(states, states[1:]))


def compare_rounds(current: bool | None, previous: Sequence[bool | None]) -> LifecycleVerdict:
    """current 是这一轮，previous 是以前各轮，最近的排最前面。

    True 异常，False 正常，None 当时判断不了（比如没数据）。
    None 不能当成正常：机器坏着、中间断采一轮，如果当成正常，就会误报“恢复了，又坏了”。
    """
    known = [state for state in previous if state is not None]
    skipped = next((n for n, state in enumerate(previous) if state is not None), len(previous))
    note = f"（中间 {skipped} 轮判断不了）" if skipped and known else ""
    last_known = known[0] if known else None

    if current is None:
        return LifecycleVerdict("unknown", "这一轮判断不了", last_known=last_known)
    if not known:
        if current:
            return LifecycleVerdict("unknown", "以前没有记录，说不清是不是新的", 1, at_least=True)
        return LifecycleVerdict("normal", "这一轮正常")

    # 从这一轮往回数，连续异常了几轮
    active = 0
    for state in [current, *known]:
        if not state:
            break
        active += 1
    flips = count_flips([current, *known][:FLAP_ROUNDS])
    if flips >= FLAP_FLIPS:
        now = "这一轮异常" if current else "这一轮正常"
        reason = f"最近 {FLAP_ROUNDS} 轮里来回变了 {flips} 次，{now}{note}"
        return LifecycleVerdict("flapping", reason, active, last_known=last_known)
    if current and last_known:
        at_least = active == len(known) + 1
        reason = f"连续{'至少 ' if at_least else ' '}{active} 轮异常{note}"
        return LifecycleVerdict("persistent", reason, active, at_least, last_known)
    if current:
        reason = f"上次还正常，这一轮开始异常{note}"
        return LifecycleVerdict("new", reason, active, last_known=last_known)
    if last_known:
        return LifecycleVerdict("recovered", f"上次异常，这一轮正常了{note}", last_known=True)
    return LifecycleVerdict("normal", "上次也正常", last_known=False)
