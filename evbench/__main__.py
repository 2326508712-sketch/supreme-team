"""EVBench 命令行入口：python3 -m evbench <probe|dataset|run>."""
from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__, env_probe, runner, workload


def _cmd_probe(args: argparse.Namespace) -> int:
    env = env_probe.probe()
    text = json.dumps(env, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print("环境快照已写入 {}".format(out))
    else:
        print(text)
    return 0


def _cmd_dataset(args: argparse.Namespace) -> int:
    manifest = workload.generate_dataset(
        Path(args.dir), count=args.count, width=args.width, height=args.height, seed=args.seed, overwrite=args.overwrite
    )
    print("数据集: {} 张, {}x{}, 总字节 {}, manifest_sha256={}".format(
        manifest["image_count"], manifest["params"]["width"], manifest["params"]["height"],
        manifest["total_bytes"], manifest["manifest_sha256"],
    ))
    return 0


def _cmd_run(args: argparse.Namespace, raw_argv: List[str]) -> int:
    try:
        workers = runner.parse_workers(args.workers)
        command = "python3 -m evbench " + " ".join(shlex.quote(a) for a in raw_argv)
        outcome = runner.run_experiment(
            out_dir=Path(args.out), dataset_dir=Path(args.dataset), workers=workers,
            repeats=args.repeats, warmup=args.warmup, sample_interval=args.sample_interval,
            dataset_count=args.count, dataset_width=args.width, dataset_height=args.height,
            dataset_seed=args.seed, force=args.force, command=command,
        )
    except (ValueError, FileExistsError) as exc:
        print("错误：{}".format(exc), file=sys.stderr)
        return 2

    print("实验目录：{}".format(outcome["out_dir"]))
    for w in sorted(outcome["aggregates"], key=lambda x: int(x)):
        a = outcome["aggregates"][w]
        print("  workers={} 吞吐中位数={:.2f} 张/s 墙钟中位数={:.3f}s 进程CPU利用率={:.1f}% 扩展效率={}".format(
            w, a["throughput_median"], a["wall_s_median"], (a.get("cpu_util_median") or 0) * 100,
            "N/A" if a.get("scaling_efficiency") is None else "{:.1f}%".format(a["scaling_efficiency"] * 100),
        ))
    d = outcome["diagnosis"]
    print("诊断：{}".format(d["summary"]))
    s = outcome["scores"]
    print("实验质量评分：{} 分（等级 {}）；性能总分 EVPS：{}".format(s["total"], s["grade"], s["performance_score"]["status"]))
    print("报告：{}".format(Path(outcome["out_dir"]) / "report.html"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="evbench", description="EulerVisionBench - 面向 openEuler 的视觉计算负载性能评估与诊断工具（MVP v{}）".format(__version__))
    parser.add_argument("--version", action="version", version="evbench {}".format(__version__))
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="只读采集系统环境指纹并输出 JSON")
    p_probe.add_argument("--out", help="输出 JSON 路径；不指定则打印到标准输出")
    p_probe.set_defaults(func=_cmd_probe)

    p_ds = sub.add_parser("dataset", help="生成可复现的合成图像数据集（PPM）")
    p_ds.add_argument("--dir", default="datasets/synth_v1")
    p_ds.add_argument("--count", type=int, default=24)
    p_ds.add_argument("--width", type=int, default=480)
    p_ds.add_argument("--height", type=int, default=360)
    p_ds.add_argument("--seed", type=int, default=20261215)
    p_ds.add_argument("--overwrite", action="store_true")
    p_ds.set_defaults(func=_cmd_dataset)

    p_run = sub.add_parser("run", help="执行一次完整实验：探测→负载→采集→诊断→评分→报告")
    p_run.add_argument("--dataset", default="datasets/synth_v1", help="数据集目录（不存在时按参数自动生成）")
    p_run.add_argument("--workers", default="1,2,4", help="worker 数列表，例如 1,2,4")
    p_run.add_argument("--repeats", type=int, default=3, help="每个 worker 配置重复次数")
    p_run.add_argument("--warmup", type=int, default=1, help="正式测试前预热次数")
    p_run.add_argument("--sample-interval", type=float, default=0.05, help="/proc/stat 采样间隔（秒）")
    p_run.add_argument("--out", default="experiments/EXP-000001", help="实验输出目录")
    p_run.add_argument("--count", type=int, default=24)
    p_run.add_argument("--width", type=int, default=480)
    p_run.add_argument("--height", type=int, default=360)
    p_run.add_argument("--seed", type=int, default=20261215)
    p_run.add_argument("--force", action="store_true", help="覆盖已存在的非空输出目录")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if args.command == "run":
        return _cmd_run(args, raw_argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
