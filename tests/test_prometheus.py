"""和 Prometheus 打交道的部分。起一个假的 HTTP 服务来测，不需要真的 Prometheus。"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from metric_inspect.prometheus import PrometheusError, parse_matrix, query_range


def matrix(*values, **labels):
    result = [{"metric": labels, "values": list(values)}]
    return {"status": "success", "data": {"resultType": "matrix", "result": result}}


def test_values_are_converted_and_nan_becomes_none():
    payload = matrix([1000, "0.5"], [1001, "NaN"], [1002, "+Inf"], instance="a", __name__="cpu")
    (series,) = parse_matrix(payload, "cpu", 1)
    assert [sample.value for sample in series.samples] == [0.5, None, None]
    assert series.labels == {"instance": "a"}


def test_error_from_prometheus_is_passed_on():
    with pytest.raises(PrometheusError, match="查询太大"):
        parse_matrix({"status": "error", "error": "查询太大"}, "cpu", 1)


def test_wrong_result_type_is_explained():
    payload = {"status": "success", "data": {"resultType": "vector", "result": []}}
    with pytest.raises(PrometheusError, match="matrix"):
        parse_matrix(payload, "cpu", 1)


@pytest.fixture
def fake_prometheus():
    """answer 可以换成任何 (状态码, 内容)。收到的参数记在 seen 里。"""

    class Handler(BaseHTTPRequestHandler):
        answer = (200, matrix([1000, "1"], instance="a"))
        seen = {}

        def do_GET(self):
            Handler.seen = parse_qs(urlsplit(self.path).query)
            status, body = Handler.answer
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.url = f"http://127.0.0.1:{server.server_port}"
    yield Handler
    server.shutdown()


def test_end_is_excluded(fake_prometheus):
    """Prometheus 的 end 包含在内，所以要少要一步，否则两轮会重复算同一个点。"""
    query_range(fake_prometheus.url, "up", "up", 1000, 1060, 15)
    assert fake_prometheus.seen["end"] == ["1045"]


def test_bad_promql_shows_the_reason(fake_prometheus):
    fake_prometheus.answer = (400, {"status": "error", "error": "parse error: 少了括号"})
    with pytest.raises(PrometheusError, match="少了括号"):
        query_range(fake_prometheus.url, "up{", "up", 1000, 1060, 15)


def test_empty_result_is_an_error_not_silence(fake_prometheus):
    empty = {"status": "success", "data": {"resultType": "matrix", "result": []}}
    fake_prometheus.answer = (200, empty)
    with pytest.raises(PrometheusError, match="空的"):
        query_range(fake_prometheus.url, "upp", "up", 1000, 1060, 15)


def test_connection_dropped_without_an_answer(fake_prometheus):
    """Prometheus 刚启动时会这样：连上了，但对方一句话没说就挂断。"""
    fake_prometheus.do_GET = lambda self: self.connection.close()
    with pytest.raises(PrometheusError, match="连不上"):
        query_range(fake_prometheus.url, "up", "up", 1000, 1060, 15)


def test_login_page_instead_of_json(fake_prometheus):
    fake_prometheus.do_GET = lambda self: self.wfile.write(b"HTTP/1.0 200 OK\r\n\r\n<html>")
    with pytest.raises(PrometheusError, match="不是 JSON"):
        query_range(fake_prometheus.url, "up", "up", 1000, 1060, 15)


def test_too_many_points_is_refused_before_asking():
    with pytest.raises(PrometheusError, match="11000"):
        query_range("http://127.0.0.1:1", "up", "up", 0, 20_000, 1)
