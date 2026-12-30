"""把三步的结果合成一个结论，并且把依据一条条列出来。

最重要的一条规则：数据不能用，结论就是“判断不了”，不是“正常”。
“没发现问题”和“没法发现问题”是两回事，报告里必须分得开。
"""

from __future__ import annotations

from dataclasses import dataclass

from metric_inspect import coverage as coverage_rules
from metric_inspect import peers as peer_rules
from metric_inspect.coverage import CoverageVerdict
from metric_inspect.lifecycle import FLAP_FLIPS, FLAP_ROUNDS, LifecycleVerdict
from metric_inspect.peers import PeerVerdict
from metric_inspect.series import MetricSeries, Window
from metric_inspect.snapshot import Metric, Snapshot

NORMAL = "normal"
ABNORMAL = "abnormal"
UNDECIDABLE = "undecidable"

ISSUE_NAMES = {"gap": "没有数据", "null": "值没法用", "stuck": "数值不动了"}


@dataclass(frozen=True)
class Evidence:
    """一条依据。没有门槛和理由的结论，别人没法复查，也没法反驳。"""

    rule: str  # 查了什么
    observed: str  # 看到了什么
    threshold: str  # 门槛是多少
    why: str  # 门槛为什么这样定


@dataclass(frozen=True)
class Verdict:
    """一条曲线在一轮里的最终结论。"""

    series_id: str
    metric: str
    member: str
    status: str
    summary: str
    coverage: CoverageVerdict
    peer: PeerVerdict | None
    lifecycle: LifecycleVerdict
    evidence: tuple[Evidence, ...]


def is_abnormal(peer: PeerVerdict | None) -> bool | None:
    """True 异常，False 正常，None 判断不了。数据不能用的没有参加对比，peer 就是 None。"""
    return None if peer is None else peer.is_outlier


def build_verdict(
    snapshot: Snapshot,
    series: MetricSeries,
    window: Window,
    coverage: CoverageVerdict,
    peer: PeerVerdict | None,
    lifecycle: LifecycleVerdict,
) -> Verdict:
    metric = snapshot.metric(series.name)
    abnormal = is_abnormal(peer)
    status = {True: ABNORMAL, False: NORMAL, None: UNDECIDABLE}[abnormal]
    if coverage.status == "unusable":
        summary = describe_coverage(coverage, window.step)
    elif abnormal is None:
        summary = peer.reason
    elif abnormal:
        summary = describe_outlier(metric, peer, window.step)
    else:
        summary = "和同组差不多"
    # 数据有缺，但还能判断：结论照给，缺了什么也要写出来，让看的人自己掂量。
    if coverage.status == "degraded" and abnormal is not None:
        summary += f"（{describe_coverage(coverage, window.step)}）"
    # 坏着坏着没了数据，往往是彻底挂了，比“一直好好的，断采了一下”更急。
    if abnormal is None and lifecycle.last_known:
        summary += "；上次能判断时它是异常的，先看这台"
    return Verdict(
        series_id=series.series_id,
        metric=series.name,
        member=series.member_name(snapshot.group_by),
        status=status,
        summary=summary,
        coverage=coverage,
        peer=peer,
        lifecycle=lifecycle,
        evidence=collect_evidence(window, metric, coverage, peer, lifecycle),
    )


def duration(seconds: int) -> str:
    """把秒数写成人看的样子：90 秒、14 分钟、5.4 小时。"""
    if seconds < 120:
        return f"{seconds} 秒"
    if seconds < 7200:
        return f"{round(seconds / 60, 1):g} 分钟"
    return f"{round(seconds / 3600, 1):g} 小时"


def describe_coverage(coverage: CoverageVerdict, step: int) -> str:
    """一句话说清数据缺在哪。"""
    if not coverage.issues:
        return "数据完整"
    parts = []
    for kind, name in ISSUE_NAMES.items():
        same = [issue for issue in coverage.issues if issue.kind == kind]
        if same:
            points = sum(issue.points for issue in same)
            still = "，到这一轮结束还没恢复" if same[-1].ongoing else ""
            parts.append(f"有 {duration(points * step)}{name}{still}")
    return "；".join(parts)


def describe_outlier(metric: Metric, peer: PeerVerdict, step: int) -> str:
    """一句话说清偏了多少、偏了多久。"""
    word = "高" if peer.event.direction == "high" else "低"
    text = (
        f"比同组{word}：它 {metric.text(peer.observed)}，"
        f"同组 {metric.text(peer.expected)}，持续 {duration(peer.event.points * step)}"
    )
    if peer.event.ongoing:
        text += "，到这一轮结束还没恢复"
    if peer.observed == 0:
        text += "。它一直是 0：可能真的没有流量，也可能是计数器不动了，要去机器上确认"
    return text


def collect_evidence(
    window: Window,
    metric: Metric,
    coverage: CoverageVerdict,
    peer: PeerVerdict | None,
    lifecycle: LifecycleVerdict,
) -> tuple[Evidence, ...]:
    data = describe_coverage(coverage, window.step)
    evidence = [
        Evidence(
            rule="数据够不够",
            observed=f"能用的点占 {coverage.usable_ratio:.0%}；{data}",
            threshold=(
                f"至少 {coverage_rules.MIN_USABLE_POINTS} 个点，"
                f"缺的不超过 {coverage_rules.MAX_MISSING_RATIO:.0%}"
            ),
            why="点太少时中间值不可靠",
        )
    ]
    if peer is not None:
        observed = f"{peer.group_size} 台一起比；{peer.reason}"
        threshold = f"连续至少 {peer.needed_points} 个点"
        if peer.observed is not None:
            gap = abs(peer.observed - peer.expected)
            observed += f"；差 {metric.text(gap)}"
            if gap > peer.limit:
                threshold = f"每个点都差 {metric.text(peer.limit)} 以上，{threshold}"
            else:  # 差距没超过允许的范围，是按“掉到 0”这一条点名的
                threshold = f"同组其他机器都没出现过 0，{threshold}"
        why = (
            f"允许的差距取最大的：平时波动的 {peer_rules.OUTLIER_TIMES:g} 倍、"
            f"同组水平的 {peer_rules.MIN_RELATIVE_GAP:.0%}"
        )
        if metric.min_difference:
            why += f"、{metric.text(metric.min_difference)}"
        evidence.append(Evidence("和同组比", observed, threshold, why))
    evidence.append(
        Evidence(
            rule="和前几轮比",
            observed=lifecycle.reason,
            threshold=f"最近 {FLAP_ROUNDS} 轮来回变 {FLAP_FLIPS} 次算时好时坏",
            why="坏一轮又好了只会变 2 次，不算反复",
        )
    )
    return tuple(evidence)
