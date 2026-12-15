"""实验质量评分（EQ-v0.1）。

首版只实现“实验质量评分”，用于约束实验记录是否完整、稳定、可复现；
性能总分 EVPS 需要基准平台标定，首版不输出伪精确的数值。
"""
from __future__ import annotations

from typing import Any, Dict, List

QUALITY_WEIGHTS = {
    "environment_completeness": 20,
    "parameter_completeness": 20,
    "run_stability": 20,
    "raw_data_completeness": 20,
    "reproducibility": 20,
}

PERFORMANCE_SCORE = {
    "name": "EVPS",
    "version": "evps-0.1-planning",
    "status": "not_calibrated",
    "value": None,
    "reason": "六维权重尚未经基准平台与敏感性实验标定；首版只输出原始指标与实验质量评分，避免伪精确分数误导。",
}


def _grade(total: float) -> str:
    if total >= 90:
        return "A"
    if total >= 75:
        return "B"
    if total >= 60:
        return "C"
    return "D"


def quality_score(
    env: Dict[str, Any],
    config: Dict[str, Any],
    aggregates: Dict[int, Dict[str, Any]],
    raw_checks: Dict[str, bool],
    repro_checks: Dict[str, bool],
    git_commit: str = "unknown",
) -> Dict[str, Any]:
    caps = env.get("capabilities", {}) or {}
    env_items = [
        bool(env.get("os", {}).get("pretty_name")),
        bool(env.get("kernel", {}).get("release")),
        bool(env.get("kernel", {}).get("cmdline")),
        bool(env.get("cpu", {}).get("model_name")),
        env.get("cpu", {}).get("logical_count") is not None,
        bool(env.get("memory", {}).get("MemTotal")),
        caps.get("cgroup_version") is not None,
        caps.get("perf_event_paranoid") is not None,
        isinstance((caps.get("psi") or {}).get("cpu"), dict),
    ]
    env_score = 100.0 * sum(env_items) / len(env_items)

    params = config.get("params", config)
    param_items = [
        bool(config.get("workload_id")),
        bool(config.get("dataset_manifest_sha256")),
        bool(params.get("workers")),
        int(params.get("repeats", 0)) >= 3,
        int(params.get("warmup", 0)) >= 1,
        bool(config.get("command")),
    ]
    param_score = 100.0 * sum(param_items) / len(param_items)

    cvs: List[float] = []
    for agg in aggregates.values():
        cv = agg.get("throughput_cv")
        if cv is not None and int(agg.get("repeats", 0)) >= 2:
            cvs.append(cv)
    if cvs:
        parts = []
        for cv in cvs:
            if cv <= 0.02:
                parts.append(100.0)
            elif cv <= 0.05:
                parts.append(80.0)
            elif cv <= 0.10:
                parts.append(60.0)
            else:
                parts.append(40.0)
        stability_score = sum(parts) / len(parts)
    else:
        stability_score = 0.0

    raw_score = 100.0 * sum(1 for ok in raw_checks.values() if ok) / max(len(raw_checks), 1)
    repro_score = 100.0 * sum(1 for ok in repro_checks.values() if ok) / max(len(repro_checks), 1)

    dims = {
        "environment_completeness": env_score,
        "parameter_completeness": param_score,
        "run_stability": stability_score,
        "raw_data_completeness": raw_score,
        "reproducibility": repro_score,
    }
    total = sum(dims[k] * QUALITY_WEIGHTS[k] for k in QUALITY_WEIGHTS) / 100.0

    return {
        "name": "EVBench 实验质量评分",
        "version": "eq-0.1",
        "total": round(total, 1),
        "grade": _grade(total),
        "weights": QUALITY_WEIGHTS,
        "dimensions": {k: round(v, 1) for k, v in dims.items()},
        "checks": {
            "environment_items_passed": "{} / {}".format(sum(env_items), len(env_items)),
            "parameter_items_passed": "{} / {}".format(sum(param_items), len(param_items)),
            "raw_files_present": raw_checks,
            "reproducibility_items": repro_checks,
            "git_commit": git_commit,
        },
        "note": "质量分只反映实验记录质量，不代表被测机器性能高低；权重为本项目初始设定，尚未经敏感性分析标定。",
        "performance_score": PERFORMANCE_SCORE,
    }
