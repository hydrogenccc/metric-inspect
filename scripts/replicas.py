"""在 6 台真正一样的服务上，量误报和检出。要 Docker，约 27 分钟。

python3 scripts/replicas.py           跑一次，数据存在 outputs/replicas.json
python3 scripts/replicas.py --reuse   不重新跑，用上次的数据再算一遍（改了门槛想看效果时用）

为什么还要这一份：Westermo 那 19 台服务器各干各的，本来就不一样，点名的里面有真的差别。
这里 6 台跑同一份代码、同样的流量，没动手脚的时候点名任何一台，都是误报。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "lab")]

import run as lab  # noqa: E402

from metric_inspect import Snapshot, inspect_snapshot, load_snapshot, save_snapshot  # noqa: E402
from metric_inspect.cli import export_snapshot  # noqa: E402

DATA = ROOT / "outputs" / "replicas.json"
HEALTHY_ROUNDS = 34
SLOW_TIMES = (1.5, 2, 3)

# {第几轮: (哪台, 慢几倍)}。每台把三种程度各轮一遍，一轮只动一台。
FAULTS = {
    HEALTHY_ROUNDS + 1 + index: (worker, times)
    for index, (times, worker) in enumerate((t, w) for t in SLOW_TIMES for w in lab.WORKERS)
}


def build_plan() -> list[tuple[int, str, str]]:
    plan = []
    for number, (worker, times) in FAULTS.items():
        if number - 1 in FAULTS:
            plan.append((number, FAULTS[number - 1][0], "slow=1"))
        plan.append((number, worker, f"slow={times}"))
    return plan


def run_experiment() -> Snapshot:
    config = json.loads((ROOT / "lab" / "queries.json").read_text(encoding="utf-8"))
    lab.PLAN, lab.ROUNDS = build_plan(), max(FAULTS)
    try:
        lab.compose("up", "-d", "--force-recreate")
        lab.wait_until_ready()
        start, end = lab.run_experiment(config)
        return export_snapshot(lab.PROMETHEUS, config, start, end, "6 台一样的服务")
    finally:
        lab.compose("down", "-t", "1")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reuse", action="store_true", help="用上次的数据再算一遍")
    if parser.parse_args().reuse:
        if not DATA.exists():
            raise SystemExit("还没有上次的数据，先不带 --reuse 跑一次")
        snapshot = load_snapshot(DATA)
    elif not shutil.which("docker"):
        raise SystemExit("找不到 docker 命令")
    else:
        snapshot = run_experiment()
        save_snapshot(DATA, snapshot)

    healthy: dict[str, list[bool]] = defaultdict(list)
    found: dict[tuple[str, float], list[bool]] = defaultdict(list)
    for item in inspect_snapshot(snapshot):
        worker, times = FAULTS.get(item.number, ("", 0))
        for verdict in item.verdicts:
            abnormal = verdict.status == "abnormal"
            if verdict.member == worker:
                found[verdict.metric, times].append(abnormal)
            else:
                healthy[verdict.metric].append(abnormal)
    print("\n| 指标 | 误报 | " + " | ".join(f"慢 {t:g} 倍认出" for t in SLOW_TIMES) + " |")
    print("|---|---|" + "---|" * len(SLOW_TIMES))
    for metric, flags in healthy.items():
        cells = [f"{sum(found[metric, t])}/{len(found[metric, t])}" for t in SLOW_TIMES]
        print(f"| {metric} | {sum(flags)}/{len(flags)} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
