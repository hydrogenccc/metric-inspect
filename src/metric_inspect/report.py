"""把结果写成人看的报告（Markdown），和给程序看的 JSON。

写报告的顺序：先说结论，再说每条的依据，最后才是背景。
值班的人可能只看前三行，前三行要够用。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime, timezone, tzinfo
from typing import Any

from metric_inspect.rounds import Round
from metric_inspect.snapshot import Snapshot
from metric_inspect.verdict import ABNORMAL, NORMAL, UNDECIDABLE, Verdict

STATE_NAMES = {
    "new": "新出现",
    "persistent": "持续中",
    "flapping": "时好时坏",
    "recovered": "已恢复",
    "normal": "正常",
    "unknown": "没有以前的记录",
}
# 新出现的排前面：刚变坏的最需要看。
STATE_ORDER = ["new", "flapping", "unknown", "persistent"]
MARKS = {NORMAL: "·", ABNORMAL: "✕", UNDECIDABLE: "?"}
BARS = "▁▂▃▄▅▆▇█"
MAX_BARS = 60
OVERVIEW_ROUNDS = 12


def render_report(
    snapshot: Snapshot, rounds: Sequence[Round], number: int, zone: tzinfo = timezone.utc
) -> str:
    """写第 number 轮的报告。其他各轮只出现在最后的一览表里。"""
    current = rounds[number - 1]
    abnormal = sorted(
        (v for v in current.verdicts if v.status == ABNORMAL),
        key=lambda verdict: STATE_ORDER.index(verdict.lifecycle.state),
    )
    undecidable = [v for v in current.verdicts if v.status == UNDECIDABLE]
    normal = [v for v in current.verdicts if v.status == NORMAL]

    machines = {v.member for v in (*abnormal, *undecidable)}
    headline = f"{len(machines)} 台要看" if machines else "没有发现问题"
    lines = [
        f"# 巡检报告 · 第 {number} 轮",
        "",
        f"**{headline}：{len(abnormal)} 条异常，{len(undecidable)} 条判断不了，"
        f"{len(normal)} 条正常。**",
        "",
        f"- 时间：{_time(current.window.start, zone, date=True)} → "
        f"{_time(current.window.end, zone)}（{_zone_name(zone)}），"
        f"每 {snapshot.step_seconds} 秒一个点",
        f"- 数据：{snapshot.source}",
    ]
    if abnormal or undecidable:
        lines += ["", "## 先看哪台", ""]
        lines += _by_machine(abnormal, undecidable)
    if abnormal:
        lines += ["", "## 异常", ""]
        lines += _table(
            ["指标", "哪台", "情况", "阶段"],
            [[v.metric, v.member, v.summary, _stage(v)] for v in abnormal],
        )
    if undecidable:
        lines += ["", "## 判断不了", "", "没有结论不等于没有问题，这几条要人去看。", ""]
        lines += _table(
            ["指标", "哪台", "原因"], [[v.metric, v.member, v.summary] for v in undecidable]
        )
    # 刚断采几秒的机器，前面的点还够用，结论是“正常”。不单独列出来，就没人知道它此刻已经没数据了。
    incomplete = [v for v in normal if v.coverage.status == "degraded"]
    if incomplete:
        lines += ["", "## 正常，但数据有缺", ""]
        lines += _table(
            ["指标", "哪台", "情况"], [[v.metric, v.member, v.summary] for v in incomplete]
        )
    shifted = [group for group in current.groups if group.shifted]
    if shifted:
        lines += ["", "## 整组一起变了", ""]
        lines += ["同组对比发现不了大家一起变坏，所以整组的水平单独和上一轮比。", ""]
        lines += _table(
            ["哪一组", "上一轮", "这一轮"],
            [
                [
                    group.group_id,
                    snapshot.metric(group.metric).text(group.previous_level),
                    snapshot.metric(group.metric).text(group.level),
                ]
                for group in shifted
            ],
        )
    recovered = [v for v in normal if v.lifecycle.state in ("recovered", "flapping")]
    if recovered:
        lines += ["", "## 这一轮正常，但前几轮有过问题", ""]
        lines += _table(
            ["指标", "哪台", "情况"],
            [[v.metric, v.member, v.lifecycle.reason] for v in recovered],
        )
    if abnormal:
        lines += ["", "## 每条异常的依据"]
        for verdict in abnormal:
            lines += _detail(verdict, current, zone)
    if len(rounds) > 1:
        lines += _overview(rounds[max(0, number - OVERVIEW_ROUNDS) :][:OVERVIEW_ROUNDS])
    return "\n".join(lines) + "\n"


def to_json(snapshot: Snapshot, rounds: Sequence[Round]) -> dict[str, Any]:
    """和报告同样的内容，给别的程序（比如排障的 Agent）读，不用去解析 Markdown。"""
    result = []
    for item in rounds:
        verdicts = []
        for verdict in item.verdicts:
            data = asdict(verdict)
            del data["coverage"]["values"]  # 原始的点在快照里，这里不重复放
            verdicts.append(data)
        result.append(
            {
                "number": item.number,
                "start": item.window.start,
                "end": item.window.end,
                "verdicts": verdicts,
                "groups": [asdict(group) for group in item.groups],
            }
        )
    return {"source": snapshot.source, "rounds": result}


def sparkline(values: Sequence[float | None], low: float, high: float) -> str:
    """用方块字符画一条小图。没有数据的地方留空，所以断档一眼能看见。"""
    if len(values) > MAX_BARS:  # 太长就几个点并成一个，取其中最大的，免得把尖刺抹掉
        size = -(-len(values) // MAX_BARS)
        chunks = [values[i : i + size] for i in range(0, len(values), size)]
        values = [max((v for v in chunk if v is not None), default=None) for chunk in chunks]
    scale = (len(BARS) - 1) / (high - low) if high > low else 0
    return "".join(" " if v is None else BARS[round((v - low) * scale)] for v in values)


def _by_machine(abnormal: Sequence[Verdict], undecidable: Sequence[Verdict]) -> list[str]:
    """一台机器出事，往往几个指标一起报。合在一起看，才知道其实只有几台有问题。"""
    rows: dict[str, list[str]] = {}
    for verdict in abnormal:  # 已经按“新出现的在前”排好，机器也就跟着这个顺序
        name = STATE_NAMES[verdict.lifecycle.state]
        rows.setdefault(verdict.member, ["", ""])[0] += f"、{verdict.metric}（{name}）"
    for verdict in undecidable:
        rows.setdefault(verdict.member, ["", ""])[1] += f"、{verdict.metric}"
    return _table(
        ["哪台", "异常", "判断不了"],
        [[member, *(cell.lstrip("、") or "-" for cell in cells)] for member, cells in rows.items()],
    )


def _detail(verdict: Verdict, current: Round, zone: tzinfo) -> list[str]:
    event = verdict.peer.event
    when = f"{_time(event.started_at, zone)} → {_time(event.ended_at, zone)}"
    # 同组的曲线：每个时刻取其他几台的中位数
    others = [
        v.coverage.values
        for v in current.verdicts
        if v.metric == verdict.metric
        and v.series_id != verdict.series_id
        and v.coverage.status != "unusable"
    ]
    middle = [_middle(column) for column in zip(*others)]
    known = [v for v in (*verdict.coverage.values, *middle) if v is not None]
    low, high = min(0, *known), max(known)
    return [
        "",
        f"### {verdict.metric} · {verdict.member}",
        "",
        f"{when}，{verdict.summary}。",
        "",
        "```text",
        f"这一台  {sparkline(verdict.coverage.values, low, high)}",
        f"同　组  {sparkline(middle, low, high)}",
        "```",
        "",
        *_table(
            ["查了什么", "看到的", "门槛", "为什么这样定"],
            [[e.rule, e.observed, e.threshold, e.why] for e in verdict.evidence],
        ),
    ]


def _middle(column: Sequence[float | None]) -> float | None:
    valid = sorted(value for value in column if value is not None)
    if not valid:
        return None
    half = len(valid) // 2
    return valid[half] if len(valid) % 2 else (valid[half - 1] + valid[half]) / 2


def _overview(rounds: Sequence[Round]) -> list[str]:
    """每条曲线一行，每轮一格。一直正常的不列，机器多的时候表才不会长得没法看。"""
    rows = []
    for index, verdict in enumerate(rounds[0].verdicts):
        marks = [MARKS[item.verdicts[index].status] for item in rounds]
        if set(marks) != {MARKS[NORMAL]}:
            rows.append([verdict.metric, verdict.member, *marks])
    quiet = len(rounds[0].verdicts) - len(rows)
    legend = f"`{MARKS[NORMAL]}` 正常　`{MARKS[ABNORMAL]}` 异常　`{MARKS[UNDECIDABLE]}` 判断不了"
    lines = ["", "## 各轮一览", "", legend, ""]
    if rows:
        lines += _table(["指标", "哪台", *(str(item.number) for item in rounds)], rows) + [""]
    return [*lines, f"另外 {quiet} 条一直正常，没有列出。"]


def _stage(verdict: Verdict) -> str:
    name = STATE_NAMES[verdict.lifecycle.state]
    if verdict.lifecycle.state == "persistent":
        at_least = "至少 " if verdict.lifecycle.at_least else ""
        return f"{name}，{at_least}第 {verdict.lifecycle.abnormal_rounds} 轮"
    return name


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    def line(cells: Sequence[str]) -> str:
        # 标签里要是有竖线，会把表格拆坏，要转义。
        return "| " + " | ".join(str(cell).replace("|", "\\|") for cell in cells) + " |"

    return [line(headers), "|" + "---|" * len(headers), *(line(row) for row in rows)]


def _time(timestamp: int, zone: tzinfo, date: bool = False) -> str:
    return datetime.fromtimestamp(timestamp, zone).strftime(
        "%Y-%m-%d %H:%M:%S" if date else "%H:%M:%S"
    )


def _zone_name(zone: tzinfo) -> str:
    return datetime.fromtimestamp(0, zone).tzname() or str(zone)
