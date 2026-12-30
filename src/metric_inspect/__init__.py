"""metric-inspect：给一段监控数据，说清哪台不对、依据是什么、数据够不够下结论。"""

from metric_inspect.rounds import inspect_snapshot
from metric_inspect.snapshot import Metric, Snapshot, load_snapshot, save_snapshot

__version__ = "0.1.0"
__all__ = ["Metric", "Snapshot", "inspect_snapshot", "load_snapshot", "save_snapshot"]
