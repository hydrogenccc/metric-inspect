# metric-inspect

给一段监控数据，说清楚三件事：**哪台机器不对、依据是什么、数据够不够下结论。**

不用固定阈值，而是拿每台机器和同组的其他机器比。只用 Python 自带的库，3.9 以上就能跑。

## 它写出来的报告

下面这份来自 `examples/lab`：6 个一样的服务，被人为弄坏了几处。

> # 巡检报告 · 第 6 轮
>
> **3 台要看：4 条异常，5 条判断不了，9 条正常。**
>
> | 哪台 | 异常 | 判断不了 |
> |---|---|---|
> | worker-5 | cpu（新出现） | latency、load |
> | worker-2 | cpu（持续中）、latency（持续中）、load（持续中） | - |
> | worker-4 | - | cpu、latency、load |

每条异常都带着依据：

> **cpu · worker-2**　比同组高：它 22.3%，同组 5.7%，持续 28 秒
>
> ```text
> 这一台  ▇▆▆▆▇▇▇▇█▇▇█▇▇▇█▇▇▇▇▆▆▆▆▇▇▇▇▆▅
> 同　组  ▃▃▂▂▂▂▂▂▂▂▃▂▃▂▃▂▃▃▃▂▂▂▃▃▃▃▃▃▃▃
> ```
>
> | 查了什么 | 看到的 | 门槛 |
> |---|---|---|
> | 数据够不够 | 能用的点占 100%；数据完整 | 至少 20 个点，缺的不超过 20% |
> | 和同组比 | 5 台一起比；最长一段偏高有 28 个点；差 16.6% | 每个点都差 4.6% 以上，连续至少 6 个点 |
> | 和前几轮比 | 连续 4 轮异常 | 最近 6 轮来回变 3 次算时好时坏 |

完整的一份在 [examples/lab/report.md](examples/lab/report.md)。worker-4 当时已经挂了，所以是“判断不了”，不是“正常”。

## 马上试一下

不用装任何东西，也不用 Prometheus：

```bash
git clone https://github.com/hydrogenccc/metric-inspect
cd metric-inspect
PYTHONPATH=src python3 -m metric_inspect replay examples/lab/snapshot.json --round 6
```

`--round 8` 是另一种情况：所有机器的流量一起翻倍，一台都不会被冤枉，但会提醒“整组一起变了”。

## 自己弄坏一次

要有 Docker。约 4 分半，会起 6 个服务和一个真的 Prometheus，按计划弄慢、挂掉、冻住其中几台，最后写出报告：

```bash
python3 lab/run.py          # 结果在 outputs/lab/
python3 lab/run.py --keep   # 跑完不关，可以打开 http://127.0.0.1:19090 自己查
```

故障计划就是 `lab/run.py` 里的 `PLAN`，可以随便改。

## 用在自己的 Prometheus 上

照着 `lab/queries.json` 写一份配置：每个指标一条 PromQL，以及按哪些标签分组。然后：

```bash
pip install -e .
metric-inspect export --url http://127.0.0.1:9090 --config my-queries.json --rounds 8 --out snapshot.json
metric-inspect replay snapshot.json --out report.md --json report.json
```

`export` 只读不写，把查到的数据存成一个文件；`replay` 不联网，同一个文件每次得出一样的结论。`report.json` 给别的程序读。

快照里有机器名和指标，发给别人之前先看一眼。

## 怎么判断的

| 步骤 | 做什么 | 为什么 |
|---|---|---|
| 1. 查数据 | 有没有断档、空值、数值不动了。缺的超过 20% 就不下结论 | 采集停了，图上就没有异常的点，会被当成“一切正常” |
| 2. 和同组比 | 每个时刻取同组的中位数，差得够多、够久才算异常 | 流量涨了大家一起涨，那不是哪一台的问题 |
| 3. 和前几轮比 | 新出现、持续中、时好时坏、已恢复 | 先看刚变坏的，不要每小时重复看同一条 |
| 4. 给依据 | 看到了什么、门槛多少、门槛为什么这样定 | 没有依据的结论没法复查 |

门槛都写在各个文件的最上面，旁边有注释说明理由：`coverage.py`、`peers.py`、`lifecycle.py`。流程在 `rounds.py`。

## 准不准

在 19 台真实服务器 15 天的公开数据上（选门槛用的是另外 15 天）：

- “数值不动了”的误报是 0.1%。如果写成“连着 10 个点不变就报”，是 30.2%。
- 平时每小时点名 1.5%～2.5% 的机器。如果写成“有一个点超出就算”，是 72.5%。
- 代价是不灵敏：其中一台涨到 2 倍，只认出四分之一；涨到 5 倍，认出四分之三。

在 6 台完全一样的 Docker 服务上：882 次判断 0 次误报；其中一台慢 2 倍，18 次认出 17 次；慢 3 倍全部认出；慢 1.5 倍多半认不出。

完整的数字、量法和局限在 [docs/evaluation.md](docs/evaluation.md)。

## 不适合什么

- **每台本来就不一样的机器。** 比如一主多从的数据库、各跑各的任务的服务器。同组对比要求大家本来应该差不多。
- **少于 4 台的组。** 会直接写“判断不了”。
- **大家一起变坏。** 只会提醒整组变了，说不清是流量涨了还是真的坏了。
- **磁盘快满、证书快过期。** 这类和同伴无关的事，用固定阈值更合适。
- **从头到尾没出现过的机器。** 工具不知道它存在，要另外核对清单。

## 和已有工具的关系

单个环节都有成熟的做法，这里做的是把它们串起来，并且让每条结论说得出理由。

| 已有的 | 它做什么 | 什么时候直接用它 |
|---|---|---|
| [VictoriaMetrics `outliers_mad`](https://docs.victoriametrics.com/victoriametrics/metricsql/#outliers_mad) | 查询时选出有点超出同组范围的曲线 | 想在看板上快速扫一眼 |
| [Datadog outlier monitor](https://docs.datadoghq.com/monitors/types/outlier/) | 同组离群告警，商业产品 | 已经在用 Datadog |
| [grafana/augurs](https://github.com/grafana/augurs) | 时间序列算法库（Rust），有离群检测 | 要更多算法，自己搭流程 |
| [ioos_qc](https://github.com/ioos/ioos_qc)、[Pecos](https://github.com/sandialabs/pecos) | 传感器数据的质量检查，包括断档和数值不动 | 数据来自传感器 |
| [Nagios 的 flapping 检测](https://assets.nagios.com/downloads/nagioscore/docs/nagioscore/4/en/flapping.html) | 识别时好时坏的服务 | 已经在用 Nagios |
| [cloudflare/pint](https://github.com/cloudflare/pint) | 检查 Prometheus 规则写得对不对 | 问题出在规则，不在机器 |

## 代码在哪

```text
src/metric_inspect/
  rounds.py      主流程，先看这个
  series.py      点、曲线、时间范围
  coverage.py    第 1 步：数据能不能用
  peers.py       第 2 步：和同组比
  lifecycle.py   第 3 步：和前几轮比
  verdict.py     第 4 步：合成结论和依据
  report.py      写报告
  snapshot.py    快照文件的读写
  prometheus.py  查 Prometheus，只有这里会联网
  cli.py         命令行
lab/             Docker 实验环境
examples/lab/    一次真实实验的快照和报告
scripts/         打分用的脚本
```

跑测试：`pip install -e ".[dev]"`，然后 `pytest`。

接下来的计划在 [ROADMAP.md](ROADMAP.md)。许可证是 MIT。
