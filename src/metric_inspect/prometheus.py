"""从 Prometheus 查一段时间的数据。只有这个文件会访问网络。

用的是范围查询接口 /api/v1/query_range：给一条 PromQL、开始、结束、步长，
它返回每条曲线在每个时刻的值。
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

from metric_inspect.series import MetricSeries, Sample

# Prometheus 规定一条曲线一次最多返回 11000 个点，超了直接报错。
MAX_POINTS = 11_000

# 不走系统代理。Prometheus 一般在本机或内网，电脑开着代理软件时，请求会被带到外面去，连不上。
_opener = build_opener(ProxyHandler({}))


class PrometheusError(RuntimeError):
    """查询失败。错误信息里带上 Prometheus 自己说的原因。"""


def parse_value(text: str) -> float | None:
    """Prometheus 用字符串表示数字。NaN 和 Inf 没法参与比较，变成 None（采到了，但值没法用）。"""
    value = float(text)
    return value if math.isfinite(value) else None


def parse_matrix(payload: Mapping[str, Any], name: str, step_seconds: int) -> list[MetricSeries]:
    """把返回的内容变成曲线。

    返回内容长这样（省略了无关字段）：
    {"status": "success",
     "data": {"resultType": "matrix",
              "result": [{"metric": {"instance": "worker-1"}, "values": [[1000, "0.5"]]}]}}
    """
    if payload.get("status") != "success":
        raise PrometheusError(payload.get("error", "Prometheus 没有说明原因"))
    data = payload["data"]
    if data["resultType"] != "matrix":
        raise PrometheusError(f"要的是一段时间的数据（matrix），返回的是 {data['resultType']}")
    series = []
    for item in data["result"]:
        # __name__ 是 Prometheus 存指标名的内部标签，算过 rate 之后就没有了，统一去掉。
        labels = {key: value for key, value in item["metric"].items() if key != "__name__"}
        samples = tuple(
            Sample(round(timestamp), parse_value(value)) for timestamp, value in item["values"]
        )
        series.append(MetricSeries(name, labels, step_seconds, samples))
    return series


def query_range(
    base_url: str, query: str, name: str, start: int, end: int, step_seconds: int
) -> list[MetricSeries]:
    """查 [start, end) 这段时间。查出来是空的就报错：多半是 PromQL 写错了，不是“没有异常”。"""
    if (end - start) // step_seconds > MAX_POINTS:
        raise PrometheusError(f"一次最多查 {MAX_POINTS} 个点：缩短时间，或者把步长调大")
    # Prometheus 的结束时间是包含在内的，减一步，才是“不含 end”。
    parameters = {"query": query, "start": start, "end": end - step_seconds, "step": step_seconds}
    payload = _get(f"{base_url.rstrip('/')}/api/v1/query_range?{urlencode(parameters)}")
    series = parse_matrix(payload, name, step_seconds)
    if not series:
        raise PrometheusError(f"{name} 查出来是空的，检查 PromQL 和时间范围: {query}")
    return series


def server_time(base_url: str) -> float:
    """问 Prometheus 现在几点。它和本机的时钟可能差几秒，以它的为准。"""
    return float(_get(f"{base_url.rstrip('/')}/api/v1/query?query=time()")["data"]["result"][1])


def _get(url: str) -> dict[str, Any]:
    address = url.split("/api")[0]
    try:
        with _opener.open(url, timeout=15) as response:
            body = response.read()
    except HTTPError as error:
        # PromQL 写错时返回 400，原因在正文里，不读出来就只能看到一句 Bad Request。
        body = error.read()
        try:
            message = json.loads(body)["error"]
        except (ValueError, KeyError, TypeError):
            message = body[:200].decode("utf-8", "replace")
        raise PrometheusError(f"HTTP {error.code}: {message}") from error
    except (OSError, HTTPException) as error:
        # 连不上、超时是 OSError；对方刚启动、话没说完就挂断是 HTTPException。
        raise PrometheusError(f"连不上 {address}: {error}") from error
    try:
        return json.loads(body)
    except ValueError as error:
        raise PrometheusError(
            f"{address} 返回的不是 JSON，确认一下这是 Prometheus 的地址"
        ) from error
