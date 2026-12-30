"""命令行入口。

metric-inspect export   从 Prometheus 查一段时间，存成快照（要联网）
metric-inspect replay   读快照，判断，写报告（不联网，同一份快照每次结果一样）
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import timedelta, timezone
from pathlib import Path

from metric_inspect.prometheus import PrometheusError, query_range, server_time
from metric_inspect.report import render_report, to_json
from metric_inspect.rounds import inspect_snapshot
from metric_inspect.snapshot import Metric, Snapshot, load_snapshot, save_snapshot


def export_snapshot(url: str, config: dict, start: int, end: int, source: str) -> Snapshot:
    """按配置把每个指标查一遍，合成一份快照。配置的样子见 lab/queries.json。"""
    step = config["step_seconds"]
    metrics = {name: Metric(**item) for name, item in config["metrics"].items()}
    series = []
    for name, metric in metrics.items():
        series += query_range(url, metric.query, name, start, end, step)
    return Snapshot(
        source=source,
        start=start,
        end=end,
        step_seconds=step,
        round_seconds=config["round_seconds"],
        group_by=tuple(config["group_by"]),
        series=tuple(series),
        metrics=metrics,
    )


def run_export(options: argparse.Namespace) -> None:
    config = json.loads(Path(options.config).read_text(encoding="utf-8"))
    step = config["step_seconds"]
    # 对齐到整步，同一段时间查两次，取到的才是同样的点。
    end = int(server_time(options.url)) // step * step
    start = end - options.rounds * config["round_seconds"]
    snapshot = export_snapshot(options.url, config, start, end, options.source)
    save_snapshot(options.out, snapshot)
    print(f"存了 {len(snapshot.series)} 条曲线、{options.rounds} 轮: {options.out}")


def run_replay(options: argparse.Namespace) -> None:
    snapshot = load_snapshot(options.snapshot)
    rounds = inspect_snapshot(snapshot)
    number = options.round or len(rounds)
    if not 1 <= number <= len(rounds):
        raise ValueError(f"这份快照只有 {len(rounds)} 轮，没有第 {number} 轮")
    zone = timezone(timedelta(hours=options.utc_offset))
    text = render_report(snapshot, rounds, number, zone)
    if options.out:
        Path(options.out).parent.mkdir(parents=True, exist_ok=True)
        Path(options.out).write_text(text, encoding="utf-8")
        print(f"报告: {options.out}")
    else:
        print(text, end="")
    if options.json:
        data = json.dumps(to_json(snapshot, rounds), ensure_ascii=False, indent=2)
        Path(options.json).write_text(data + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="metric-inspect", description="指标巡检：说清哪台不对、依据是什么、数据够不够"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    export = commands.add_parser("export", help="从 Prometheus 查数据，存成快照")
    export.add_argument("--url", required=True, help="例如 http://127.0.0.1:19090")
    export.add_argument("--config", required=True, help="要查哪些指标，见 lab/queries.json")
    export.add_argument("--rounds", type=int, default=8, help="往回查几轮，默认 8")
    export.add_argument("--source", default="Prometheus", help="写进报告的数据来源说明")
    export.add_argument("--out", required=True, help="快照存到哪")
    export.set_defaults(run=run_export)

    replay = commands.add_parser("replay", help="读快照，写报告")
    replay.add_argument("snapshot")
    replay.add_argument("--out", help="报告存到哪，不写就直接打印")
    replay.add_argument("--json", help="把全部结果另存一份 JSON")
    replay.add_argument("--round", type=int, help="看第几轮，默认最后一轮")
    replay.add_argument("--utc-offset", type=float, default=8, help="时区，默认 8（北京时间）")
    replay.set_defaults(run=run_replay)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    options = build_parser().parse_args(argv)
    try:
        options.run(options)
    except KeyError as error:
        print(f"没有完成: 文件里缺少 {error}", file=sys.stderr)
        return 1
    except (PrometheusError, ValueError, TypeError, OSError) as error:
        print(f"没有完成: {error}", file=sys.stderr)
        return 1
    return 0
