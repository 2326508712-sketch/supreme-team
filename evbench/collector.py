"""数据采集器：/proc/stat 系统采样 + 子进程资源统计（RUSAGE_CHILDREN）。

所有接口在非 Linux 或数据源缺失时会降级为空数据，由上层标记为“采集不可用”，
不会用 0 值伪装成真实测量结果。
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # Windows 上无 resource 模块；仅用于非目标平台的功能冒烟
    import resource
except ImportError:  # pragma: no cover
    resource = None  # type: ignore[assignment]

CPU_FIELDS = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")


def read_proc_stat_cpu() -> Optional[Dict[str, float]]:
    """读取 /proc/stat 首行，返回各字段的 jiffies 计数与 busy/idle 派生值。"""
    try:
        first = Path("/proc/stat").read_text(encoding="ascii", errors="replace").splitlines()[0]
    except (OSError, IndexError):
        return None
    parts = first.split()
    if not parts or parts[0] != "cpu" or len(parts) < 8:
        return None
    values = [int(x) for x in parts[1:9]]
    out = dict(zip(CPU_FIELDS, values))
    idle_all = out["idle"] + out["iowait"]
    total = sum(values)
    out["idle_all"] = idle_all
    out["busy"] = total - idle_all
    return out


def read_loadavg() -> Optional[float]:
    try:
        return float(Path("/proc/loadavg").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


class ProcStatSampler:
    """后台线程按固定间隔采样整机 CPU 利用率。"""

    def __init__(self, interval: float = 0.05):
        self.interval = max(0.01, interval)
        self.samples: List[Dict[str, Any]] = []
        self.supported = False
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._t0 = 0.0
        self._prev: Optional[Dict[str, float]] = None

    def _emit(self, cur: Optional[Dict[str, float]]) -> None:
        if cur is None:
            return
        if self._prev is not None:
            d_total = (cur["busy"] + cur["idle_all"]) - (self._prev["busy"] + self._prev["idle_all"])
            d_busy = cur["busy"] - self._prev["busy"]
            d_iowait = cur["iowait"] - self._prev["iowait"]
            if d_total > 0:
                self.samples.append(
                    {
                        "t_s": round(time.perf_counter() - self._t0, 4),
                        "system_cpu_util": round(d_busy / d_total, 4),
                        "iowait_ratio": round(max(d_iowait, 0) / d_total, 4),
                        "loadavg_1m": read_loadavg(),
                    }
                )
        self._prev = cur

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self._emit(read_proc_stat_cpu())
        self._emit(read_proc_stat_cpu())

    def start(self) -> "ProcStatSampler":
        self._t0 = time.perf_counter()
        self._prev = read_proc_stat_cpu()
        self.supported = self._prev is not None
        if self.supported:
            self._thread = threading.Thread(target=self._run, name="evbench-procstat", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> List[Dict[str, Any]]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        return self.samples


RUSAGE_SUM_FIELDS = ("user_s", "sys_s", "minflt", "majflt", "voluntary_ctx", "involuntary_ctx")


def read_children_rusage() -> Dict[str, Any]:
    """读取已回收子进程累计资源用量（Linux 上包含子进程上下文切换计数）。"""
    if resource is None:
        return {"user_s": 0.0, "sys_s": 0.0, "minflt": 0, "majflt": 0, "voluntary_ctx": 0,
                "involuntary_ctx": 0, "maxrss_kb": 0}
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {
        "user_s": float(r.ru_utime),
        "sys_s": float(r.ru_stime),
        "minflt": int(r.ru_minflt),
        "majflt": int(r.ru_majflt),
        "voluntary_ctx": int(getattr(r, "ru_nvcsw", 0)),
        "involuntary_ctx": int(getattr(r, "ru_nivcsw", 0)),
        "maxrss_kb": int(r.ru_maxrss),
    }


def rusage_supported() -> bool:
    """判断当前平台是否提供非零的子进程 CPU 记账（仅用于标注数据可信度）。"""
    return resource is not None and sys.platform.startswith("linux")


def diff_rusage(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in RUSAGE_SUM_FIELDS:
        out[key] = max(0, after.get(key, 0) - before.get(key, 0))
    out["maxrss_kb"] = after.get("maxrss_kb", 0)
    return out
