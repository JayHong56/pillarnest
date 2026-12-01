#!/usr/bin/env python3
"""Compare reference and candidate CHW float32 NPY files; no NumPy required."""
from __future__ import annotations

import argparse
from array import array
import ast
import csv
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parent


def load_npy(path: Path) -> tuple[tuple[int, int, int], array]:
    """Read C-order float32 NPY v1/v2/v3, including either byte order."""
    with path.open("rb") as stream:
        if stream.read(6) != b"\x93NUMPY":
            raise ValueError(f"{path}: not an NPY file")
        version = stream.read(2)
        if version == b"\x01\x00":
            size_format = "<H"
        elif version in (b"\x02\x00", b"\x03\x00"):
            size_format = "<I"
        else:
            raise ValueError(f"{path}: unsupported NPY version {version!r}")
        length_bytes = stream.read(struct.calcsize(size_format))
        if len(length_bytes) != struct.calcsize(size_format):
            raise ValueError(f"{path}: truncated NPY header")
        length = struct.unpack(size_format, length_bytes)[0]
        if length > 65536:
            raise ValueError(f"{path}: oversized NPY header")
        try:
            header = ast.literal_eval(stream.read(length).decode("utf-8"))
        except (ValueError, SyntaxError, UnicodeError) as exc:
            raise ValueError(f"{path}: invalid NPY header") from exc
        if not isinstance(header, dict):
            raise ValueError(f"{path}: invalid NPY header")
        shape = header.get("shape")
        if (not isinstance(shape, tuple) or len(shape) != 3
                or any(type(n) is not int or n <= 0 for n in shape)):
            raise ValueError(f"{path}: expected positive (C,H,W) shape, got {shape}")
        dtype = header.get("descr")
        if dtype not in ("<f4", ">f4", "=f4") or header.get("fortran_order") is not False:
            raise ValueError(f"{path}: expected C-order float32, got {header}")
        count = math.prod(shape)
        if path.stat().st_size - stream.tell() != count * 4:
            raise ValueError(f"{path}: payload size does not match shape")
        values = array("f")
        if values.itemsize != 4:
            raise ValueError("This platform does not have 32-bit array('f')")
        values.fromfile(stream, count)
    endian = sys.byteorder if dtype[0] == "=" else ("little" if dtype[0] == "<" else "big")
    if endian != sys.byteorder:
        values.byteswap()
    return shape, values


@dataclass(slots=True)
class Stats:
    changed: int = 0
    increased: int = 0
    decreased: int = 0
    latest_nonzero: int = 0
    maximum_nonzero: int = 0
    abs_sum: float = 0.0
    square_sum: float = 0.0
    signed_sum: float = 0.0
    latest_square: float = 0.0
    maximum_square: float = 0.0
    dot: float = 0.0
    max_abs: float = 0.0
    max_index: int = -1

    def add(self, a: float, b: float, changed: bool, index: int) -> None:
        delta = b - a
        absolute = abs(delta)
        self.changed += changed
        self.increased += changed and delta > 0
        self.decreased += changed and delta < 0
        self.latest_nonzero += a != 0
        self.maximum_nonzero += b != 0
        self.abs_sum += absolute
        self.square_sum += delta * delta
        self.signed_sum += delta
        self.latest_square += a * a
        self.maximum_square += b * b
        self.dot += a * b
        if absolute > self.max_abs:
            self.max_abs, self.max_index = absolute, index

    def merge(self, other: Stats) -> None:
        for field in ("changed", "increased", "decreased", "latest_nonzero", "maximum_nonzero",
                      "abs_sum", "square_sum", "signed_sum", "latest_square", "maximum_square", "dot"):
            setattr(self, field, getattr(self, field) + getattr(other, field))
        if other.max_abs > self.max_abs:
            self.max_abs, self.max_index = other.max_abs, other.max_index

    def metrics(self, count: int) -> dict:
        cosine = None
        if self.latest_square > 0 and self.maximum_square > 0:
            cosine = max(-1.0, min(1.0, self.dot / math.sqrt(self.latest_square * self.maximum_square)))
        relative_l2 = (math.sqrt(self.square_sum / self.latest_square)
                       if self.latest_square else (0.0 if not self.square_sum else None))
        return {
            "elements": count, "changed_elements": self.changed,
            "changed_percent": 100 * self.changed / count if count else None,
            "increased_elements": self.increased, "decreased_elements": self.decreased,
            "reference_nonzero_elements": self.latest_nonzero,
            "candidate_nonzero_elements": self.maximum_nonzero,
            "mae": self.abs_sum / count if count else None,
            "mse": self.square_sum / count if count else None,
            "rmse": math.sqrt(self.square_sum / count) if count else None,
            "mean_delta": self.signed_sum / count if count else None,
            "max_abs_delta": self.max_abs if count else None,
            "l1_delta": self.abs_sum, "l2_delta": math.sqrt(self.square_sum),
            "relative_l2_to_reference": relative_l2, "cosine_similarity": cosine,
        }


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def capture_check(latest_path: Path, maximum_path: Path) -> dict:
    paths = [p.parent / "pfn_output_1024.csv" for p in (latest_path, maximum_path)]
    hashes = [file_hash(p) if p.is_file() else None for p in paths]
    return {"reference_sha256": hashes[0], "candidate_sha256": hashes[1],
            "identical": hashes[0] == hashes[1] if all(hashes) else None}


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def compare(latest_path: Path, maximum_path: Path, output_dir: Path,
            atol: float = 0.0, rtol: float = 0.0, top_k: int = 20,
            reference_label: str = "latest", candidate_label: str = "max") -> dict:
    if any(not math.isfinite(t) or t < 0 for t in (atol, rtol)) or top_k <= 0:
        raise ValueError("Tolerances must be finite and nonnegative; top-k must be positive")
    shape, latest = load_npy(latest_path)
    other_shape, maximum = load_npy(maximum_path)
    if shape != other_shape:
        raise ValueError(f"Shape mismatch: {shape} versus {other_shape}")
    channels, height, width = shape
    plane = height * width
    per_channel = [Stats() for _ in range(channels)]
    pixels: dict[int, Stats] = {}
    changed_values = Stats()
    histogram_limits = [1 / 256, 0.01, 0.1, 0.5, 1.0, 2.0, 5.0, 10.0]
    histogram_counts = [0] * (len(histogram_limits) + 1)
    output_dir.mkdir(parents=True, exist_ok=True)
    # Stream every changed element to disk; memory does not scale with the
    # number of changed elements. Only per-coordinate/channel totals are kept.
    pending_csv = output_dir / "changed_elements.csv.tmp"
    with pending_csv.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["channel", "voxel_x", "voxel_y", "reference", "candidate", "delta", "abs_delta"])
        for c in range(channels):
            channel_stats = per_channel[c]
            base = c * plane
            for pixel in range(plane):
                index = base + pixel
                a, b = latest[index], maximum[index]
                if a == 0 and b == 0:
                    continue
                if not math.isfinite(a) or not math.isfinite(b):
                    raise ValueError(f"NaN/Inf at channel={c}, x={pixel % width}, y={pixel // width}")
                absolute = abs(b - a)
                changed = absolute > atol + rtol * abs(a)
                channel_stats.add(a, b, changed, index)
                if pixel not in pixels:
                    pixels[pixel] = Stats()
                pixels[pixel].add(a, b, changed, index)
                if changed:
                    changed_values.add(a, b, True, index)
                    writer.writerow([c, pixel % width, pixel // width, a, b, b - a, absolute])
                    bucket = next((i for i, limit in enumerate(histogram_limits) if absolute <= limit),
                                  len(histogram_limits))
                    histogram_counts[bucket] += 1

    all_values, changed_pixels_stats = Stats(), Stats()
    for stats in per_channel:
        all_values.merge(stats)
    changed_pixel_count = latest_active = maximum_active = intersection = 0
    pixel_rows = []
    pixel_cosines = []
    for pixel, stats in pixels.items():
        latest_active += stats.latest_nonzero > 0
        maximum_active += stats.maximum_nonzero > 0
        intersection += stats.latest_nonzero > 0 and stats.maximum_nonzero > 0
        metrics = stats.metrics(channels)
        if metrics["cosine_similarity"] is not None:
            pixel_cosines.append(metrics["cosine_similarity"])
        if not stats.changed:
            continue
        changed_pixel_count += 1
        changed_pixels_stats.merge(stats)
        index = stats.max_index
        pixel_rows.append({"voxel_x": pixel % width, "voxel_y": pixel // width,
                           "changed_channels": stats.changed, "increased_channels": stats.increased,
                           "decreased_channels": stats.decreased, "mae": metrics["mae"],
                           "rmse": metrics["rmse"], "l2_delta": metrics["l2_delta"],
                           "max_abs_delta": stats.max_abs, "max_delta_channel": index // plane,
                           "reference_at_max_delta": latest[index], "candidate_at_max_delta": maximum[index],
                           "cosine_similarity": metrics["cosine_similarity"]})
    pixel_rows.sort(key=lambda row: (-row["l2_delta"], row["voxel_y"], row["voxel_x"]))
    channel_rows = [{"channel": c, **stats.metrics(plane),
                     "mae_active_coordinates": stats.abs_sum / len(pixels) if pixels else None,
                     "rmse_active_coordinates": math.sqrt(stats.square_sum / len(pixels)) if pixels else None}
                    for c, stats in enumerate(per_channel)]
    index = all_values.max_index
    worst = ({"channel": index // plane, "voxel_x": (index % plane) % width,
              "voxel_y": (index % plane) // width, "reference": latest[index], "candidate": maximum[index],
              "delta": maximum[index] - latest[index]} if index >= 0 else None)
    report = {
        "reference_file": str(latest_path.resolve()), "candidate_file": str(maximum_path.resolve()),
        "reference_label": reference_label, "candidate_label": candidate_label,
        "shape_chw": list(shape), "delta_definition": "candidate - reference",
        "changed_definition": "abs(delta) > atol + rtol * abs(reference)", "atol": atol, "rtol": rtol,
        "metrics_note": "MAE/MSE/RMSE include all values in the stated scope, even below tolerance. "
                        "Active coordinates have any exactly nonzero channel in either image. "
                        "Relative L2 uses the reference norm; null means undefined. This does not measure detection accuracy.",
        "raw_capture_check": capture_check(latest_path, maximum_path),
        "coordinates": {
            "total": plane, "reference_nonzero": latest_active, "candidate_nonzero": maximum_active,
            "nonzero_union": len(pixels), "nonzero_intersection": intersection,
            "nonzero_mask_iou": intersection / len(pixels) if pixels else 1.0,
            "changed": changed_pixel_count,
            "changed_percent_of_grid": 100 * changed_pixel_count / plane,
            "changed_percent_of_nonzero_union": 100 * changed_pixel_count / len(pixels) if pixels else 0.0,
            "mean_cosine_both_nonzero": math.fsum(pixel_cosines) / len(pixel_cosines) if pixel_cosines else None,
            "cosine_valid_coordinates": len(pixel_cosines),
        },
        "scopes": {"all_elements": all_values.metrics(channels * plane),
                   "nonzero_coordinates_all_channels": all_values.metrics(channels * len(pixels)),
                   "changed_coordinates_all_channels": changed_pixels_stats.metrics(channels * changed_pixel_count),
                   "changed_elements_only": changed_values.metrics(all_values.changed)},
        "candidate_ge_reference_within_tolerance": all_values.decreased == 0,
        "worst_element": worst,
        "changed_abs_delta_histogram": [
            {"lower_exclusive": histogram_limits[i - 1] if i else 0.0,
             "upper_inclusive": histogram_limits[i] if i < len(histogram_limits) else None,
             "count": count} for i, count in enumerate(histogram_counts)],
        "top_coordinates_by_l2": pixel_rows[:top_k],
        "top_channels_by_l2": sorted(channel_rows, key=lambda row: (-row["l2_delta"], row["channel"]))[:top_k],
    }
    (output_dir / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    write_csv(output_dir / "per_channel.csv", channel_rows, list(channel_rows[0]))
    pixel_fields = ["voxel_x", "voxel_y", "changed_channels", "increased_channels", "decreased_channels",
                    "mae", "rmse", "l2_delta", "max_abs_delta", "max_delta_channel",
                    "reference_at_max_delta", "candidate_at_max_delta", "cosine_similarity"]
    write_csv(output_dir / "changed_coordinates.csv", pixel_rows, pixel_fields)
    pending_csv.replace(output_dir / "changed_elements.csv")
    (output_dir / "report.md").write_text(render_report(report), encoding="utf-8")
    return report


def number(value) -> str:
    return "—" if value is None else f"{value:.9g}"


def render_report(report: dict) -> str:
    coords, scopes = report["coordinates"], report["scopes"]
    all_values = scopes["all_elements"]
    capture = report["raw_capture_check"]["identical"]
    reference, candidate = report["reference_label"], report["candidate_label"]
    lines = [f"# {reference} / {candidate} 伪图差异量化", "",
             f"参照 reference（{reference}）：`{report['reference_file']}`", "",
             f"比较 candidate（{candidate}）：`{report['candidate_file']}`", "",
             f"形状：`{tuple(report['shape_chw'])}`；差值 `{candidate} - {reference}`。",
             f"变化判定：`abs(delta) > {report['atol']} + {report['rtol']} * abs(reference)`。", "",
             f"原始 PFN 采集文件：{ {True: '逐字节一致', False: '不一致，差异可能还包含仿真输出变化', None: '未找到两份采集文件，未核验'}[capture] }。", "",
             f"变化坐标：**{coords['changed']} / {coords['nonzero_union']} 个非零坐标**"
             f"（{coords['changed_percent_of_nonzero_union']:.6f}%）；全图坐标数 {coords['total']}。",
             f"变化通道值：**{all_values['changed_elements']}**；增大 {all_values['increased_elements']}，"
             f"减小 {all_values['decreased_elements']}。非零掩码 IoU：{number(coords['nonzero_mask_iou'])}。", "",
             f"| 统计范围 | 通道值数量 | MAE | RMSE | 最大绝对差 | 相对 L2（以 {reference} 为分母） | 余弦相似度 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for key, title in (("all_elements", "全图"), ("nonzero_coordinates_all_channels", "非零坐标的全部通道"),
                       ("changed_coordinates_all_channels", "变化坐标的全部通道"),
                       ("changed_elements_only", "仅变化的通道值")):
        s = scopes[key]
        lines.append(f"| {title} | {s['elements']} | {number(s['mae'])} | {number(s['rmse'])} | "
                     f"{number(s['max_abs_delta'])} | {number(s['relative_l2_to_reference'])} | {number(s['cosine_similarity'])} |")
    if report["worst_element"]:
        w = report["worst_element"]
        lines += ["", f"最大差异位于 `(x={w['voxel_x']}, y={w['voxel_y']}, channel={w['channel']})`："
                  f"{reference}={number(w['reference'])}，{candidate}={number(w['candidate'])}，delta={number(w['delta'])}。"]
    lines += ["", "## 差异最大的坐标（按 64 通道差值的 L2 降序）", "",
              "| x | y | 变化通道数 | L2 | 最大绝对差 | 最大差通道 |",
              "|---:|---:|---:|---:|---:|---:|"]
    for row in report["top_coordinates_by_l2"]:
        lines.append(f"| {row['voxel_x']} | {row['voxel_y']} | {row['changed_channels']} | "
                     f"{number(row['l2_delta'])} | {number(row['max_abs_delta'])} | {row['max_delta_channel']} |")
    lines += ["", "非零坐标指任一结果中至少一个通道非零，不等同于从原始 PFN 记录统计的占用坐标。",
              "MAE/MSE/RMSE 使用对应范围内全部通道值，容差只影响变化判定。零范数下未定义的指标记为 — / JSON null。",
              f"相对误差以 {reference} 为参照；这些指标量化特征值差异，不代表下游检测精度。", "",
              "完整指标：`summary.json`；逐通道：`per_channel.csv`；变化坐标：`changed_coordinates.csv`；",
              "全部变化通道值：`changed_elements.csv`（按 channel、y、x 排序）。", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=ROOT / "pseudo_image_runs")
    parser.add_argument("--frame-id", default="frame")
    parser.add_argument("--reference", "--latest", dest="latest", type=Path, help="reference NPY path (default: latest)")
    parser.add_argument("--candidate", "--maximum", dest="maximum", type=Path, help="candidate NPY path (default: max)")
    parser.add_argument("--reference-label", default="latest")
    parser.add_argument("--candidate-label", default="max")
    parser.add_argument("--output-dir", type=Path, help="default: RUN_DIR/comparison/FRAME_ID")
    parser.add_argument("--atol", type=float, default=0.0)
    parser.add_argument("--rtol", type=float, default=0.0)
    parser.add_argument("--top-k", type=int, default=20)
    args = parser.parse_args(argv)
    if not args.frame_id or Path(args.frame_id).name != args.frame_id or args.frame_id in (".", ".."):
        parser.error("frame-id must be a single directory name")
    latest = args.latest or args.run_dir / "latest" / f"{args.frame_id}_pseudo_image" / "pseudo_image_64ch.npy"
    maximum = args.maximum or args.run_dir / "max" / f"{args.frame_id}_pseudo_image" / "pseudo_image_64ch.npy"
    output = args.output_dir or args.run_dir / "comparison" / args.frame_id
    try:
        report = compare(latest, maximum, output, args.atol, args.rtol, args.top_k,
                         args.reference_label, args.candidate_label)
    except (OSError, ValueError, EOFError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Report: {output / 'report.md'}")
    print(f"Changed coordinates: {report['coordinates']['changed']}; "
          f"changed channel values: {report['scopes']['all_elements']['changed_elements']}")
    for scope, stats in report["scopes"].items():
        print(f"{scope}: MAE={number(stats['mae'])}, RMSE={number(stats['rmse'])}, "
              f"max_abs={number(stats['max_abs_delta'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
