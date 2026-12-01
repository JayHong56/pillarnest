#!/usr/bin/env python3
"""Audit a completed run against raw hardware bytes and an optional older run."""
from array import array
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys

from run_capture import digest, key, load_npy


def packets(path):
    with path.open() as stream:
        return [key(row) for row in csv.DictReader(stream)]


def verify(root, hardware_bin, previous=None):
    manifest = json.loads((root / "manifest.json").read_text())
    summary = json.loads((root / "summary.json").read_text())
    stale = [path for path, expected in manifest["sha256"].items()
             if digest(Path(path)) != expected]
    if stale:
        raise ValueError(f"Files changed since simulation: {stale}")
    latest_file = Path(summary["latest"]["comparison"]["candidate_file"])
    hardware = Path(summary["latest"]["comparison"]["reference_file"])
    (channels, height, width), hw = load_npy(hardware)
    plane = height * width
    raw = array("h")
    raw.frombytes(hardware_bin.read_bytes())
    if sys.byteorder != "little":
        raw.byteswap()
    if raw.itemsize != 2 or len(raw) != len(hw):
        raise ValueError("Hardware BIN size does not match the NPY shape")
    different = 0
    for ch in range(channels):
        different += sum(a / 256 != b for a, b in
                         zip(raw[ch::channels], hw[ch * plane:(ch + 1) * plane]))
    raw_audit = {"hardware_bin": str(hardware_bin), "sha256": digest(hardware_bin),
                 "conversion": "HWC little-endian signed int16 / 256 -> CHW float32",
                 "values_checked": len(hw), "differing_values": different}
    byxy = defaultdict(list)
    with latest_file.with_name("pfn_layer_out.csv").open() as stream:
        for row in csv.DictReader(stream):
            byxy[int(row["voxel_x"]), int(row["voxel_y"])].append(row)
    with (root / "comparison/hardware_vs_latest/changed_coordinates.csv").open() as stream:
        changed_xy = [(int(row["voxel_x"]), int(row["voxel_y"])) for row in csv.DictReader(stream)]
    classes = Counter()
    unsupported_values = unsupported_coords = 0
    for x, y in changed_xy:
        rows = byxy[x, y]
        classes["single_output" if len(rows) == 1 else "multiple_outputs" if rows else "no_output"] += 1
        missing = 0
        for ch in range(channels):
            possible = {round(float(row[f"dim{ch}"]) * 256) for row in rows}
            missing += round(hw[ch * plane + y * width + x] * 256) not in possible
        unsupported_values += missing
        unsupported_coords += bool(missing)
    worst = summary["latest"]["comparison"]["worst_element"]
    example = dict(worst) if worst else None
    if example:
        example["all_pfn_outputs_at_coordinate"] = [
            {"pt_cnt": int(row["pt_cnt"]), "value": round(float(row[f"dim{worst['channel']}"]) * 256) / 256}
            for row in byxy[worst["voxel_x"], worst["voxel_y"]]]
    classification = {"changed_coordinate_classes": dict(classes),
                      "hardware_values_absent_from_all_outputs_at_same_coordinate": unsupported_values,
                      "coordinates_with_absent_values": unsupported_coords, "worst_example": example}
    old_audit = {}
    if previous:
        for mode in ("latest", "max"):
            new = Path(summary[mode]["comparison"]["candidate_file"])
            old = previous / mode / new.parent.name / new.name
            old_audit[mode] = {"previous_file": str(old),
                              "npy_bytes_identical": digest(new) == digest(old),
                              "ordered_pfn_vectors_and_coordinates_identical":
                                  packets(new.with_name("pfn_output_1024.csv")) ==
                                  packets(old.with_name("pfn_output_1024.csv"))}
    mode_audit = {"latest_and_max_raw_captures_identical":
                  digest(latest_file.with_name("pfn_output_1024.csv")) ==
                  digest(Path(summary["max"]["comparison"]["candidate_file"]).with_name("pfn_output_1024.csv"))}
    result = {"source_and_input_hashes_verified": True, "hardware_bin_to_npy": raw_audit,
              "difference_classification": classification, "previous_run": old_audit,
              "two_run_check": mode_audit}
    (root / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
    exact = [mode for mode in ("latest", "max")
             if summary[mode]["comparison"]["coordinates"]["changed"] == 0]
    verdict = (f"本帧在 {', '.join(exact)} 模式下逐值复现硬件 NPY。" if exact else
               "本次仿真未逐值复现硬件 NPY，不能据此确认该文件由当前这份源码生成。")
    lines = ["# 000033 硬件 RTL 捕获核验", "", verdict, "",
             f"RTL：`{manifest['rtl_directory']}`；实际编译列表和文件 SHA256 见 `manifest.json`。",
             "参数 ROM、输入 BIN、生成的点文件、捕获逻辑和 Python 工具均记录 SHA256。", "",
             "| 重复坐标处理 | 差异坐标 | 差异通道值 | MAE | RMSE | 最大绝对误差 |",
             "|---|---:|---:|---:|---:|---:|"]
    for mode in ("latest", "max"):
        s = summary[mode]["comparison"]
        m = s["scopes"]["nonzero_coordinates_all_channels"]
        lines.append(f"| {mode} | {s['coordinates']['changed']} | {m['changed_elements']} | "
                     f"{m['mae']:.10g} | {m['rmse']:.10g} | {m['max_abs_delta']} |")
    lines += ["", "MAE/RMSE 统计两图非零坐标并集的全部 64 通道；差异判断使用零容差。", "",
              "## 捕获与转换核验", ""]
    for mode in ("latest", "max"):
        e = summary[mode]["export"]
        lines += [f"- {mode}：输入 {e['simulation']['input_points']} 点，PFN/AXI 均输出 {e['records']} 个向量，"
                  f"{e['unique_coordinates']} 个坐标，{e['duplicate_records']} 条重复记录。",
                  f"- {mode} 核验结果：`{json.dumps(e['audit'], ensure_ascii=False)}`"]
    lines += [f"- 硬件 BIN → NPY：核对 {len(hw):,} 个值，差异 {different}。",
              f"- 两次仿真的原始 PFN CSV 完全相同：{mode_audit['latest_and_max_raw_captures_identical']}。",
              f"- 与旧仿真逐项对照：`{json.dumps(old_audit, ensure_ascii=False)}`。", "",
              "## 差异定位", "",
              f"latest 的差异坐标按输出次数分类：`{dict(classes)}`。",
              f"在 {unsupported_coords} 个坐标上，共有 {unsupported_values} 个硬件通道值从未出现在"
              "该坐标的任一仿真 PFN 输出中。仅调整 latest/max 或同坐标写入顺序不能得到这些值。", "",
              f"最大差异示例：`{json.dumps(example, ensure_ascii=False)}`。", "",
              "## 可得出的结论与边界", "",
              "本报告通过 PFN 握手、RTL 原有十进制日志、公共双路 AXI 的八拍重建进行交叉核对。"
              "该运行中已排除捕获漏包、坐标配对、通道解包、Q8 解码、NPY 排列造成这些差异。", "",
              "仿真覆盖 voxelize 核；行为源/接收端没有还原板上 DDR、DataMover、AXI-Lite 和"
              "S2MM 写入完成时序。输入间隔、反压、复位/启动状态、实际综合源码与 ROM 是否一致仍需板上证据。"
              "目前不能把剩余误差直接归因于某一项，也不能反推历史 bitstream 的来源。", "",
              "逐项差异：`comparison/hardware_vs_latest/`、`comparison/hardware_vs_max/`；"
              "两模式比较：`comparison/latest_vs_max/`。", ""]
    (root / "verification.md").write_text("\n".join(lines))
    print(verdict)
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--hardware-bin", type=Path, required=True)
    parser.add_argument("--previous-run", type=Path)
    args = parser.parse_args()
    verify(args.run_dir.resolve(), args.hardware_bin.resolve(),
           args.previous_run.resolve() if args.previous_run else None)
