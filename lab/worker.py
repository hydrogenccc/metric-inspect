"""一个假的线上服务。它自己给自己发请求，把指标放在 /metrics 上。

它不是随机数生成器：每个请求真的占用 CPU、真的会排队，所以指标的抖动是真的。

/metrics            Prometheus 来抓的页面
/control?slow=4     每个请求慢 4 倍
/control?traffic=2  请求量变成 2 倍
/control?freeze=1   页面还能打开，但里面的数不再更新（采集“假活着”，最难发现的一种）
"""

import queue
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

REQUESTS_PER_SECOND = 20
WORK_SECONDS = 0.003

settings = {"slow": 1.0, "traffic": 1.0, "freeze": 0.0}
totals = {"requests": 0, "seconds": 0.0, "load": 0.0}
waiting = queue.Queue()
frozen_page = None


def send_requests():
    """请求到来的间隔是随机的，和真实流量一样有时扎堆。"""
    while True:
        time.sleep(random.expovariate(REQUESTS_PER_SECOND * settings["traffic"]))
        waiting.put(time.perf_counter())


def handle_requests():
    """一次处理一个。处理不过来时后面的要排队，排队的时间也算进耗时。"""
    while True:
        arrived = waiting.get()
        finish = time.perf_counter() + WORK_SECONDS * settings["slow"] * random.uniform(0.7, 1.3)
        while time.perf_counter() < finish:
            pass  # 空转，真的占用 CPU
        totals["seconds"] += time.perf_counter() - arrived
        totals["requests"] += 1


def update_load():
    """平均同时有几个请求在处理或排队。每秒更新，旧的值慢慢淡出，和 Linux 的 load 一个思路。"""
    before = 0.0
    while True:
        time.sleep(1)
        now = totals["seconds"]
        totals["load"] = totals["load"] * 0.8 + (now - before) * 0.2
        before = now


def metrics_page():
    return f"""\
# HELP process_cpu_seconds_total 进程一共用了多少秒 CPU
# TYPE process_cpu_seconds_total counter
process_cpu_seconds_total {time.process_time():.6f}
# HELP worker_request_seconds 请求耗时，包括排队
# TYPE worker_request_seconds summary
worker_request_seconds_sum {totals["seconds"]:.6f}
worker_request_seconds_count {totals["requests"]}
# HELP worker_load 平均同时有几个请求在处理或排队
# TYPE worker_load gauge
worker_load {totals["load"]:.6f}
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        global frozen_page
        url = urlsplit(self.path)
        if url.path == "/metrics":
            body = frozen_page or metrics_page()
        elif url.path == "/control":
            changes = {key: float(value) for key, value in parse_qsl(url.query) if key in settings}
            settings.update(changes)
            if "freeze" in changes:
                frozen_page = metrics_page() if changes["freeze"] else None
            body = f"{settings}\n"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass  # 每秒被抓一次，不打日志


if __name__ == "__main__":
    for job in (send_requests, handle_requests, update_load):
        threading.Thread(target=job, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
