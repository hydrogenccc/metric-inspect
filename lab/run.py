"""做一次 4 分钟的故障实验：起环境 → 按计划弄坏 → 存快照 → 写报告。

python3 lab/run.py          跑完自动关掉
python3 lab/run.py --keep   跑完不关，可以打开 http://127.0.0.1:19090 自己写 PromQL
                            用完关掉：docker compose -f lab/compose.yaml down
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from metric_inspect.cli import export_snapshot  # noqa: E402
from metric_inspect.cli import main as metric_inspect  # noqa: E402
from metric_inspect.prometheus import PrometheusError, query_range, server_time  # noqa: E402
from metric_inspect.snapshot import save_snapshot  # noqa: E402

PROMETHEUS = "http://127.0.0.1:19090"
COMPOSE = ["docker", "compose", "-f", str(ROOT / "lab" / "compose.yaml")]
WORKERS = [f"worker-{n}" for n in range(1, 7)]
ROUNDS = 8
WARM_UP_SECONDS = 20
# 提前 3 秒动手：rate 算的是过去 5 秒，指标会晚一点才跟上来。
EARLY_SECONDS = 3

# (第几轮开始时, 哪台, 做什么)
PLAN = [
    (3, "worker-2", "slow=4"),  # 变慢，第 3 到 6 轮
    (3, "worker-6", "slow=4"),  # 时好时坏：3、5、7 轮慢，中间正常
    (4, "worker-6", "slow=1"),
    (5, "worker-4", "kill"),  # 直接挂掉，第 5、6 轮
    (5, "worker-6", "slow=4"),
    (6, "worker-5", "freeze=1"),  # 指标页面冻住，一直到最后
    (6, "worker-6", "slow=1"),
    (7, "worker-2", "slow=1"),
    (7, "worker-4", "start"),
    (7, "worker-6", "slow=4"),
    (8, "worker-6", "slow=1"),
    *((8, worker, "traffic=2") for worker in WORKERS),  # 流量翻倍，大家一起涨
]

opener = build_opener(ProxyHandler({}))  # 不走系统代理


def compose(*args: str) -> None:
    subprocess.run([*COMPOSE, *args], check=True, capture_output=True, text=True)


def do(worker: str, action: str) -> None:
    if action in ("kill", "start"):
        compose(action, worker)
    else:
        port = 18000 + int(worker[-1])
        opener.open(f"http://127.0.0.1:{port}/control?{action}", timeout=5).read()


def wait_until_ready(timeout: int = 90) -> None:
    """等 6 台都被 Prometheus 抓到。容器启动了，不等于里面的服务已经能用。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            now = int(server_time(PROMETHEUS))
            up = query_range(PROMETHEUS, 'up{job="worker"}', "up", now - 1, now + 1, 1)
            if sum(series.samples[-1].value == 1 for series in up) == len(WORKERS):
                return
        except PrometheusError:
            pass
        time.sleep(1)
    raise SystemExit("等了 90 秒，还有服务没起来：docker compose -f lab/compose.yaml ps 看看")


def run_experiment(config: dict) -> tuple:
    seconds = config["round_seconds"]
    start = int(server_time(PROMETHEUS)) + 1 + WARM_UP_SECONDS
    offset = server_time(PROMETHEUS) - time.time()  # 虚拟机和本机的时钟差

    def wait_for(moment: float) -> None:
        time.sleep(max(0.0, moment - offset - time.time()))

    print(f"先热身 {WARM_UP_SECONDS} 秒，然后跑 {ROUNDS} 轮，每轮 {seconds} 秒")
    for number, worker, action in PLAN:
        wait_for(start + (number - 1) * seconds - EARLY_SECONDS)
        do(worker, action)
        print(f"  第 {number} 轮前  {worker}  {action}", flush=True)
    end = start + ROUNDS * seconds
    wait_for(end + 2)  # 等最后几个点进库
    return start, end


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", action="store_true", help="跑完不关环境")
    parser.add_argument("--out", default=str(ROOT / "outputs" / "lab"), help="结果放哪")
    options = parser.parse_args()
    if not shutil.which("docker"):
        print("找不到 docker 命令。没有 Docker 也能用：直接 replay examples/lab/snapshot.json")
        return 1
    config = json.loads((ROOT / "lab" / "queries.json").read_text(encoding="utf-8"))
    out = Path(options.out)
    try:
        compose("up", "-d", "--force-recreate")
        wait_until_ready()
        start, end = run_experiment(config)
        source = f"Docker 实验环境：{len(WORKERS)} 个服务 + Prometheus，故障计划见 lab/run.py"
        snapshot = export_snapshot(PROMETHEUS, config, start, end, source)
    except PrometheusError as error:
        print(f"没有完成: {error}")
        return 1
    except subprocess.CalledProcessError as error:
        print(f"docker 出错（没打开的话先打开它，用 Colima 就运行 colima start）:\n{error.stderr}")
        return 1
    finally:
        if not options.keep:  # 中途出错或按了 Ctrl+C，也要把环境关掉
            subprocess.run([*COMPOSE, "down", "-t", "1"], capture_output=True, check=False)
    save_snapshot(out / "snapshot.json", snapshot)
    return metric_inspect(["replay", str(out / "snapshot.json"), "--out", str(out / "report.md")])


if __name__ == "__main__":
    raise SystemExit(main())
