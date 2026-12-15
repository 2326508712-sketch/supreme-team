"""生成自包含 HTML 实验报告（不依赖外部 CDN 与前端框架）。"""
from __future__ import annotations

import html
import time
from typing import Any, Dict, List

CSS = """
:root { --bg:#f6f7f9; --card:#ffffff; --ink:#1c2430; --muted:#5d6878; --line:#dfe4ea; --accent:#1f6feb; --ok:#1a7f37; --warn:#b26a00; --bad:#b42318; }
* { box-sizing: border-box; }
body { margin:0; padding:28px 20px 48px; background:var(--bg); color:var(--ink); font-family:"Segoe UI","Microsoft YaHei","Noto Sans CJK SC",sans-serif; line-height:1.6; }
.wrap { max-width:1080px; margin:0 auto; }
h1 { font-size:26px; margin:0 0 6px; } h2 { font-size:19px; margin:28px 0 10px; padding-left:10px; border-left:4px solid var(--accent); }
.sub { color:var(--muted); margin:0 0 18px; font-size:14px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px 18px; margin:12px 0; }
.banner { border-left:4px solid var(--warn); background:#fff8e6; padding:12px 16px; border-radius:8px; margin:14px 0; font-size:14px; }
.banner.bad { border-color:var(--bad); background:#fff1f0; }
table { width:100%; border-collapse:collapse; font-size:13.5px; margin:8px 0 4px; background:var(--card); }
th,td { border:1px solid var(--line); padding:7px 10px; text-align:left; vertical-align:top; }
th { background:#f0f3f7; font-weight:600; }
.badge { display:inline-block; padding:1px 8px; border-radius:999px; font-size:12px; font-weight:600; white-space:nowrap; }
.b-ok { background:#e6f4ea; color:var(--ok); } .b-warn { background:#fff4d6; color:var(--warn); } .b-bad { background:#fde8e8; color:var(--bad); } .b-muted { background:#eceff3; color:var(--muted); }
.kpis { display:flex; gap:12px; flex-wrap:wrap; margin:12px 0; }
.kpi { flex:1 1 180px; background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 16px; }
.kpi .v { font-size:24px; font-weight:700; color:var(--accent); } .kpi .l { font-size:12.5px; color:var(--muted); }
pre { background:#f4f6f8; border:1px solid var(--line); border-radius:8px; padding:10px 12px; overflow:auto; font-size:12.5px; }
code { font-family:Consolas,"Courier New",monospace; }
.small { font-size:12.5px; color:var(--muted); }
ul { margin:4px 0 0 18px; padding:0; } li { margin:2px 0; }
"""

STATUS_MAP = {
    "detected": ("已检测到", "b-warn"),
    "not_detected": ("未触发", "b-ok"),
    "insufficient_data": ("数据不足未判定", "b-muted"),
}


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _table(headers: List[str], rows: List[List[str]]) -> str:
    out = ["<table><thead><tr>"] + ["<th>{}</th>".format(esc(h)) for h in headers] + ["</tr></thead><tbody>"]
    for row in rows:
        out.append("<tr>" + "".join("<td>{}</td>".format(cell) for cell in row) + "</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def render_report(data: Dict[str, Any]) -> str:
    env = data.get("environment", {})
    config = data.get("config", {})
    runs = data.get("runs", [])
    aggs = data.get("aggregates", {})
    diag = data.get("diagnosis", {})
    scores = data.get("scores", {})
    params = config.get("params", config)

    parts: List[str] = []
    parts.append("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">")
    parts.append("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">")
    parts.append("<title>EVBench 实验报告</title><style>{}</style></head><body><div class=\"wrap\">".format(CSS))
    parts.append("<h1>EulerVisionBench 实验报告</h1>")
    parts.append(
        "<p class=\"sub\">实验编号 {} ｜ 生成时间 {} ｜ 工具版本 {} ｜ 诊断算法 {}</p>".format(
            esc(config.get("experiment_id", "N/A")),
            esc(time.strftime("%Y-%m-%d %H:%M:%S")),
            esc(config.get("tool_version", "N/A")),
            esc(diag.get("algorithm", "N/A")),
        )
    )

    is_oe = bool(env.get("os", {}).get("is_openeuler"))
    if not is_oe:
        parts.append(
            "<div class=\"banner bad\"><b>重要提示：</b>本次运行环境未被识别为 openEuler（系统：{}，内核：{}）。"
            "该报告仅用于功能冒烟验证，<b>不得作为 openEuler 平台上的性能实验数据引用</b>。</div>".format(
                esc(env.get("os", {}).get("pretty_name", "unknown")), esc(env.get("kernel", {}).get("release", "unknown"))
            )
        )
    if config.get("dirty_worktree"):
        parts.append("<div class=\"banner\">提交时工作区存在未提交改动，复现时请以记录的文件校验和与 Git 提交为准。</div>")

    # 概览 KPI
    base = aggs.get("1") or (next(iter(aggs.values())) if aggs else {})
    kpis = [
        ("单 worker 吞吐（中位数）", "{:.2f} 张/s".format(base.get("throughput_median", 0.0))),
        ("单 worker 进程 CPU 利用率", "{:.1f}%".format((base.get("cpu_util_median") or 0.0) * 100)),
        ("诊断主要瓶颈", (diag.get("primary_bottleneck") or {}).get("title", "未触发")),
        ("实验质量评分", "{}（{} 分，等级 {}）".format(scores.get("version", ""), scores.get("total", "N/A"), scores.get("grade", "N/A"))),
        ("性能总分 EVPS", "未标定（{}）".format(scores.get("performance_score", {}).get("status", "n/a"))),
    ]
    parts.append("<div class=\"kpis\">" + "".join(
        "<div class=\"kpi\"><div class=\"v\">{}</div><div class=\"l\">{}</div></div>".format(esc(v), esc(k)) for k, v in kpis
    ) + "</div>")

    # 环境
    cpu = env.get("cpu", {})
    mem = env.get("memory", {})
    caps = env.get("capabilities", {})
    env_rows = [
        ["操作系统", "{}（ID={}，Version={}）".format(esc(env.get("os", {}).get("pretty_name")), esc(env.get("os", {}).get("id")), esc(env.get("os", {}).get("version_id"))),
         "openEuler 判定", "是" if is_oe else "否（仅依据 /etc/os-release）"],
        ["内核版本", esc(env.get("kernel", {}).get("release")), "内核启动参数", esc(env.get("kernel", {}).get("cmdline") or "未读取到")],
        ["CPU 型号", esc(cpu.get("model_name") or "未知"), "逻辑核数 / 物理核数", "{} / {}".format(esc(cpu.get("logical_count")), esc(cpu.get("physical_cores") if cpu.get("physical_cores") is not None else "未知"))],
        ["内存总量 / 可用", "{} / {} MiB".format(esc(mem.get("MemTotal", "未知")), esc(mem.get("MemAvailable", "未知"))), "缓存", esc(", ".join("{}={}".format(k, v) for k, v in (cpu.get("cache") or {}).items()) or "未读取到")],
        ["cgroup 版本", esc(caps.get("cgroup_version") or "未读取到"), "perf_event_paranoid", esc(caps.get("perf_event_paranoid") if caps.get("perf_event_paranoid") is not None else "未读取到")],
        ["tracefs", esc(caps.get("tracefs") or "未检测到"), "cpufreq governor", esc(caps.get("cpufreq_governor") or "未读取到")],
        ["PSI 支持", "cpu={} / memory={} / io={}".format(*["有" if isinstance((caps.get("psi") or {}).get(k), dict) else "无" for k in ("cpu", "memory", "io")]), "未读取到的数据源数", esc(len(env.get("missing_sources", [])))],
    ]
    parts.append("<h2>1. 环境指纹</h2>" + _table(["项目", "值", "项目", "值"], env_rows))
    if env.get("missing_sources"):
        parts.append("<p class=\"small\">未读取到的数据源：{}</p>".format(esc(", ".join(env["missing_sources"]))))

    # 实验配置
    parts.append("<h2>2. 测试配置</h2>")
    cfg_rows = [
        ["负载", "{} - {}（PPM 批量灰度转换）".format(esc(config.get("workload_id")), esc(config.get("workload_name")))],
        ["数据集", "{}，{} 张，manifest_sha256={}".format(esc(config.get("dataset_id")), esc(config.get("dataset_images")), esc(config.get("dataset_manifest_sha256")))],
        ["worker 配置", "{}".format(esc(", ".join(str(w) for w in params.get("workers", []))))],
        ["重复次数 / 预热次数", "{} / {}".format(esc(params.get("repeats")), esc(params.get("warmup")))],
        ["采样间隔", "{} s".format(esc(params.get("sample_interval_s")))],
        ["运行命令", "<code>{}</code>".format(esc(config.get("command")))],
        ["Git commit", "<code>{}</code>{}".format(esc(config.get("git_commit", "unknown")), "（工作区有未提交改动）" if config.get("dirty_worktree") else "")],
    ]
    parts.append(_table(["项目", "内容"], cfg_rows))

    # 指标
    parts.append("<h2>3. 性能指标（多次运行中位数）</h2>")
    metric_rows = []
    for w in sorted(aggs, key=lambda x: int(x)):
        a = aggs[w]
        metric_rows.append([
            "{}".format(esc(w)), "{}".format(esc(a.get("repeats", ""))),
            "{:.3f}".format(a.get("wall_s_median", 0.0)),
            "{:.2f}".format(a.get("throughput_median", 0.0)),
            "{:.1f}%".format((a.get("throughput_cv") or 0.0) * 100),
            "{:.1f}%".format((a.get("cpu_util_median") or 0.0) * 100),
            "{:.1f}%".format((a.get("sys_cpu_util_median") or 0.0) * 100) if a.get("sys_cpu_util_median") is not None else "N/A",
            "{:.1f}".format(a.get("ctx_per_image_median", 0.0)),
            "{:.1f}".format(a.get("minflt_per_image_median", 0.0)),
            "{:.1f}%".format((a.get("scaling_efficiency") or 0.0) * 100) if a.get("scaling_efficiency") is not None else "基线",
        ])
    parts.append(_table(["workers", "有效次数", "墙钟中位数(s)", "吞吐中位数(张/s)", "吞吐 CV", "进程 CPU 利用率", "整机 CPU 利用率", "上下文切换/张", "次要缺页/张", "并行扩展效率"], metric_rows))
    parts.append("<p class=\"small\">吞吐 CV = 吞吐量标准差/均值；进程 CPU 利用率 = 子进程 CPU 时间 ÷ 墙钟，多 worker 时可超过 100%；上下文切换来自 RUSAGE_CHILDREN（仅 Linux 有效）；整机 CPU 利用率来自 /proc/stat 采样；次要缺页为累计值。数据不足项显示 0 不代表真实为零，请结合“采集说明”查看。</p>")

    # 逐次运行
    parts.append("<h2>4. 逐次运行明细</h2>")
    run_rows = []
    for r in runs:
        run_rows.append([
            esc(r.get("workers")), esc(r.get("repeat")), "{:.3f}".format(r.get("wall_s", 0.0)),
            "{:.2f}".format(r.get("throughput_img_s", 0.0)), "{:.1f}%".format(r.get("cpu_util", 0.0) * 100),
            esc(r.get("voluntary_ctx")), esc(r.get("involuntary_ctx")), esc(r.get("minflt")), esc(r.get("checksum")),
        ])
    parts.append(_table(["workers", "第几次", "墙钟(s)", "吞吐(张/s)", "CPU 利用率", "自愿切换", "非自愿切换", "次要缺页", "灰度校验和"], run_rows))
    parts.append("<p class=\"small\">同一配置多次运行的灰度校验和必须一致，用于保证负载结果正确、未被并发错误污染。</p>")

    # 诊断
    parts.append("<h2>5. 瓶颈诊断（{}）</h2>".format(esc(diag.get("algorithm"))))
    parts.append("<p>{}</p>".format(esc(diag.get("summary", ""))))
    if diag.get("primary_bottleneck"):
        pb = diag["primary_bottleneck"]
        parts.append("<div class=\"banner\"><b>主要瓶颈：</b>{}（置信度：{}）</div>".format(esc(pb.get("title")), esc(pb.get("confidence"))))
    parts.append("<div class=\"small\">已覆盖维度：{}；未采集维度：{}。规则阈值（单 worker CPU 利用率 ≥85%、并行扩展效率 <65%、上下文切换放大 ≥1.3 倍）为工程经验初值，尚未经基准实验标定，置信度最高只到 medium。</div>".format(
        esc(", ".join(diag.get("coverage", {}).get("measured", [])) or "无"),
        esc(", ".join(diag.get("coverage", {}).get("not_measured", [])) or "无"),
    ))
    diag_rows = []
    for f in diag.get("findings", []):
        label, cls = STATUS_MAP.get(f.get("status"), (f.get("status"), "b-muted"))
        ev = "<ul>" + "".join("<li>{}</li>".format(esc(x)) for x in f.get("evidence", [])) + "</ul>"
        sug = "<ul>" + "".join("<li>{}</li>".format(esc(x)) for x in f.get("suggestion", [])) + "</ul>"
        diag_rows.append([esc(f.get("id")), esc(f.get("title")), "<span class=\"badge {}\">{}</span>".format(cls, esc(label)), esc(f.get("confidence")), ev, sug])
    parts.append(_table(["编号", "诊断维度", "状态", "置信度", "证据", "建议"], diag_rows))

    # 评分
    parts.append("<h2>6. 评分</h2>")
    dim_rows = [[esc(k), "{}%".format(scores.get("weights", {}).get(k, "")), "{:.1f}".format(v)] for k, v in scores.get("dimensions", {}).items()]
    parts.append("<p><b>实验质量评分 {}：{:.1f} 分，等级 {}</b></p>".format(esc(scores.get("version")), scores.get("total", 0.0), esc(scores.get("grade"))))
    parts.append(_table(["质量维度", "权重", "得分（0-100）"], dim_rows))
    parts.append("<p class=\"small\">{}</p>".format(esc(scores.get("note", ""))))
    perf = scores.get("performance_score", {})
    parts.append("<div class=\"banner\"><b>性能总分 {}（{}）：</b>{}（状态：{}）。</div>".format(
        esc(perf.get("name")), esc(perf.get("version")), esc(perf.get("reason")), esc(perf.get("status"))
    ))
    checks = scores.get("checks", {})
    parts.append("<p class=\"small\">环境项 {}，参数项 {}；原始文件：{}；复现项：{}。</p>".format(
        esc(checks.get("environment_items_passed")), esc(checks.get("parameter_items_passed")),
        esc(checks.get("raw_files_present")), esc(checks.get("reproducibility_items"))
    ))

    # 复现
    parts.append("<h2>7. 复现方式</h2>")
    parts.append("<p>在相同环境与 Git 提交下，于仓库根目录执行：</p><pre><code>{}</code></pre>".format(esc(config.get("reproduce_command", "bash reproduce.sh"))))
    parts.append("<p class=\"small\">复现前可先用 <code>sha256sum -c checksums.sha256</code> 校验实验文件完整性。本报告由 EVBench {} 自动生成。</p>".format(esc(config.get("tool_version"))))
    parts.append("</div></body></html>")
    return "".join(parts)
