"""实验编排：环境探测 → 负载执行 → 数据采集 → 聚合 → 诊断 → 评分 → 报告。"""
from __future__ import annotations

import csv
import hashlib
import json
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__
from . import collector, diagnose, env_probe, report, score, workload

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_info() -> Dict[str, Any]:
    info = {"commit": "unknown", "dirty": None}
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10
        )
        if out.returncode == 0:
            info["commit"] = out.stdout.strip()
        st = subprocess.run(
            ["git", "status", "--porcelain"], cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10
        )
        if st.returncode == 0:
            info["dirty"] = bool(st.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return info


def _median(values: List[Optional[float]]) -> Optional[float]:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return float(statistics.median(vals))


def _cv(values: List[float]) -> Optional[float]:
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return None
    mean = statistics.fmean(vals)
    if mean == 0:
        return None
    return statistics.stdev(vals) / mean


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_workers(text: str) -> List[int]:
    workers = sorted({int(x) for x in text.replace(" ", "").split(",") if x != ""})
    if not workers or any(w < 1 for w in workers):
        raise ValueError("workers 必须是正整数列表，例如 1,2,4")
    return workers


def run_experiment(
    out_dir: Path,
    dataset_dir: Path,
    workers: List[int],
    repeats: int,
    warmup: int,
    sample_interval: float = 0.05,
    dataset_count: int = 24,
    dataset_width: int = 480,
    dataset_height: int = 360,
    dataset_seed: int = 20261215,
    force: bool = False,
    command: str = "",
) -> Dict[str, Any]:
    if repeats < 1:
        raise ValueError("repeats 必须 >= 1")
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()) and not force:
        raise FileExistsError("输出目录非空：{}（使用 --force 覆盖）".format(out))
    if out.exists() and force:
        shutil.rmtree(out)
    for sub in ("raw", "processed", "figures"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # 1) 数据集与环境
    manifest = workload.generate_dataset(
        Path(dataset_dir), count=dataset_count, width=dataset_width, height=dataset_height, seed=dataset_seed
    )
    env = env_probe.probe()
    _write_json(out / "environment.json", env)
    _write_json(out / "dataset_manifest.json", manifest)

    dataset_manifest_sha = manifest["manifest_sha256"]
    config: Dict[str, Any] = {
        "experiment_id": out.name,
        "tool_version": __version__,
        "workload_id": workload.WORKLOAD_ID,
        "workload_name": workload.WORKLOAD_NAME,
        "dataset_id": manifest.get("dataset_id"),
        "dataset_images": manifest.get("image_count"),
        "dataset_manifest_sha256": dataset_manifest_sha,
        "params": {
            "workers": workers,
            "repeats": repeats,
            "warmup": warmup,
            "sample_interval_s": sample_interval,
            "dataset_count": dataset_count,
            "dataset_width": dataset_width,
            "dataset_height": dataset_height,
            "dataset_seed": dataset_seed,
        },
        "command": command,
        "started_at": started_at,
        "git": _git_info(),
    }
    config["git_commit"] = config["git"]["commit"]
    config["dirty_worktree"] = bool(config["git"].get("dirty"))

    # 2) 预热
    for w in workers:
        for _ in range(max(0, warmup)):
            workload.run_gray(Path(dataset_dir), w)

    rusage_supported = collector.rusage_supported()
    runs: List[Dict[str, Any]] = []
    samples_all: List[Dict[str, Any]] = []
    for w in workers:
        for rep in range(1, repeats + 1):
            sampler = collector.ProcStatSampler(interval=sample_interval).start()
            before = collector.read_children_rusage()
            t0 = time.perf_counter()
            result = workload.run_gray(Path(dataset_dir), w)
            wall = time.perf_counter() - t0
            samples = sampler.stop()
            after = collector.read_children_rusage()
            delta = collector.diff_rusage(before, after)

            sys_vals = [s["system_cpu_util"] for s in samples if s.get("system_cpu_util") is not None]
            iowait_vals = [s["iowait_ratio"] for s in samples if s.get("iowait_ratio") is not None]
            for s in samples:
                samples_all.append({"workers": w, "repeat": rep, **s})

            images = result["images"]
            cpu_s = delta["user_s"] + delta["sys_s"]
            record = {
                "workers": w,
                "repeat": rep,
                "wall_s": round(wall, 6),
                "images": images,
                "pixels": result["pixels"],
                "throughput_img_s": round(images / wall, 3) if wall > 0 else 0.0,
                "user_s": round(delta["user_s"], 4),
                "sys_s": round(delta["sys_s"], 4),
                "cpu_s": round(cpu_s, 4),
                "cpu_util": round(cpu_s / wall, 4) if wall > 0 else 0.0,
                "system_cpu_util": round(statistics.fmean(sys_vals), 4) if sys_vals else None,
                "iowait_ratio": round(statistics.fmean(iowait_vals), 4) if iowait_vals else None,
                "maxrss_kb": delta.get("maxrss_kb", 0),
                "voluntary_ctx": delta["voluntary_ctx"],
                "involuntary_ctx": delta["involuntary_ctx"],
                "ctx_per_image": round((delta["voluntary_ctx"] + delta["involuntary_ctx"]) / images, 2) if images else 0.0,
                "minflt": delta["minflt"],
                "majflt": delta["majflt"],
                "minflt_per_image": round(delta["minflt"] / images, 2) if images else 0.0,
                "checksum": result["checksum"],
                "rusage_supported": rusage_supported,
            }
            runs.append(record)

    # 3) 校验：同一配置多次运行灰度结果必须一致
    for w in workers:
        sums = {r["checksum"] for r in runs if r["workers"] == w}
        if len(sums) != 1:
            raise RuntimeError("worker={} 多次运行灰度校验和不一致，实验结果不可信".format(w))

    # 4) 写出原始数据
    runs_csv = out / "raw" / "runs.csv"
    run_fields = [
        "workers", "repeat", "wall_s", "images", "pixels", "throughput_img_s", "user_s", "sys_s", "cpu_s",
        "cpu_util", "system_cpu_util", "iowait_ratio", "maxrss_kb", "voluntary_ctx", "involuntary_ctx",
        "ctx_per_image", "minflt", "majflt", "minflt_per_image", "checksum", "rusage_supported",
    ]
    with open(runs_csv, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=run_fields)
        writer.writeheader()
        for r in runs:
            writer.writerow({k: r.get(k) for k in run_fields})

    samples_csv = out / "raw" / "system_samples.csv"
    with open(samples_csv, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["workers", "repeat", "t_s", "system_cpu_util", "iowait_ratio", "loadavg_1m"])
        writer.writeheader()
        for s in samples_all:
            writer.writerow(s)

    # 5) 聚合
    aggregates: Dict[int, Dict[str, Any]] = {}
    for w in workers:
        group = [r for r in runs if r["workers"] == w]
        aggs: Dict[str, Any] = {
            "workers": w,
            "repeats": len(group),
            "wall_s_median": round(_median([r["wall_s"] for r in group]) or 0.0, 4),
            "throughput_median": round(_median([r["throughput_img_s"] for r in group]) or 0.0, 3),
            "throughput_cv": (round(_cv([r["throughput_img_s"] for r in group]), 5) if _cv([r["throughput_img_s"] for r in group]) is not None else None),
            "cpu_util_median": round(_median([r["cpu_util"] for r in group]) or 0.0, 4),
            "sys_cpu_util_median": (round(_median([r["system_cpu_util"] for r in group]), 4) if _median([r["system_cpu_util"] for r in group]) is not None else None),
            "ctx_per_image_median": round(_median([r["ctx_per_image"] for r in group]) or 0.0, 2),
            "minflt_per_image_median": round(_median([r["minflt_per_image"] for r in group]) or 0.0, 2),
            "rusage_supported": rusage_supported,
        }
        aggregates[w] = aggs

    base_tput = aggregates.get(1, {}).get("throughput_median")
    for w, agg in aggregates.items():
        if w > 1 and base_tput:
            agg["scaling_efficiency"] = round(agg["throughput_median"] / (base_tput * w), 4)
        else:
            agg["scaling_efficiency"] = None

    metrics = {
        "schema_version": "evbench-metrics-0.1",
        "aggregates": {str(w): a for w, a in aggregates.items()},
        "rusage_supported": rusage_supported,
        "platform": sys.platform,
        "python": platform.python_version(),
        "notes": "所有指标均为原始采样计算值，未做平滑；缺失来源显示 null 并由诊断标记 insufficient_data",
    }
    _write_json(out / "processed" / "metrics.json", metrics)

    # 6) 诊断
    diagnosis = diagnose.diagnose(
        aggregates, rusage_supported=rusage_supported,
        context={"workload": workload.WORKLOAD_ID, "experiment_id": out.name},
    )
    _write_json(out / "processed" / "diagnosis.json", diagnosis)

    # 7) 复现脚本
    dataset_arg = str(dataset_dir).replace("\\", "/")
    repro_out = "experiments/REPRO-{}".format(out.name)
    reproduce_command = "python3 -m evbench run --dataset {} --workers {} --repeats {} --warmup {} --out {}".format(
        dataset_arg, ",".join(str(w) for w in workers), repeats, warmup, repro_out
    )
    repro_script = out / "reproduce.sh"
    repro_script.write_bytes((
        "#!/usr/bin/env bash\n"
        "# 由 EVBench {} 自动生成：在相同 Git 提交与相同环境下重跑本实验\n"
        "set -euo pipefail\n"
        'ROOT="$(cd "$(dirname "$0")/../.." && pwd)"\n'
        'cd "$ROOT"\n'
        'OUT="${{1:-experiments/REPRO-$(basename "$(dirname "$0")")}}"\n'
        "python3 -m evbench run --dataset {} --workers {} --repeats {} --warmup {} --out \"$OUT\" --force\n".format(
            __version__, dataset_arg, ",".join(str(w) for w in workers), repeats, warmup
        ) + "\n").encode("utf-8")
    )
    try:
        repro_script.chmod(0o755)
    except OSError:
        pass

    config["reproduce_command"] = reproduce_command + "   # 或直接 bash reproduce.sh"
    _write_json(out / "workload_config.json", config)

    # 8) 质量评分
    raw_checks = {
        "raw/runs.csv": runs_csv.is_file() and runs_csv.stat().st_size > 0,
        "raw/system_samples.csv": samples_csv.is_file(),
        "processed/metrics.json": (out / "processed" / "metrics.json").is_file(),
        "processed/diagnosis.json": (out / "processed" / "diagnosis.json").is_file(),
    }
    repro_checks = {
        "reproduce.sh": repro_script.is_file() and repro_script.stat().st_size > 0,
        "dataset_manifest_sha256": bool(dataset_manifest_sha),
        "git_commit_known": config["git_commit"] not in ("unknown", ""),
        "raw_files_present": all(raw_checks.values()),
    }
    scores = score.quality_score(env, config, aggregates, raw_checks, repro_checks, git_commit=config["git_commit"])
    _write_json(out / "processed" / "scores.json", scores)

    # 9) 报告
    report_data = {
        "environment": env,
        "config": config,
        "runs": runs,
        "aggregates": aggregates,
        "diagnosis": diagnosis,
        "scores": scores,
    }
    html_path = out / "report.html"
    html_path.write_text(report.render_report(report_data), encoding="utf-8")

    # 10) 校验和（不包含 checksums.sha256 自身）
    checksum_lines = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name != "checksums.sha256":
            checksum_lines.append("{}  {}".format(_sha256_file(p), p.relative_to(out).as_posix()))
    # 强制 LF 换行，保证 sha256sum -c 在 Linux 与 Git Bash 下都能直接校验
    (out / "checksums.sha256").write_bytes(("\n".join(checksum_lines) + "\n").encode("utf-8"))

    return {"out_dir": str(out), "diagnosis": diagnosis, "scores": scores, "aggregates": aggregates}


def main(argv: Optional[List[str]] = None) -> int:
    from .__main__ import main as cli_main

    return cli_main(argv)
