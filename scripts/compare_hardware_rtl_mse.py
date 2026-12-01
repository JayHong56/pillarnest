#!/usr/bin/env python3
"""Compare one board frame and both RTL scatters to a legacy=True PyTorch frame.

Uses Python's standard library. Reports MSE over the full grid and a shared
nonzero-coordinate union; no per-image normalization or alignment is applied.
"""
import argparse
from array import array
import csv
import json
import math
from pathlib import Path, PureWindowsPath
import re
import sys

WORKSPACE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKSPACE / "temp/rtl/voxelize_kitti_32maxpoint"))
from compare_pseudo_images import file_hash, load_npy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frame", default="000001")
    parser.add_argument("--hardware-root", type=Path, default=Path("/mnt/e/verilog/board/lwIP/lwIP"))
    parser.add_argument("--float-experiment", type=Path, default=WORKSPACE / "analysis/kitti10_life150_legacy_true_20261013")
    parser.add_argument("--rtl-experiment", type=Path, default=WORKSPACE / "analysis/kitti10_life150_20261013")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    frame = args.frame
    if not re.fullmatch(r"\d{6}", frame):
        parser.error("frame must have six digits")
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    fm = json.loads((args.float_experiment / "float/manifest.json").read_text())
    rm = json.loads((args.rtl_experiment / "rtl_manifest.json").read_text())
    if fm["model_config"]["voxel_encoder"]["legacy"] is not True:
        raise ValueError("The reference must use legacy=True")
    record = next(v for v in fm["records"] if v["frame_id"] == frame)
    rtl_run = rm["runs"][frame]
    source = Path(rtl_run["input"]["source"])
    source_hash = file_hash(source)
    if source_hash != record["input_sha256"] or source_hash != rtl_run["input"]["source_sha256"]:
        raise ValueError("Float/RTL input hashes do not match the current point cloud")
    for path, expected in rm["source_sha256"].items():
        if file_hash(Path(path)) != expected:
            raise ValueError("RTL/ROM changed since simulation: " + path)
    with (args.hardware_root / "outputs/summary.csv").open(encoding="utf-8-sig") as stream:
        board_rows = [r for r in csv.DictReader(stream) if PureWindowsPath(r["input_file"]).stem == frame]
    if len(board_rows) != 1:
        raise ValueError("Expected one hardware log row for this frame")
    board = board_rows[0]
    if (PureWindowsPath(board["input_file"]).parent.name != "velodyne_resorted"
            or int(board["input_bytes"]) != source.stat().st_size
            or int(board["points"]) != rtl_run["input"]["points"]
            or int(board["resp_flags"], 0) != 0):
        raise ValueError("Hardware input/status metadata disagrees")
    paths = {"pytorch": args.float_experiment / "float" / frame / "pseudo_image_float32.npy",
             "hardware": args.hardware_root / "outputs_img" / (frame + "_pseudo_image") / "pseudo_image_64ch.npy"}
    for mode in ("latest", "max"):
        paths["rtl_" + mode] = args.rtl_experiment / "rtl" / frame / mode / (frame + "_pseudo_image") / "pseudo_image_64ch.npy"
        if file_hash(paths["rtl_" + mode].parent / "pfn_output_1024.csv") != rtl_run["capture_sha256"]:
            raise ValueError("RTL capture changed: " + mode)
    if file_hash(paths["pytorch"]) != record["output_sha256"]:
        raise ValueError("Float export changed")
    tensors, masks, file_info = {}, {}, {}
    expected_shape = (64, 496, 432)
    channels, height, width = expected_shape
    plane = height * width
    for name, path in paths.items():
        shape, values = load_npy(path)
        if shape != expected_shape:
            raise ValueError("Unexpected shape: {} {}".format(name, shape))
        mask = bytearray(plane)
        minimum = maximum = 0.
        for i, value in enumerate(values):
            if value:
                if not math.isfinite(value):
                    raise ValueError("Nonfinite value: " + name)
                mask[i % plane] = 1
                minimum, maximum = min(minimum, value), max(maximum, value)
        tensors[name], masks[name] = values, mask
        file_info[name] = {"path": str(path), "sha256": file_hash(path), "shape": list(shape),
                           "nonzero_coordinates": sum(mask), "min": minimum, "max": maximum}
        print("[LOAD] {}: {} active coordinates, range=[{}, {}]".format(name, sum(mask), minimum, maximum), flush=True)
    # Check the board NPY against the original received HWC int16 payload.
    # This proves the plotted per-channel normalization was not applied to NPY.
    raw_path = args.hardware_root / "outputs" / (frame + "_pseudo_image.bin")
    raw = array("h")
    if raw.itemsize != 2 or raw_path.stat().st_size != channels * plane * 2:
        raise ValueError("Unexpected board payload format/size")
    with raw_path.open("rb") as stream:
        raw.fromfile(stream, channels * plane)
    if sys.byteorder != "little":
        raw.byteswap()
    hw = tensors["hardware"]
    for c in range(channels):
        base = c * plane
        if any(hw[base + p] != raw[p * channels + c] / 256. for p in range(plane)):
            raise ValueError("Hardware NPY is not exactly the dequantized raw payload")
    del raw
    print("[CHECK] hardware raw int16 / 256 matches NPY exactly", flush=True)
    support = [p for p in range(plane) if any(mask[p] for mask in masks.values())]
    names = ("hardware", "rtl_latest", "rtl_max")
    error_maps = {n: array("d", [0.]) * plane for n in names}
    gaps = {n: {"sse_map": array("d", [0.]) * plane, "changed": bytearray(plane),
                "changed_values": 0, "max_abs": 0.} for n in ("rtl_latest", "rtl_max")}
    f, h, l, m = (tensors[n] for n in ("pytorch", "hardware", "rtl_latest", "rtl_max"))
    eh, el, em = (error_maps[n] for n in names)
    for c in range(channels):
        base = c * plane
        for p in support:
            i = base + p
            fv, hv, lv, mv = f[i], h[i], l[i], m[i]
            eh[p] += (hv - fv) ** 2
            el[p] += (lv - fv) ** 2
            em[p] += (mv - fv) ** 2
            for name, value in (("rtl_latest", lv), ("rtl_max", mv)):
                d = value - hv
                if d:
                    g = gaps[name]
                    g["sse_map"][p] += d * d
                    g["changed"][p] = 1
                    g["changed_values"] += 1
                    g["max_abs"] = max(g["max_abs"], abs(d))
    shared_n = channels * len(support)
    full_n = channels * plane
    metrics, diagnosis = {}, {}
    for name in names:
        errors, mask = error_maps[name], masks[name]
        sse = math.fsum(errors)
        both = [p for p in support if masks["pytorch"][p] and mask[p]]
        missing = [p for p in support if masks["pytorch"][p] and not mask[p]]
        extra = [p for p in support if not masks["pytorch"][p] and mask[p]]
        metrics[name] = {"sse": sse, "full_grid_mse": sse / full_n, "shared_active_mse": sse / shared_n,
                         "both_nonzero_coordinates": len(both), "missing_coordinates": len(missing),
                         "extra_coordinates": len(extra), "both_nonzero_sse": math.fsum(errors[p] for p in both),
                         "missing_sse": math.fsum(errors[p] for p in missing), "extra_sse": math.fsum(errors[p] for p in extra)}
        assert math.isclose(sse, metrics[name]["both_nonzero_sse"] + metrics[name]["missing_sse"] + metrics[name]["extra_sse"], rel_tol=1e-12)
    for name, g in gaps.items():
        sse = math.fsum(g["sse_map"])
        diagnosis[name] = {"hardware_rtl_full_grid_mse": sse / full_n, "hardware_rtl_shared_active_mse": sse / shared_n,
                           "hardware_rtl_changed_coordinates": sum(g["changed"]), "hardware_rtl_changed_values": g["changed_values"],
                           "hardware_rtl_max_abs": g["max_abs"], "rtl_over_hardware_mse": metrics[name]["sse"] / metrics["hardware"]["sse"],
                           "rtl_mse_change_vs_hardware_percent": 100 * (metrics[name]["sse"] / metrics["hardware"]["sse"] - 1),
                           "rtl_closer_coordinates": sum(error_maps[name][p] < eh[p] for p in support),
                           "hardware_closer_coordinates": sum(error_maps[name][p] > eh[p] for p in support)}
        previous = args.float_experiment / "comparison" / frame / ("fp_" + name[4:]) / "summary.json"
        if previous.exists():
            prior_mse = json.loads(previous.read_text())["scopes"]["all_elements"]["mse"]
            if not math.isclose(prior_mse, metrics[name]["full_grid_mse"], rel_tol=1e-10, abs_tol=1e-14):
                raise ValueError("Independent RTL MSE check disagrees: " + name)
    ranking = sorted(names, key=lambda n: metrics[n]["sse"])
    summary = {"frame": frame, "legacy": True, "life_cycle": rm["life_cycle"], "shape": list(expected_shape),
               "full_grid_elements": full_n, "shared_active_coordinates": len(support), "shared_active_elements": shared_n,
               "mse_definition": "sum((candidate - PyTorch legacy=True)^2) / N; float64 accumulation",
               "shared_mask": "nonzero-coordinate union of PyTorch, hardware, RTL latest and RTL max; all 64 channels",
               "ranking_closest_first": ranking, "metrics": metrics, "hardware_rtl_diagnosis": diagnosis,
               "files": file_info, "input_sha256": source_hash, "hardware_log_record": board,
               "hardware_raw_sha256": file_hash(raw_path), "hardware_npy_matches_raw_div256": True,
               "hardware_input_provenance": "recorded resorted path, point count and size match; historical input hash not recorded by board uploader",
               "current_rtl_and_rom_match_simulation": True, "reused_rtl_experiment": str(args.rtl_experiment),
               "reused_pytorch_experiment": str(args.float_experiment)}
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    with (output / "mse.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["candidate"] + list(metrics["hardware"]))
        writer.writeheader()
        writer.writerows(dict(candidate=name, **metrics[name]) for name in names)
    with (output / "per_coordinate.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["x", "y", "float_nonzero", "hardware_nonzero", "latest_nonzero", "max_nonzero",
                         "hardware_sse", "latest_sse", "max_sse", "latest_minus_hardware_sse", "max_minus_hardware_sse"])
        for p in support:
            writer.writerow([p % width, p // width] + [masks[n][p] for n in ("pytorch",) + names]
                            + [eh[p], el[p], em[p], el[p] - eh[p], em[p] - eh[p]])
    labels = {"hardware": "板上硬件", "rtl_latest": "RTL latest", "rtl_max": "RTL max"}
    lines = ["# {} 帧：板上硬件 / RTL 对 mmdetection3d 的 MSE".format(frame), "",
             "基准为 mmdetection3d 实际 middle_encoder FP32 输出，`legacy=True`。",
             "板上记录的输入为同帧 velodyne_resorted，{} 点，状态 OK。RTL/PyTorch 输入 SHA-256 一致。".format(board["points"]),
             "当前 RTL/ROM 与已完成仿真版本逐文件哈希一致；复用 LIFE_CYCLE={} 的结果。".format(rm["life_cycle"]),
             "三种候选均为 (64,496,432)，按相同坐标和通道直接比较。板上 NPY 已逐值核验等于原始 int16 输出 / 256；info.txt 中的 per-channel normalize 只用于 PNG 显示。", "",
             "## MSE", "", "全图分母 N={}；非零坐标共同并集为 {} 个坐标，分母 N={}。各候选使用相同分母。".format(full_n, len(support), shared_n), "",
             "| 候选 | 全图 MSE | 共同非零坐标 MSE |", "|---|---:|---:|"]
    for name in names:
        lines.append("| {} | {:.12g} | {:.12g} |".format(labels[name], metrics[name]["full_grid_mse"], metrics[name]["shared_active_mse"]))
    lines += ["", "与 mmdetection3d 的差异由小到大：**{}**。两个统计口径的排序和误差比值完全一致。".format(" < ".join(labels[n] for n in ranking)), ""]
    for name in ("rtl_latest", "rtl_max"):
        d = diagnosis[name]
        lines.append("- {} 的 MSE 是硬件的 {:.6f} 倍，变化 {:+.4f}%；硬件与该 RTL 有 {} 个坐标、{} 个通道值不同。".format(
            labels[name], d["rtl_over_hardware_mse"], d["rtl_mse_change_vs_hardware_percent"],
            d["hardware_rtl_changed_coordinates"], d["hardware_rtl_changed_values"]))
    lines += ["", "## 误差来源定位", "", "| 候选 | 双方非零坐标 SSE | 浮点独有坐标/其 SSE | 候选独有坐标/其 SSE |",
              "|---|---:|---:|---:|"]
    for name, s in metrics.items():
        lines.append("| {} | {:.9g} | {} / {:.9g} | {} / {:.9g} |".format(labels[name], s["both_nonzero_sse"],
            s["missing_coordinates"], s["missing_sse"], s["extra_coordinates"], s["extra_sse"]))
    lines += ["", "上述分解区分坐标占用差异与共同坐标上的特征差异；仅凭伪图不能进一步断定各部分由哪个 RTL 模块造成。",
              "这是该帧中间特征的总偏差，包含量化及体素处理差异，不代表检测精度，也不能直接外推到全部帧。",
              "硬件上传日志未记录当时点云哈希；已核对其输入路径、字节数、点数和接收状态，不能据此证明历史文件字节完全未变。", "",
              "## 文件", "", "- [MSE CSV](mse.csv)", "- [完整统计与输入校验](summary.json)", "- [逐坐标 SSE 与差值](per_coordinate.csv)", ""]
    for name, meta in file_info.items():
        lines.append("- {}：`{}`".format(name, meta["path"]))
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"ranking": ranking, "metrics": metrics, "diagnosis": diagnosis}, indent=2), flush=True)
    print("[REPORT] " + str(output / "report.md"), flush=True)


if __name__ == "__main__":
    main()
