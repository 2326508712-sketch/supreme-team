"""规则版诊断原型（V-RBD 的 v0.1 最小实现）。

说明：这不是论文式六维加权算法，而是只使用“可被当前实验直接观测到”的指标
做出保守判断，并明确标注未采集维度。这样报告里每一条结论都有证据可查。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

ALGORITHM = "evbench-rule-diagnosis-v0.1"


def _finding(
    fid: str,
    dimension: str,
    title: str,
    status: str,
    confidence: str,
    evidence: List[str],
    suggestion: List[str],
) -> Dict[str, Any]:
    return {
        "id": fid,
        "dimension": dimension,
        "title": title,
        "status": status,
        "confidence": confidence,
        "evidence": evidence,
        "suggestion": suggestion,
    }


def _pct(value: Optional[float], digits: int = 1) -> str:
    if value is None:
        return "N/A"
    return ("{:." + str(digits) + "f}%").format(value * 100.0)


def diagnose(
    aggregates: Dict[int, Dict[str, Any]],
    rusage_supported: bool = True,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """aggregates: {workers: 聚合指标字典}。返回诊断结果字典。"""
    context = context or {}
    findings: List[Dict[str, Any]] = []
    base = aggregates.get(1)

    # ---------------- D1 CPU 计算瓶颈 ----------------
    if base is None or not rusage_supported:
        findings.append(
            _finding(
                "D1", "cpu_compute", "CPU 计算饱和", "insufficient_data", "low",
                ["缺少单 worker 基线或当前平台未提供子进程 CPU 记账"],
                ["请在 openEuler 实机上运行并确保可读取 RUSAGE_CHILDREN"],
            )
        )
        cpu_detected = False
    else:
        util = base.get("cpu_util_median")
        sys_util = base.get("sys_cpu_util_median")
        if util is not None and util >= 0.85:
            confidence = "medium" if (sys_util is not None and sys_util >= 0.5) else "low"
            evidence = ["单 worker 进程 CPU 时间/墙钟 = {}".format(_pct(util))]
            if sys_util is not None:
                evidence.append("采样期间整机 CPU 利用率均值 = {}".format(_pct(sys_util)))
            else:
                evidence.append("当前平台未采集到 /proc/stat，无法交叉验证整机利用率")
            findings.append(
                _finding(
                    "D1", "cpu_compute", "CPU 计算饱和", "detected", confidence, evidence,
                    ["计算密集特征明显：优先检查算法复杂度、编译优化选项（如 -O3）与热点函数",
                     "可用 perf 或 PMU 进一步定位热点函数后，再决定是否引入缓存/向量化优化"],
                )
            )
            cpu_detected = True
        elif util is not None:
            findings.append(
                _finding(
                    "D1", "cpu_compute", "CPU 计算饱和", "not_detected", "low",
                    ["单 worker 进程 CPU 时间/墙钟 = {}，未达到 85% 阈值".format(_pct(util)),
                     "未饱和可能来自任务启动/回收开销、I/O 等待或环境干扰，首版暂不进一步归因"],
                    ["可增大图片数量或单图尺寸后复测，降低固定开销占比"],
                )
            )
            cpu_detected = False
        else:
            findings.append(
                _finding(
                    "D1", "cpu_compute", "CPU 计算饱和", "insufficient_data", "low",
                    ["子进程 CPU 时间缺失"], ["请在 openEuler 实机上复测"],
                )
            )
            cpu_detected = False

    # ---------------- D4 线程调度瓶颈 ----------------
    multi = {w: a for w, a in aggregates.items() if w > 1}
    if base is None or not multi:
        findings.append(
            _finding(
                "D4", "scheduling", "并行扩展与调度开销", "insufficient_data", "low",
                ["缺少 multi-worker 对照或单 worker 基线，无法计算并行扩展效率"],
                ["请至少以 --workers 1,2,4 运行对照实验"],
            )
        )
        sched_detected = False
    else:
        tput_1 = base.get("throughput_median")
        ranked = []
        for w, agg in sorted(multi.items()):
            tput_w = agg.get("throughput_median")
            if tput_1 and tput_w is not None:
                ranked.append((tput_w / (tput_1 * w), w, agg))
        if not ranked:
            findings.append(
                _finding(
                    "D4", "scheduling", "并行扩展与调度开销", "insufficient_data", "low",
                    ["缺少吞吐量数据"], ["请检查运行日志"],
                )
            )
            sched_detected = False
            worst_w, worst, eff = None, {}, None
        else:
            eff, worst_w, worst = min(ranked, key=lambda item: item[0])
            ctx1 = base.get("ctx_per_image_median")
            ctxw = worst.get("ctx_per_image_median")
            ctx_ratio = None
            if ctx1 and ctxw is not None and ctx1 > 0:
                ctx_ratio = ctxw / ctx1
            evidence = [
                "{} worker 吞吐量 = {:.2f} 张/s，单 worker 吞吐量 = {:.2f} 张/s，并行扩展效率 = {}".format(
                    worst_w, worst.get("throughput_median", 0.0), tput_1, _pct(eff)
                ),
                "判定阈值：扩展效率 < 65% 视为受限",
            ]
            if ctx_ratio is not None:
                evidence.append(
                    "每张图上下文切换次数：单 worker {:.1f} 次 → {} worker {:.1f} 次（放大 {:.2f} 倍）".format(
                        ctx1, worst_w, ctxw, ctx_ratio
                    )
                )
            else:
                evidence.append("上下文切换数据缺失（非 Linux 平台或内核未记账），无法确认调度类证据")
            if eff < 0.65:
                if ctx_ratio is not None and ctx_ratio >= 1.3:
                    findings.append(
                        _finding(
                            "D4", "scheduling", "并行扩展与调度开销", "detected", "medium", evidence,
                            ["用 taskset 将 worker 绑定到物理核，或减少 worker 数（避免超订），重跑同一负载对比扩展效率",
                             "检查 CPU 亲和性、cgroup CPU 配额与后台服务占用，排除外部干扰后再归因调度"],
                        )
                    )
                    sched_detected = True
                else:
                    findings.append(
                        _finding(
                            "D4", "scheduling", "并行扩展与调度开销", "detected", "low", evidence,
                            ["扩展效率偏低，但缺少完整的调度类证据，不能直接归因为调度开销",
                             "建议在 openEuler 实机复测并检查线程数是否超过可用物理核数"],
                        )
                    )
                    sched_detected = True
            else:
                findings.append(
                    _finding(
                        "D4", "scheduling", "并行扩展与调度开销", "not_detected", "medium", evidence,
                        ["并行扩展效率达到阈值，未发现明显调度受限证据"],
                    )
                )
                sched_detected = False

    # ---------------- D2 内存访问 ----------------
    mem_evidence: List[str] = []
    if base is not None and base.get("minflt_per_image_median") is not None:
        mem_evidence.append("次要缺页/张（中位数）= {:.1f}".format(base["minflt_per_image_median"]))
        mem_evidence.append("首版未采集内存带宽与内存 PSI 的负载内变化，仅记录缺页计数，不设判定阈值")
    if not mem_evidence:
        mem_evidence.append("缺少内存相关指标")
    findings.append(
        _finding(
            "D2", "memory_access", "内存访问瓶颈", "insufficient_data", "low", mem_evidence,
            ["后续版本结合内存带宽、PSI memory 与缺页率联合判定"],
        )
    )

    # ---------------- D3 缓存效率 ----------------
    findings.append(
        _finding(
            "D3", "cache_efficiency", "缓存效率瓶颈", "insufficient_data", "low",
            ["首版未采集 PMU 缓存未命中事件（需要 perf_event_open 权限，留待下一阶段）"],
            ["在 openEuler 实机上确认 perf_event_paranoid 与 PMU 可用后，加入 cache-misses / cache-references"],
        )
    )

    # ---------------- D5 NUMA 局部性 ----------------
    findings.append(
        _finding(
            "D5", "numa_locality", "NUMA 局部性瓶颈", "insufficient_data", "low",
            ["首版未采集 NUMA 节点分布与本地/远程内存访问指标"],
            ["后续通过 /sys/devices/system/node 与 perf mem 类事件补充"],
        )
    )

    # ---------------- D6 系统资源竞争 ----------------
    sys_util = base.get("sys_cpu_util_median") if base else None
    sys_evidence: List[str] = []
    if sys_util is not None:
        sys_evidence.append("单 worker 运行期间整机 CPU 利用率均值 = {}".format(_pct(sys_util)))
        sys_evidence.append("首版只记录背景负载水平，不据此单独判定资源竞争")
    else:
        sys_evidence.append("未采集到 /proc/stat 或当前为单 worker 基线缺失")
    findings.append(
        _finding(
            "D6", "system_contention", "系统资源竞争", "insufficient_data", "low", sys_evidence,
            ["后续版本结合后台服务清单、/proc/loadavg、PSI 与重复实验波动联合判断"],
        )
    )

    detected = [f for f in findings if f["status"] == "detected"]
    primary = None
    secondary: List[str] = []
    if sched_detected:
        d4 = next(f for f in findings if f["id"] == "D4")
        primary = {"dimension": "scheduling", "title": d4["title"], "confidence": d4["confidence"]}
        if cpu_detected:
            secondary.append("cpu_compute")
    elif cpu_detected:
        primary = {"dimension": "cpu_compute", "title": "CPU 计算饱和", "confidence": "medium"}

    if primary is None:
        summary = "本次可测维度未触发瓶颈规则；缓存、内存带宽、NUMA 等维度未采集，结论不代表系统无瓶颈。"
    else:
        summary = "规则原型判定主要问题为【{}】（置信度 {}）；其余维度中 {} 个已检测到异常，{} 个维度因未采集而无法判断。".format(
            primary["title"], primary["confidence"], len(detected), sum(1 for f in findings if f["status"] == "insufficient_data")
        )

    measured = [f["dimension"] for f in findings if f["status"] != "insufficient_data"]
    unmeasured = [f["dimension"] for f in findings if f["status"] == "insufficient_data"]
    return {
        "algorithm": ALGORITHM,
        "evaluated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "note": "规则版原型，仅对已采集指标负责；未采集维度一律标记 insufficient_data，不参与结论",
        "coverage": {"measured": measured, "not_measured": unmeasured},
        "findings": findings,
        "primary_bottleneck": primary,
        "secondary_bottlenecks": secondary,
        "summary": summary,
        "context": context,
    }
