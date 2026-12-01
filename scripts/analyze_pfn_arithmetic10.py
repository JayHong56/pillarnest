#!/usr/bin/env python
"""Isolate PFN arithmetic error using captured RTL inputs (Python 3.6 + NumPy).

This reference keeps the RTL PFE values, fragment boundaries and scatter rules.
It excludes input/PFE quantization, voxel grouping and model feature differences.
An exact integer replay must match every captured PFN output before reporting.
"""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
import numpy as np


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_rom(path, bits):
    words = np.array([int(v, 16) for v in path.read_text().split()], dtype=np.int64)
    return np.where(words >= 2 ** (bits - 1), words - 2 ** bits, words)


def stats(delta, support):
    values = delta[:, support].astype(np.float64)
    l1 = float(np.abs(values).sum())
    squared = float(np.square(values).sum())
    n = int(values.size)
    return {"elements": n, "l1": l1, "squared_l2": squared,
            "mae": l1 / n, "rmse": math.sqrt(squared / n),
            "max_abs": float(np.abs(values).max())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("--project", type=Path, default=Path(r"E:\mmdetection3d"))
    args = parser.parse_args()
    root = args.experiment.resolve()
    params = args.project / "my_output_parameters/pfn_layer_fused_int_kitti_hardware"
    manifest = json.loads((root / "rtl_manifest.json").read_text())
    output = root / "pfn_arithmetic"
    output.mkdir(exist_ok=True)
    rtl = Path(__file__).resolve().parents[1] / "temp/rtl/voxelize_kitti_32maxpoint/pfn_perpt.v"
    source = rtl.read_text(encoding="utf-8")
    shift = int(re.search(r"DEQUANT_SHIFT\s*=\s*(\d+)", source).group(1))
    multiplier = int(re.search(r"DEQUANT_MUL\s*=\s*16'sd(\d+)", source).group(1))
    # These files were used by all simulations. Reject a changed ROM/source.
    for p in [rtl] + [params / n for n in ("pfn_weight.mem", "pfn_bias.mem", "bias_relu.mem")]:
        recorded = [v for k, v in manifest["source_sha256"].items() if Path(k).name == p.name]
        if recorded != [digest(p)]:
            raise RuntimeError("Source/ROM changed since simulation: " + str(p))
    weights = np.loadtxt(str(params / "W_fused_fp32.txt"), dtype=np.float32).astype(np.float64)
    bias = np.loadtxt(str(params / "Bias_fused_fp32.txt"), dtype=np.float32).astype(np.float64)
    weight_codes = []
    for line in (params / "pfn_weight.mem").read_text().split():
        weight_codes.append([int(line[i:i + 4], 16) for i in range(0, len(line), 4)])
    weight_codes = np.array(weight_codes, dtype=np.int64)
    weight_codes = np.where(weight_codes >= 32768, weight_codes - 65536, weight_codes)
    bias_codes = read_rom(params / "pfn_bias.mem", 32)
    padding_codes = np.array([int(v, 16) for v in (params / "bias_relu.mem").read_text().split()], dtype=np.int64)
    scales = np.array([32768, 32768, 4096, 32768, 32768, 32768, 4096, 32768, 32768])
    if weights.shape != (64, 9) or weight_codes.shape != (64, 9):
        raise RuntimeError("Unexpected weight shape")
    # Confirm exported float weights really belong to the inference checkpoint.
    checkpoint = args.project / "checkpoints/hv_pointpillars_secfpn_6x8_160e_kitti-3d-3class_20200620_230421-aa0f3adb.pth"
    # The installed NumPy and PyTorch bundle different OpenMP runtimes. Keep
    # checkpoint loading in a separate process rather than allowing duplicates.
    check_code = """
import json, sys, torch
torch.set_num_threads(2)
state = torch.load(sys.argv[1], map_location='cpu')['state_dict']
p = 'voxel_encoder.pfn_layers.0.'
a = state[p + 'norm.weight'] / torch.sqrt(state[p + 'norm.running_var'] + 1e-3)
w = state[p + 'linear.weight'] * a[:, None]
b = state[p + 'norm.bias'] - state[p + 'norm.running_mean'] * a
print(json.dumps({'weight': w.tolist(), 'bias': b.tolist()}))
"""
    checked = subprocess.check_output([sys.executable, "-B", "-c", check_code, str(checkpoint)])
    checked = json.loads(checked.decode("utf-8"))
    fused_w = np.array(checked["weight"])
    fused_b = np.array(checked["bias"])
    w_error = float(np.max(np.abs(fused_w - weights)))
    b_error = float(np.max(np.abs(fused_b - bias)))
    if not np.allclose(fused_w, weights, atol=2e-6, rtol=1e-6) or not np.allclose(fused_b, bias, atol=2e-6, rtol=1e-6):
        raise RuntimeError("Floating ROM export does not match model checkpoint: {}, {}".format(w_error, b_error))
    print("[WEIGHTS] checkpoint agrees; max delta W={}, bias={}".format(w_error, b_error), flush=True)
    rows = []
    pooled = {k: {"elements": 0, "l1": 0., "squared_l2": 0., "max_abs": 0.} for k in ("quant_latest", "quant_max", "latest_max")}
    for frame in manifest["frames"]:
        folder = root / "rtl" / frame / "latest" / (frame + "_pseudo_image")
        raw_path = folder / "pfn_output_1024.csv"
        if digest(raw_path) != manifest["runs"][frame]["capture_sha256"]:
            raise RuntimeError("PFN capture changed: " + frame)
        with raw_path.open() as stream:
            records = list(csv.DictReader(stream))
        coords = np.array([[int(v["voxel_y"]), int(v["voxel_x"])] for v in records], dtype=np.int64)
        captured = np.array([[(int(v["data_hex"], 16) >> (16 * c)) & 65535 for c in range(64)]
                             for v in records], dtype=np.int64)
        points = np.loadtxt(str(folder / "pfn_layer_pfe_input_dec.csv"), delimiter=",", skiprows=1)
        raw_inputs = np.rint(points[:, 3:] * scales).astype(np.int64)
        if np.max(np.abs(points[:, 3:] * scales - raw_inputs)) > .0165 or np.any(raw_inputs < -32768) or np.any(raw_inputs > 32767):
            raise RuntimeError("Cannot recover exact input words from decimal log")
        # With ready held high, this PFN pipeline emits 30 ns after the last
        # input handshake. Unlike the debug pt_cnt field, these timestamps
        # remain correct for overlapping pipeline activity and adjacent fragments.
        ends_ps = np.array([int(round(float(v["time_ns"]) * 1000)) - 30000 for v in records])
        ends = np.searchsorted(points[:, 0].astype(np.int64), ends_ps)
        if np.any(ends >= len(points)) or not np.array_equal(points[ends, 0], ends_ps):
            raise RuntimeError("Unexpected PFN latency; cannot establish fragment boundaries")
        starts = np.r_[0, ends[:-1] + 1]
        counts = ends - starts + 1
        if ends[-1] != len(points) - 1 or np.any(counts < 1) or np.any(counts > 32):
            raise RuntimeError("Incomplete or invalid fragments")
        expanded_coords = np.repeat(coords[:, ::-1], counts, axis=0)
        if not np.array_equal(expanded_coords, points[:, 1:3]):
            raise RuntimeError("PFE and PFN fragment coordinates disagree")
        # Exact two's-complement RTL replay: 32-bit accumulator wrap, ReLU,
        # multiplier/shift/slice, unsigned max pooling and padding baseline.
        accum = raw_inputs.dot(weight_codes.T) + bias_codes
        overflow_count = int(np.count_nonzero((accum < -(2 ** 31)) | (accum >= 2 ** 31)))
        accum = (accum + 2 ** 31) % (2 ** 32) - 2 ** 31
        point_codes = np.where(accum < 0, 0, ((accum * multiplier) >> shift) & 65535)
        replay = np.maximum.reduceat(point_codes, starts, axis=0)
        replay[counts < 32] = np.maximum(replay[counts < 32], padding_codes)
        mismatch = int(np.count_nonzero(replay != captured))
        if mismatch:
            raise RuntimeError("Integer replay mismatches {} channel values in {}".format(mismatch, frame))
        # Floating arithmetic on the SAME already quantized PFE features.
        real_inputs = raw_inputs.astype(np.float64) / scales
        floating_points = np.maximum(real_inputs.dot(weights.T) + bias, 0.)
        floating_vectors = np.maximum.reduceat(floating_points, starts, axis=0)
        floating_vectors[counts < 32] = np.maximum(floating_vectors[counts < 32], np.maximum(bias, 0.))
        refs = {mode: np.zeros((64, 496, 432), dtype=np.float32) for mode in ("latest", "max")}
        reconstructed = {mode: np.zeros((64, 496, 432), dtype=np.float32) for mode in refs}
        captured_float = np.where(captured >= 32768, captured - 65536, captured) / 256.
        for (y, x), value, code in zip(coords, floating_vectors, captured_float):
            refs["latest"][:, y, x] = value
            refs["max"][:, y, x] = np.maximum(refs["max"][:, y, x], value)
            reconstructed["latest"][:, y, x] = code
            reconstructed["max"][:, y, x] = np.maximum(reconstructed["max"][:, y, x], code)
        actual = {}
        for mode in refs:
            path = root / "rtl" / frame / mode / (frame + "_pseudo_image") / "pseudo_image_64ch.npy"
            actual[mode] = np.load(str(path))
            if not np.array_equal(actual[mode], reconstructed[mode]):
                raise RuntimeError("Scatter replay disagrees: {} {}".format(frame, mode))
        support = np.any(refs["latest"] != 0, axis=0) | np.any(refs["max"] != 0, axis=0)
        support |= np.any(actual["latest"] != 0, axis=0) | np.any(actual["max"] != 0, axis=0)
        differences = {"quant_latest": actual["latest"].astype(np.float64) - refs["latest"],
                       "quant_max": actual["max"].astype(np.float64) - refs["max"],
                       "latest_max": actual["max"].astype(np.float64) - actual["latest"]}
        row = {"frame": frame, "pfe_points": len(points), "fragments": len(records),
               "integer_replay_mismatches": mismatch, "accumulator_overflow_values": overflow_count,
               "support_coordinates": int(support.sum())}
        for name, delta in differences.items():
            s = stats(delta, support)
            for metric in ("mae", "rmse", "max_abs"):
                row[name + "_" + metric] = s[metric]
            for metric in ("elements", "l1", "squared_l2"):
                pooled[name][metric] += s[metric]
            pooled[name]["max_abs"] = max(pooled[name]["max_abs"], s["max_abs"])
        for mode in ("latest", "max"):
            for metric in ("mae", "rmse"):
                row["D_over_quant_" + mode + "_" + metric] = row["latest_max_" + metric] / row["quant_" + mode + "_" + metric]
        dest = output / frame
        dest.mkdir(exist_ok=True)
        for mode, values in refs.items():
            np.save(str(dest / ("pfn_float_reference_" + mode + ".npy")), values)
        row["pfe_log_sha256"] = digest(folder / "pfn_layer_pfe_input_dec.csv")
        rows.append(row)
        (dest / "metrics.json").write_text(json.dumps(row, indent=2))
        with (output / "per_frame.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print("[PFN] {} exact replay PASS; Q RMSE={:.6g}/{:.6g}, D={:.6g}, D/Q={:.3f}x/{:.3f}x".format(
            frame, row["quant_latest_rmse"], row["quant_max_rmse"], row["latest_max_rmse"],
            row["D_over_quant_latest_rmse"], row["D_over_quant_max_rmse"]), flush=True)
    for s in pooled.values():
        s["mae"] = s["l1"] / s["elements"]
        s["rmse"] = math.sqrt(s["squared_l2"] / s["elements"])
    ratios = {mode: {m: pooled["latest_max"][m] / pooled["quant_" + mode][m] for m in ("mae", "rmse")}
              for mode in ("latest", "max")}
    summary = {"scope": "PFN arithmetic only, conditional on actual quantized RTL PFE inputs and fragments; excludes PFE/input quantization and feature/voxelization differences",
               "reference": "FP64 fused linear + bias + ReLU + max pool on recovered exact PFE input words; saved as FP32",
               "validation": "exact integer PFN replay and latest/max scatter match every RTL output; coordinates and 30ns pipeline latency validated",
               "checkpoint_sha256": digest(checkpoint), "checkpoint_weight_max_abs_delta": w_error,
               "checkpoint_bias_max_abs_delta": b_error, "dequant_shift": shift, "dequant_multiplier": multiplier,
               "parameter_sha256": {p.name: digest(p) for p in params.iterdir() if p.suffix in (".mem", ".txt")},
               "per_frame": rows, "pooled": pooled, "pooled_ratios": ratios}
    (output / "summary.json").write_text(json.dumps(summary, indent=2))
    lines = ["# PFN 定点算术误差：同输入、同片段的补充实验", "",
             "使用已导出的 RTL PFE 输入，恢复其精确的 16 位数值；以对应 FP32 融合权重作浮点线性层、ReLU、池化和 scatter 重算。",
             "该参考保持 RTL 的特征定义、片段边界和两种合并规则，因此隔离 PFN 权重量化、偏置量化、去量化近似及输出截断等算术误差。",
             "**不包含输入/PFE 量化误差，也不是原模型 middle_encoder 导出结果的替代品。** 浮点乘加用 FP64 计算，参考伪图保存为 FP32。",
             "64×9 权重及偏置已与本次模型 checkpoint 核验一致。逐点整数运算重放、片段池化、两种 scatter 均逐值匹配 RTL，10 帧零不一致。",
             "片段依据 PFN 输出时间减去 30ns 对齐 PFE 输入末点，并检查每个坐标、点数及全部输入均被消耗；原调试 CSV 的 pt_cnt 存在流水重叠问题，因此未采用该字段。", "",
             "每帧采用四张伪图非零坐标的共同并集，包含全部 64 通道。D = RTL max − latest；Q 为相同合并规则下 RTL − 同输入浮点 PFN 参考。", "",
             "| 帧 | Q_latest RMSE | Q_max RMSE | D RMSE | D/Q_latest | D/Q_max |",
             "|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        lines.append("| {} | {:.7g} | {:.7g} | {:.7g} | {:.4f}× | {:.4f}× |".format(
            r["frame"], r["quant_latest_rmse"], r["quant_max_rmse"], r["latest_max_rmse"],
            r["D_over_quant_latest_rmse"], r["D_over_quant_max_rmse"]))
    lines += ["", "## 合并统计", "", "| 比较 | MAE | RMSE | 最大绝对差 |", "|---|---:|---:|---:|"]
    for name, s in pooled.items():
        lines.append("| {} | {:.9g} | {:.9g} | {:.9g} |".format(name, s["mae"], s["rmse"], s["max_abs"]))
    lines += ["", "D/Q_latest：RMSE {:.5f}×，MAE {:.5f}×；D/Q_max：RMSE {:.5f}×，MAE {:.5f}×。".format(
        ratios["latest"]["rmse"], ratios["latest"]["mae"], ratios["max"]["rmse"], ratios["max"]["mae"]), "",
        "注意：两种合并规则各自对应一个同输入浮点参考，Q_latest 与 Q_max 的参考也随规则变化。",
        "- [逐帧全部指标](per_frame.csv)", "- [校验与汇总 JSON](summary.json)",
        "- [原模型真实浮点输出对 RTL 的比较](../comparison/report.md)"]
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("[DONE] " + str(output / "report.md"), flush=True)


if __name__ == "__main__":
    main()
