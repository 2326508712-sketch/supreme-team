"""视觉计算负载 W02：批量图像灰度转换（PPM -> 灰度）。

首版只依赖 Python 标准库，便于在 openEuler 最小环境中直接运行。
合成数据集由固定种子生成，保证跨实验可复现；后续版本可替换为真实图像集。
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WORKLOAD_ID = "W02"
WORKLOAD_NAME = "batch_grayscale"


def _build_pixels(width: int, height: int, seed: int) -> bytes:
    """生成确定性的类图像 RGB 数据：渐变 + 少量通道噪声。"""
    rnd = random.Random(seed)
    buf = bytearray(width * height * 3)
    i = 0
    denom_x = max(width - 1, 1)
    denom_y = max(height - 1, 1)
    for y in range(height):
        gy = (y * 255) // denom_y
        for x in range(width):
            gx = (x * 255) // denom_x
            buf[i] = (gx + rnd.randrange(0, 16)) & 0xFF
            buf[i + 1] = (gy + rnd.randrange(0, 16)) & 0xFF
            buf[i + 2] = ((gx + gy) // 2 + rnd.randrange(0, 16)) & 0xFF
            i += 3
    return bytes(buf)


def write_ppm(path: Path, width: int, height: int, seed: int) -> None:
    header = "P6\n{} {}\n255\n".format(width, height).encode("ascii")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + _build_pixels(width, height, seed))


def parse_ppm(data: bytes) -> Tuple[int, int, bytes]:
    """解析二进制 P6 PPM（支持 # 注释）。"""
    fields: List[bytes] = []
    idx = 0
    n = len(data)
    while len(fields) < 4:
        while idx < n and data[idx : idx + 1].isspace():
            idx += 1
        if idx < n and data[idx : idx + 1] == b"#":
            while idx < n and data[idx : idx + 1] != b"\n":
                idx += 1
            continue
        start = idx
        while idx < n and not data[idx : idx + 1].isspace():
            idx += 1
        if start == idx:
            raise ValueError("invalid PPM header")
        fields.append(data[start:idx])
    if fields[0] != b"P6":
        raise ValueError("only binary P6 PPM is supported, got {!r}".format(fields[0]))
    width, height, maxval = int(fields[1]), int(fields[2]), int(fields[3])
    if width <= 0 or height <= 0 or not (0 < maxval < 256):
        raise ValueError("invalid PPM dimensions/maxval")
    idx += 1  # 头部与像素数据之间的单个空白字符
    pixels = data[idx : idx + width * height * 3]
    if len(pixels) != width * height * 3:
        raise ValueError("truncated PPM pixel data")
    return width, height, pixels


def grayscale_rgb(pixels: bytes, maxval: int = 255) -> bytes:
    """BT.601 加权灰度：Y = 0.299R + 0.587G + 0.114B（整数四舍五入）。"""
    out = bytearray(len(pixels) // 3)
    o = 0
    scale = maxval != 255
    for i in range(0, len(pixels), 3):
        r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
        if scale:
            r = r * 255 // maxval
            g = g * 255 // maxval
            b = b * 255 // maxval
        out[o] = (299 * r + 587 * g + 114 * b + 500) // 1000
        o += 1
    return bytes(out)


def process_ppm_gray(path: str) -> Tuple[int, int, int]:
    """处理单张图片，返回 (宽, 高, 灰度结果校验和)。"""
    width, height, pixels = parse_ppm(Path(path).read_bytes())
    gray = grayscale_rgb(pixels)
    return width, height, sum(gray) & 0xFFFFFFFFFFFF


def list_images(dataset_dir: Path) -> List[str]:
    files = sorted(str(p) for p in Path(dataset_dir).glob("*.ppm"))
    if not files:
        raise FileNotFoundError("no .ppm images found in {}".format(dataset_dir))
    return files


def generate_dataset(
    dataset_dir: Path,
    count: int = 24,
    width: int = 480,
    height: int = 360,
    seed: int = 20261215,
    overwrite: bool = False,
) -> Dict[str, Any]:
    """生成合成图像集与 manifest；已存在且参数一致时直接复用。"""
    dataset_dir = Path(dataset_dir)
    manifest_path = dataset_dir / "manifest.json"
    params = {"count": count, "width": width, "height": height, "seed": seed}
    if manifest_path.is_file() and not overwrite:
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            if existing.get("params") == params and existing.get("files"):
                ok = all((dataset_dir / f["name"]).is_file() for f in existing["files"])
                if ok:
                    return existing
        except (ValueError, KeyError, OSError):
            pass

    dataset_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for idx in range(count):
        name = "img_{:04d}.ppm".format(idx)
        path = dataset_dir / name
        write_ppm(path, width, height, seed + idx)
        raw = path.read_bytes()
        files.append({"name": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})

    digest = hashlib.sha256()
    for item in files:
        digest.update("{}:{}\n".format(item["name"], item["sha256"]).encode("ascii"))
    manifest = {
        "dataset_id": "evbench-synth-v1",
        "generator": "evbench.workload.generate_dataset",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "params": params,
        "image_count": count,
        "total_bytes": sum(f["bytes"] for f in files),
        "manifest_sha256": digest.hexdigest(),
        "files": files,
        "note": "合成数据集，仅用于负载性能测试，不代表真实业务图像分布",
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def run_gray(dataset_dir: Path, workers: int = 1) -> Dict[str, Any]:
    """执行一次批量灰度负载，返回处理统计（不包含计时）。"""
    if workers < 1:
        raise ValueError("workers must be >= 1")
    files = list_images(dataset_dir)
    if workers == 1:
        results = [process_ppm_gray(f) for f in files]
    else:
        ctx = multiprocessing.get_context("spawn")
        with ctx.Pool(processes=workers) as pool:
            results = pool.map(process_ppm_gray, files, chunksize=1)
    pixels = sum(w * h for w, h, _ in results)
    checksum = sum(c for _, _, c in results) & 0xFFFFFFFFFFFF
    return {"images": len(results), "pixels": pixels, "checksum": checksum}
