"""在真实服务器数据上给判断规则打分。

python3 scripts/evaluate.py data-local      约 1 分钟，用 4 个进程

数据是 Westermo 公开的 19 台测试服务器，30 天，每 30 秒一个点（CC-BY-4.0）。
前 15 天用来选门槛，后 15 天只用来打分：拿选门槛的数据来打分，分数会虚高。
下面的分数全部来自后 15 天，调用的就是库里的函数，没有另写一份。
"""

from __future__ import annotations

import random
import sys
import time
from collections import deque
from itertools import groupby
from multiprocessing import Pool
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from metric_inspect import Metric, Snapshot, inspect_snapshot  # noqa: E402
from metric_inspect.coverage import equal_runs, find_stuck, judge  # noqa: E402
from metric_inspect.peers import compare_group, median_and_mad  # noqa: E402
from metric_inspect.rounds import USUAL_ROUNDS  # noqa: E402
from metric_inspect.series import MetricSeries, Sample, Window  # noqa: E402

STEP = 30
FIRST = 15 * 24 * 120  # 第 16 天的第一个点
POINTS = 15 * 24 * 120  # 后 15 天一共多少个点
ROUND = 120  # 一轮 1 小时

STUCK_METRICS = [
    "load-1m",
    "load-5m",
    "sys-mem-cache",
    "sys-mem-swap-free",
    "sys-mem-total",
    "sys-fork-rate",
    "disk-bytes-written",
    "disk-io-time",
    "cpu-iowait",
    "sys-mem-available",
    "cpu-user",
    "sys-thermal",
    "server-up",
]
PEER_METRICS = [
    "cpu-user",
    "load-5m",
    "mem-used",
    "sys-context-switch-rate",
    "disk-bytes-written",
]
IDLE_SERVER = 14  # 这台基本闲置，和别人本来就不一样，不适合当同伴


def load_server(path: Path) -> dict[str, list]:
    """读一台服务器后 15 天的数据，每个时刻一个值，没有就是 None。"""
    wanted = {*STUCK_METRICS, *PEER_METRICS} - {"mem-used"}
    with path.open() as file:
        header = file.readline().strip().split(",")
        # 有几台没有温度传感器，那一列就不存在，留着全是 None
        columns = [(name, header.index(name)) for name in wanted if name in header]
        data = {name: [None] * POINTS for name in wanted}
        for line in file:
            cells = line.rstrip("\n").split(",")
            slot = int(float(cells[0])) // STEP - FIRST
            if 0 <= slot < POINTS:
                for name, column in columns:
                    if cells[column]:
                        data[name][slot] = float(cells[column])
    total, free = data["sys-mem-total"], data["sys-mem-available"]
    data["mem-used"] = [None if a is None or b is None else 1 - b / a for a, b in zip(total, free)]
    return data


def score_stuck(job: tuple[str, list[list]]) -> dict:
    """规则一：数值不动了。数原始数据里会误报几次，再人为弄卡住，看能认出几次。"""
    name, servers = job
    rng = random.Random(name)
    checked = naive = ours = 0
    found: dict[int, list[bool]] = {10: [], 20: [], 40: [], ROUND: []}
    for values in servers:
        usual: deque[int] = deque(maxlen=USUAL_ROUNDS)
        for start in range(0, POINTS, ROUND):
            hour = values[start : start + ROUND]
            if None in hour:
                continue
            runs = equal_runs(hour)
            stuck = find_stuck(runs, max(usual, default=0))
            checked += 1
            # 对照：连着 10 个点不变就算卡住，0 也一样算
            naive += any(len(list(same)) >= 10 for _, same in groupby(hour))
            ours += stuck is not None
            if usual and rng.random() < 0.2:
                for length, results in found.items():
                    at = rng.randrange(ROUND - length + 1)
                    if hour[at]:  # 0 不算卡住，不拿来测
                        broken = hour[:at] + [hour[at]] * length + hour[at + length :]
                        results.append(find_stuck(equal_runs(broken), max(usual)) is not None)
            natural = max((run[1] for run in runs if run != stuck), default=0)
            if natural:
                usual.append(natural)
    return {
        "name": name,
        "checked": checked,
        "naive": naive / checked,
        "ours": ours / checked,
        "found": {length: mean(r) if r else None for length, r in found.items()},
    }


def score_peers(job: tuple[str, list[list]]) -> dict:
    """规则二：和同组比。随机抽几台、抽一小时，看平时会点名几台；再把一台放大，看能认出来吗。"""
    name, servers = job
    rng = random.Random(name)
    window = Window(0, ROUND * STEP, STEP)
    named: dict[int, list[bool]] = {}
    any_named: dict[int, list[bool]] = {}
    single: list[bool] = []
    found: dict[tuple[int, int], list[bool]] = {}
    for size in (4, 6, 8, 12):
        for _ in range(400):
            start = rng.randrange(POINTS // ROUND) * ROUND
            rows = [s[start : start + ROUND] for s in rng.sample(servers, size)]
            if any(None in row for row in rows):
                continue
            flags = [verdict.is_outlier is True for verdict in compare_group(rows, window)]
            named.setdefault(size, []).extend(flags)
            any_named.setdefault(size, []).append(any(flags))
            single += single_point_rule(rows)
            at = rng.randrange(ROUND // 2)
            for times in (2, 3, 5):
                broken = list(rows[0])
                broken[at : at + ROUND // 2] = [v * times for v in broken[at : at + ROUND // 2]]
                verdict = compare_group([broken, *rows[1:]], window)[0]
                found.setdefault((size, times), []).append(verdict.is_outlier is True)
    return {
        "name": name,
        "named": {size: mean(flags) for size, flags in named.items()},
        "any_named": {size: mean(flags) for size, flags in any_named.items()},
        "single": mean(single),
        "found": {key: mean(flags) for key, flags in found.items()},
    }


def single_point_rule(rows: list[list]) -> list[bool]:
    """常见写法：只要有一个点超出同组中位数 3 倍波动，就算这台异常。"""
    limits = [median_and_mad(column) for column in zip(*rows)]
    return [any(abs(v - m) > 3 * s for v, (m, s) in zip(row, limits)) for row in rows]


def score_outage(job: tuple[str, list[list]]) -> dict:
    """规则三：断采半小时。补 0、补上一个值、照实说判断不了，三种做法各得出什么结论。"""
    name, servers = job
    rng = random.Random(name)
    window = Window(0, ROUND * STEP, STEP)
    zero, last, ours = [], [], []
    while len(ours) < 400:
        start = rng.randrange(POINTS // ROUND) * ROUND
        rows = [s[start : start + ROUND] for s in rng.sample(servers, 6)]
        if any(None in row for row in rows):
            continue
        half = ROUND // 2
        good, others = rows[0][:half], rows[1:]
        zero.append(compare_group([good + [0.0] * half, *others], window)[0].is_outlier)
        last.append(compare_group([good + [good[-1]] * half, *others], window)[0].is_outlier)
        samples = [Sample(slot * STEP, value) for slot, value in enumerate(good)]
        ours.append(judge(samples, window).status == "unusable")
    return {
        "name": name,
        "zero_abnormal": mean(result is True for result in zero),
        "zero_normal": mean(result is False for result in zero),
        "last_abnormal": mean(result is True for result in last),
        "last_normal": mean(result is False for result in last),
        "ours": mean(ours),
    }


def score_rounds(job: tuple[str, list[list]]) -> dict:
    """规则四：和前几轮比。走完整流程，每小时一轮，看报出来的有多少是真的新出现。"""
    name, servers = job
    series = [
        MetricSeries(
            name=name,
            labels={"job": "server", "instance": str(number)},
            step_seconds=STEP,
            samples=tuple(Sample(i * STEP, v) for i, v in enumerate(values) if v is not None),
        )
        for number, values in enumerate(servers)
    ]
    snapshot = Snapshot(
        source="Westermo",
        start=0,
        end=POINTS * STEP,
        step_seconds=STEP,
        round_seconds=ROUND * STEP,
        group_by=("job",),
        series=tuple(series),
        metrics={name: Metric()},
    )
    began = time.perf_counter()
    rounds = inspect_snapshot(snapshot)
    seconds = time.perf_counter() - began
    verdicts = [verdict for item in rounds for verdict in item.verdicts]
    states = [v.lifecycle.state for v in verdicts if v.status == "abnormal"]
    return {
        "name": name,
        "total": len(verdicts),
        "abnormal": len(states),
        "new": states.count("new"),
        "flapping": states.count("flapping"),
        "undecidable": sum(v.status == "undecidable" for v in verdicts),
        "seconds": seconds,
        "points": sum(len(item.samples) for item in series),
    }


def percent(value: float | None) -> str:
    return "-" if value is None else f"{value:.1%}"


def table(headers: list[str], rows: list[list]) -> None:
    print("| " + " | ".join(headers) + " |")
    print("|" + "---|" * len(headers))
    for row in rows:
        print("| " + " | ".join(str(cell) for cell in row) + " |")
    print()


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(
            "用法: python3 scripts/evaluate.py <放 system-1.csv 到 system-19.csv 的文件夹>"
        )
    paths = [Path(sys.argv[1]) / f"system-{number}.csv" for number in range(1, 20)]
    missing = [path.name for path in paths if not path.exists()]
    if missing:
        raise SystemExit(f"缺少数据文件 {missing[:3]}，下载命令在 docs/evaluation.md")
    began = time.perf_counter()
    with Pool(4) as pool:
        servers = pool.map(load_server, paths, chunksize=1)
        peers = [s for number, s in enumerate(servers, start=1) if number != IDLE_SERVER]
        stuck_jobs = [(name, [s[name] for s in servers]) for name in STUCK_METRICS]
        peer_jobs = [(name, [s[name] for s in peers]) for name in PEER_METRICS]
        stuck = pool.map_async(score_stuck, stuck_jobs, chunksize=1)
        same = pool.map_async(score_peers, peer_jobs, chunksize=1)
        outage = pool.map_async(score_outage, peer_jobs, chunksize=1)
        rounds = pool.map_async(score_rounds, peer_jobs, chunksize=1)
        stuck, same, outage, rounds = stuck.get(), same.get(), outage.get(), rounds.get()

    lengths = (10, 20, 40, ROUND)
    print("### 数值不动了\n")
    rows = [
        [r["name"], r["checked"], percent(r["naive"]), percent(r["ours"])]
        + [percent(r["found"][length]) for length in lengths]
        for r in stuck
    ]
    changing = [r for r in stuck if r["found"][ROUND] is not None and r["found"][ROUND] > 0]
    average = ["平均", sum(r["checked"] for r in stuck)]
    average += [percent(mean(r[key] for r in stuck)) for key in ("naive", "ours")]
    average += [percent(mean(r["found"][n] or 0 for r in changing)) for n in lengths]
    heads = ["指标", "检查了几个小时", "连着 10 个点不变就报：误报", "本工具：误报"]
    table(heads + [f"卡住 {n} 个点认出" for n in lengths], [*rows, average])

    print("### 和同组比\n")
    print(
        f"有一个点超过 3 倍波动就算：每小时点名 {percent(mean(r['single'] for r in same))} 的机器\n"
    )
    rows = []
    for size in (4, 6, 8, 12):
        cells = [f"{size} 台", percent(mean(r["named"][size] for r in same))]
        cells.append(percent(mean(r["any_named"][size] for r in same)))
        cells += [percent(mean(r["found"][size, times] for r in same)) for times in (2, 3, 5)]
        rows.append(cells)
    heads = ["一组几台", "平时点名的机器", "一组里至少点名一台"]
    table(heads + [f"涨到 {n} 倍认出" for n in (2, 3, 5)], rows)
    rows = [
        [r["name"], percent(r["named"][6]), *(percent(r["found"][6, n]) for n in (2, 3, 5))]
        for r in same
    ]
    table(["指标（6 台一组）", "平时点名的机器", "涨到 2 倍", "涨到 3 倍", "涨到 5 倍"], rows)

    print("### 断采半小时\n")
    keys = ("zero_abnormal", "zero_normal", "last_abnormal", "last_normal", "ours")
    rows = [[r["name"], *(percent(r[key]) for key in keys)] for r in outage]
    rows.append(["平均", *(percent(mean(r[key] for r in outage)) for key in keys)])
    heads = ["补 0：说异常", "补 0：说正常", "补上一个值：说异常", "补上一个值：说正常"]
    table(["指标", *heads, "本工具：说判断不了"], rows)

    print("### 每小时一轮，跑 15 天\n")
    keys = ("total", "abnormal", "new", "flapping", "undecidable")
    rows = [[r["name"], *(r[key] for key in keys), f"{r['seconds']:.1f} 秒"] for r in rounds]
    sums = [sum(r[key] for r in rounds) for key in keys]
    rows.append(["合计", *sums, f"{sum(r['seconds'] for r in rounds):.1f} 秒"])
    table(["指标", "一共几条结论", "异常", "其中新出现", "时好时坏", "判断不了", "用时"], rows)
    points = sum(r["points"] for r in rounds)
    print(f"四项一共用了 {time.perf_counter() - began:.0f} 秒；最后一项处理了 {points:,} 个点")


if __name__ == "__main__":
    main()
