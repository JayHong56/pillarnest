#!/usr/bin/env python3
"""Compare ten real FP32 scatter outputs against RTL latest/max and each other."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sys

WORKSPACE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKSPACE / "temp/rtl/voxelize_kitti_32maxpoint"))
from compare_pseudo_images import compare, load_npy


def ratio(a, b):
    return a / b if b else (0.0 if a == 0 else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("--rtl-experiment", type=Path,
                        help="Reuse the completed RTL runs from another experiment")
    args = parser.parse_args()
    root = args.experiment.resolve()
    rtl_root = args.rtl_experiment.resolve() if args.rtl_experiment else root
    fp_manifest = json.loads((root / "float/manifest.json").read_text())
    rtl_manifest = json.loads((rtl_root / "rtl_manifest.json").read_text())
    legacy = fp_manifest["model_config"]["voxel_encoder"]["legacy"]
    frames = rtl_manifest["frames"]
    fp_info = {item["frame_id"]: item for item in fp_manifest["records"]}
    if frames != fp_manifest["expected_frames"] or len(fp_info) != 10 or len(rtl_manifest["runs"]) != 10:
        raise RuntimeError("Both stages must complete the same ten frames")
    output = root / "comparison"
    output.mkdir(exist_ok=True)
    rtl_link = Path(os.path.relpath(rtl_root / "rtl", output)).as_posix()
    rtl_manifest_link = Path(os.path.relpath(rtl_root / "rtl_manifest.json", output)).as_posix()
    rows, details = [], {}
    pooled = {name: {"l1": 0.0, "squared_l2": 0.0, "max_abs": 0.0} for name in ("fp_latest", "fp_max", "latest_max")}
    total_elements = 0
    for frame in frames:
        if fp_info[frame]["input_sha256"] != rtl_manifest["runs"][frame]["input"]["source_sha256"]:
            raise RuntimeError("Float and RTL used different input bytes: " + frame)
        float_path = root / "float" / frame / "pseudo_image_float32.npy"
        if hashlib.sha256(float_path.read_bytes()).hexdigest() != fp_info[frame]["output_sha256"]:
            raise RuntimeError("FP32 export changed: " + frame)
        rtl_dir = rtl_root / "rtl" / frame
        paths = {mode: rtl_dir / mode / (frame + "_pseudo_image") / "pseudo_image_64ch.npy" for mode in ("latest", "max")}
        reports = {}
        for name, reference, candidate, ref_label, cand_label in (
                ("fp_latest", float_path, paths["latest"], "float32", "rtl_latest"),
                ("fp_max", float_path, paths["max"], "float32", "rtl_max"),
                ("latest_max", paths["latest"], paths["max"], "rtl_latest", "rtl_max")):
            destination = output / frame / name
            print("[COMPARE] {} {}".format(frame, name), flush=True)
            reports[name] = compare(reference, candidate, destination, reference_label=ref_label, candidate_label=cand_label)
        # All three errors must use the SAME denominator to compare their sizes.
        # Build the union support of F, latest and max, including all channels.
        support = None
        for path in (float_path, paths["latest"], paths["max"]):
            shape, values = load_npy(path)
            channels, height, width = shape
            plane = height * width
            if support is None:
                support = bytearray(plane)
            for c in range(channels):
                base = c * plane
                for p in range(plane):
                    if values[base + p] != 0:
                        support[p] = 1
            del values
        common_pixels = sum(support)
        n = channels * common_pixels
        total_elements += n
        rtl_info = rtl_manifest["runs"][frame]["summary"]["latest"]
        row = {"frame": frame, "input_points": rtl_info["input_points"],
               "float_occupied": fp_info[frame]["nonzero_coordinates"],
               "rtl_unique_coordinates": rtl_info["unique_coordinates"],
               "rtl_vectors": rtl_info["records"], "rtl_duplicate_records": rtl_info["duplicate_records"],
               "common_nonzero_coordinates": common_pixels}
        for name, report in reports.items():
            s = report["scopes"]["all_elements"]
            row[name + "_mae"] = s["l1_delta"] / n if n else 0.0
            row[name + "_rmse"] = s["l2_delta"] / math.sqrt(n) if n else 0.0
            row[name + "_max_abs"] = s["max_abs_delta"]
            row[name + "_changed_coordinates"] = report["coordinates"]["changed"]
            row[name + "_changed_elements"] = s["changed_elements"]
            row[name + "_mask_iou"] = report["coordinates"]["nonzero_mask_iou"]
            row[name + "_cosine"] = s["cosine_similarity"]
            pooled[name]["l1"] += s["l1_delta"]
            pooled[name]["squared_l2"] += s["l2_delta"] ** 2
            pooled[name]["max_abs"] = max(pooled[name]["max_abs"], s["max_abs_delta"])
        for denominator in ("fp_latest", "fp_max"):
            for metric in ("mae", "rmse"):
                row["latest_max_over_" + denominator + "_" + metric] = ratio(
                    row["latest_max_" + metric], row[denominator + "_" + metric])
        rows.append(row)
        details[frame] = {"common_support_elements": n, "comparisons": reports}
        with (output / "per_frame.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print("[DONE] {}: FP/latest RMSE={:.6g}, FP/max RMSE={:.6g}, latest-max RMSE={:.6g}, ratio={:.4g}%".format(
            frame, row["fp_latest_rmse"], row["fp_max_rmse"], row["latest_max_rmse"],
            100 * row["latest_max_over_fp_latest_rmse"]), flush=True)
    for item in pooled.values():
        item["mae"] = item["l1"] / total_elements
        item["rmse"] = math.sqrt(item["squared_l2"] / total_elements)
    pooled_ratios = {baseline: {metric: ratio(pooled["latest_max"][metric], pooled[baseline][metric])
                               for metric in ("mae", "rmse")} for baseline in ("fp_latest", "fp_max")}
    if legacy:
        feature_note = "当前浮点 `legacy=True`，特征 0/1 与 RTL 一样使用相对柱中心的偏移。Q 仍包含定点量化、体素分组、坐标边界、点数限制与片段合并等差异。"
        caveat = ("legacy=True aligns x/y feature semantics with RTL. FP-vs-RTL error still includes "
                  "numerical quantization and differences in voxel grouping, coordinate boundaries, point caps "
                  "and fragment merging; it is not an isolated measurement of quantization noise.")
        conclusion_note = "该比例反映合并规则差异相对于当前 RTL 对浮点总偏差的尺度。legacy=True 已对齐前两个特征的语义，但不能把其余体素处理差异归因于纯量化。"
    else:
        feature_note = "当前浮点 `legacy=False`，特征 0/1 是原始 x/y；RTL 同位置是相对柱中心的偏移。体素分组、丢点、片段合并也会影响结果。"
        caveat = ("Current float config uses PillarFeatureNet legacy=False (raw x,y in features 0,1), "
                  "whereas RTL pfe.v uses voxel-center offsets in those positions. FP-vs-RTL error therefore "
                  "includes feature-definition differences, voxel processing/fragmentation and numerical quantization; "
                  "it is not an isolated measurement of quantization noise.")
        conclusion_note = "该比例只表明合并规则差异在当前总偏差中的相对尺度。由于 FP/RTL 特征定义不一致，不能用它断言真实纯量化噪声占主导。"
    summary = {"frames": frames, "life_cycle": rtl_manifest["life_cycle"], "legacy": legacy,
               "rtl_experiment": str(rtl_root), "rtl_reused": rtl_root != root,
               "definitions": {"F": "actual FP32 middle_encoder output with legacy={}".format(legacy),
                               "Q_latest": "RTL latest - F", "Q_max": "RTL max - F", "D": "RTL max - RTL latest",
                               "denominator": "64 * number of coordinates nonzero in F OR latest OR max, per frame",
                               "pooled": "sum L1 and squared L2 across frames; divide by total common-support elements"},
               "interpretation_caveat": caveat, "per_frame": rows, "pooled": pooled,
               "pooled_ratios": pooled_ratios, "total_common_support_elements": total_elements}
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    (output / "details.json").write_text(json.dumps(details, indent=2, allow_nan=False) + "\n")
    rtl_note = ("RTL 复用 `{}` 的已完成仿真；原记录中每帧独立运行两次，LIFE_CYCLE={}。".format(rtl_root, rtl_manifest["life_cycle"])
                if rtl_root != root else "RTL 每帧独立编译、运行两次；LIFE_CYCLE={}。".format(rtl_manifest["life_cycle"]))
    lines = ["# 10 帧 FP32 / RTL latest / RTL max 比较：legacy={}".format(legacy), "",
             "输入：验证集前十帧；浮点与 RTL 使用相同的 velodyne_resorted 文件，逐帧 SHA-256 已核验一致。",
             "实际执行 `E:\\mmdetection3d\\2-kitti_pointpillar.py` 的 main，运行时限制 dataloader 为十帧并关闭可视化。",
             "配置实例化的是 VoxelNet，导出 voxelnet.py 实际调用的 middle_encoder，而不是未被该配置调用的 CenterPoint。",
             "每个浮点输出均为真实 FP32 tensor 的 (64,496,432) NPY；没有采用硬件伪图替代或输出量化。",
             rtl_note, "",
             "## 指标口径", "",
             "F 为浮点伪图，Q_latest = latest − F，Q_max = max − F，D = max − latest。",
             "每帧三组 MAE/RMSE 都使用 F/latest/max 非零坐标的共同并集作为分母，包含这些坐标的全部 64 通道；因此比值不会受不同零背景范围影响。", "",
             "**这里的 Q 是按本次比较口径得到的 RTL 对浮点总偏差，不能直接解释为纯量化误差。**",
             feature_note, "",
             "## 每帧 RMSE 与误差比值", "",
             "| 帧 | FP32→latest RMSE | FP32→max RMSE | latest↔max RMSE | D / Q_latest | D / Q_max | latest↔max 变化坐标 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        lines.append("| {} | {:.7g} | {:.7g} | {:.7g} | {:.5f}% | {:.5f}% | {} |".format(
            r["frame"], r["fp_latest_rmse"], r["fp_max_rmse"], r["latest_max_rmse"],
            100 * r["latest_max_over_fp_latest_rmse"], 100 * r["latest_max_over_fp_max_rmse"],
            r["latest_max_changed_coordinates"]))
    lines += ["", "## 每帧 MAE", "", "| 帧 | FP32→latest MAE | FP32→max MAE | latest↔max MAE | D / Q_latest | D / Q_max |",
              "|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        lines.append("| {} | {:.7g} | {:.7g} | {:.7g} | {:.5f}% | {:.5f}% |".format(
            r["frame"], r["fp_latest_mae"], r["fp_max_mae"], r["latest_max_mae"],
            100 * r["latest_max_over_fp_latest_mae"], 100 * r["latest_max_over_fp_max_mae"]))
    lines += ["", "## 合并统计", "", "| 比较 | MAE | RMSE | 最大绝对差 |", "|---|---:|---:|---:|"]
    for name, s in pooled.items():
        lines.append("| {} | {:.9g} | {:.9g} | {:.9g} |".format(name, s["mae"], s["rmse"], s["max_abs"]))
    lines += ["", "合并后 D 的 RMSE 分别为 Q_latest / Q_max 的 {:.5f}% / {:.5f}%；MAE 比值分别为 {:.5f}% / {:.5f}%。".format(
        100 * pooled_ratios["fp_latest"]["rmse"], 100 * pooled_ratios["fp_max"]["rmse"],
        100 * pooled_ratios["fp_latest"]["mae"], 100 * pooled_ratios["fp_max"]["mae"]), "",
        conclusion_note, "",
        "## 文件", "", "- [逐帧完整指标 CSV](per_frame.csv)", "- [结构化汇总](summary.json)",
        "- [十帧全部对比详情 JSON](details.json)", "- [浮点运行配置](../float/manifest.json)",
        "- [RTL 输入及源码/权重校验]({})".format(rtl_manifest_link), ""]
    for frame in frames:
        lines.append("- {}：[FP32](../float/{}/pseudo_image_float32.npy) · [latest]({}/{}/latest/{}_pseudo_image/pseudo_image_64ch.npy) · [max]({}/{}/max/{}_pseudo_image/pseudo_image_64ch.npy) · [FP/latest]({}/fp_latest/report.md) · [FP/max]({}/fp_max/report.md) · [latest/max]({}/latest_max/report.md)".format(
            frame, frame, rtl_link, frame, frame, rtl_link, frame, frame, frame, frame, frame))
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("[REPORT] " + str(output / "report.md"), flush=True)


if __name__ == "__main__":
    main()
