"""openEuler 环境探测：只读采集系统环境与内核能力，输出 JSON 友好字典。

设计原则：
- 所有数据源均为只读文件或标准库调用，不修改系统状态；
- 数据源缺失时记录到 missing_sources，不抛异常；
- 不根据系统名称推断未实际检测到的能力。
"""
from __future__ import annotations

import os
import platform
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = "evbench-env-0.1"


def _read(path: str) -> Optional[str]:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _parse_key_value(text: Optional[str]) -> Dict[str, str]:
    data: Dict[str, str] = {}
    if not text:
        return data
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def _parse_os_release(missing: List[str]) -> Dict[str, Any]:
    text = _read("/etc/os-release")
    if text is None:
        missing.append("/etc/os-release")
    kv = _parse_key_value(text)
    name = kv.get("NAME") or kv.get("PRETTY_NAME") or platform.system()
    os_id = kv.get("ID", "")
    token = "{} {}".format(os_id, name).lower()
    return {
        "id": os_id or None,
        "name": name,
        "version": kv.get("VERSION") or kv.get("VERSION_ID"),
        "version_id": kv.get("VERSION_ID"),
        "pretty_name": kv.get("PRETTY_NAME") or name,
        "is_openeuler": "openeuler" in token,
        "note": "is_openeuler 仅依据 /etc/os-release 判定，不代表已完成能力适配验证",
    }


def _parse_cpu_info() -> Dict[str, str]:
    info: Dict[str, str] = {}
    text = _read("/proc/cpuinfo")
    if not text:
        return info
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key == "model name" and "model_name" not in info:
            info["model_name"] = value.strip()
        elif key == "processor":
            info["_processors"] = str(int(info.get("_processors", "0")) + 1)
    return info


def _physical_cores() -> Optional[int]:
    text = _read("/proc/cpuinfo")
    if not text:
        return None
    pairs = set()
    phys = core = None
    for line in text.splitlines() + [""]:
        if ":" in line:
            k, v = line.split(":", 1)
            k, v = k.strip(), v.strip()
            if k == "physical id":
                phys = v
            elif k == "core id":
                core = v
        if line.strip() == "" and phys is not None and core is not None:
            pairs.add((phys, core))
            phys = core = None
    return len(pairs) if pairs else None


def _cache_sizes(missing: List[str]) -> Dict[str, str]:
    base = Path("/sys/devices/system/cpu/cpu0/cache")
    caches: Dict[str, str] = {}
    if not base.is_dir():
        missing.append(str(base))
        return caches
    for idx in sorted(base.glob("index*")):
        level = _read(str(idx / "level"))
        kind = _read(str(idx / "type"))
        size = _read(str(idx / "size"))
        if level and kind and size:
            caches["L{}_{}".format(level, kind.lower())] = size
    return caches


def _parse_meminfo(missing: List[str]) -> Dict[str, Any]:
    text = _read("/proc/meminfo")
    if text is None:
        missing.append("/proc/meminfo")
        return {}
    out: Dict[str, Any] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        parts = rest.strip().split()
        if not parts:
            continue
        value = int(parts[0]) if parts[0].isdigit() else None
        unit = parts[1].lower() if len(parts) > 1 else ""
        if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree") and value is not None and unit == "kb":
            out[key] = round(value / 1024.0, 1)
    out["_unit"] = "MiB"
    return out


def _parse_psi(missing: List[str]) -> Dict[str, Any]:
    psi: Dict[str, Any] = {}
    for kind in ("cpu", "memory", "io"):
        path = "/proc/pressure/{}".format(kind)
        text = _read(path)
        if text is None:
            psi[kind] = None
            missing.append(path)
            continue
        parsed: Dict[str, Dict[str, float]] = {}
        for line in text.splitlines():
            parts = line.split()
            if not parts:
                continue
            scope = parts[0]
            vals: Dict[str, float] = {}
            for item in parts[1:]:
                if "=" in item:
                    k, v = item.split("=", 1)
                    try:
                        vals[k] = float(v)
                    except ValueError:
                        pass
            parsed[scope] = vals
        psi[kind] = parsed
    return psi


def _capabilities(missing: List[str]) -> Dict[str, Any]:
    caps: Dict[str, Any] = {}

    cgroup_v2 = _read("/sys/fs/cgroup/cgroup.controllers")
    if Path("/sys/fs/cgroup/cgroup.controllers").is_file():
        caps["cgroup_version"] = "2"
        caps["cgroup_controllers"] = cgroup_v2.split() if cgroup_v2 else []
    elif Path("/sys/fs/cgroup").is_dir():
        caps["cgroup_version"] = "1"
        caps["cgroup_controllers"] = []
    else:
        caps["cgroup_version"] = None
        caps["cgroup_controllers"] = []
        missing.append("/sys/fs/cgroup")

    paranoid = _read("/proc/sys/kernel/perf_event_paranoid")
    if paranoid is None:
        missing.append("/proc/sys/kernel/perf_event_paranoid")
    caps["perf_event_paranoid"] = int(paranoid) if paranoid and paranoid.lstrip("-").isdigit() else None

    tracing = None
    for candidate in ("/sys/kernel/tracing", "/sys/kernel/debug/tracing"):
        p = Path(candidate)
        if (p / "available_events").exists() or (p / "trace").exists():
            tracing = candidate
            break
    caps["tracefs"] = tracing
    if tracing is None:
        missing.append("tracefs(/sys/kernel/tracing)")

    caps["cpufreq_governor"] = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    if caps["cpufreq_governor"] is None:
        missing.append("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")

    caps["psi"] = _parse_psi(missing)
    return caps


def probe() -> Dict[str, Any]:
    """采集一次环境快照，返回可 JSON 序列化的字典。"""
    missing: List[str] = []
    os_info = _parse_os_release(missing)
    release = platform.release()
    version = platform.version()
    uname_info = getattr(os, "uname", lambda: None)()

    kernel = {
        "release": release,
        "version": version,
        "machine": platform.machine(),
        "system": platform.system(),
        "cmdline": _read("/proc/cmdline"),
    }
    if kernel["cmdline"] is None:
        missing.append("/proc/cmdline")
    if uname_info is not None:
        kernel["nodename"] = uname_info.nodename

    cpuinfo = _parse_cpu_info()
    if not cpuinfo:
        missing.append("/proc/cpuinfo")
    logical = os.cpu_count()
    logical_note = None
    if logical and cpuinfo.get("_processors") and int(cpuinfo["_processors"]) != logical:
        logical_note = "os.cpu_count() 与 /proc/cpuinfo processor 数不一致，可能受 CPU 亲和性/容器限制"
    cpu = {
        "logical_count": logical,
        "physical_cores": _physical_cores(),
        "model_name": cpuinfo.get("model_name") or platform.processor() or None,
        "cache": _cache_sizes(missing),
        "logical_count_note": logical_note,
    }

    env = {
        "schema_version": SCHEMA_VERSION,
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "tool": "evbench.env_probe",
        "os": os_info,
        "kernel": kernel,
        "cpu": cpu,
        "memory": _parse_meminfo(missing),
        "capabilities": _capabilities(missing),
        "missing_sources": missing,
    }
    return env


if __name__ == "__main__":  # pragma: no cover
    import json

    print(json.dumps(probe(), ensure_ascii=False, indent=2))
