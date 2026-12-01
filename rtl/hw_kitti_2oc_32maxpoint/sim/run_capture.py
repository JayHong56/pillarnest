#!/usr/bin/env python3
"""Simulate this hardware RTL and audit PFN capture against AXI output and RTL CSV."""
from array import array
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
from itertools import zip_longest
import json
import os
from pathlib import Path
import subprocess
import sys

SIM = Path(__file__).resolve().parent
RTL = SIM.parent
REPO = RTL.parents[1]
UTILS = REPO / "temp/rtl/voxelize_kitti_32maxpoint"
# Explicit core dependencies: voxelize_1oc.v also declares module voxelize.
# Never let simulator file order choose between the one/two-output variants.
RTL_FILES = (
    "fixedpoint.v", "float_to_fixed.v", "hash_bucket_bram.v",
    "hash_bucket_bram_array.v", "hash_bucket_bram_array_shadow.v",
    "hash_bucket_table.v", "hash_expire_fifo_sync.v", "hash_expire_manager.v",
    "hash_function_multiplicative.v", "hash_load_monitor.v", "pfe.v",
    "pfe_lutram_cache.v", "pfn_dual_widthconv_router.v", "pfn_perpt.v",
    "pfn_width_converter.v", "voxel_coor_pipe.v", "voxel_sdp_bram.v", "voxelize.v",
)
sys.path.insert(0, str(UTILS))
# Python format/export utilities only. All compiled DUT sources are under RTL.
from kitti_bin_to_mem import convert
from run_pseudo_image import export_pseudo_image, run_command, validate_rom, verilog_string
from compare_pseudo_images import compare, load_npy


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def key(row):
    return int(row["voxel_x"]), int(row["voxel_y"]), row["data_hex"].lower()


def audit(run_dir, mode, records):
    """Three independent representations: packed PFN, built-in decimals, AXI beats."""
    shape, exported = load_npy(run_dir / "pseudo_image_64ch.npy")
    c, h, w = shape
    plane = h * w
    independent = array("f", [0.0]) * len(exported)
    seen = bytearray(plane)
    count = 0
    captured = []
    with (run_dir / "pfn_output_1024.csv").open() as a, (run_dir / "pfn_layer_out.csv").open() as b:
        for packed, decimal in zip_longest(csv.DictReader(a), csv.DictReader(b)):
            if packed is None or decimal is None:
                raise ValueError("PFN probe and RTL CSV have different record counts")
            x, y, word = key(packed)
            if (x, y) != (int(decimal["voxel_x"]), int(decimal["voxel_y"])):
                raise ValueError(f"Coordinate mismatch at record {count}")
            pixel = y * w + x
            # Parse per-channel hex strings independently of the exporter's
            # int.to_bytes/struct.unpack implementation. Recover exact Q8 bits
            # from the RTL's six-decimal-place signed output.
            for channel in range(c):
                bits = int(word[len(word)-4*(channel+1):len(word)-4*channel], 16)
                signed = bits - 65536 if bits >= 32768 else bits
                decimal_fixed = round(float(decimal[f"dim{channel}"]) * 256)
                if signed != decimal_fixed:
                    raise ValueError(f"PFN capture mismatch: record={count}, channel={channel}")
                value = decimal_fixed / 256
                index = channel * plane + pixel
                if mode == "latest" or not seen[pixel] or value > independent[index]:
                    independent[index] = value
            seen[pixel] = 1
            count += 1
            captured.append(packed)
    if count != records or independent != exported:
        raise ValueError("NPY differs from independent RTL CSV reconstruction")
    axis = []
    for lane in (0, 1):
        with (run_dir / f"axis_lane{lane}.csv").open() as stream:
            axis.extend(csv.DictReader(stream))
    if Counter(map(key, axis)) != Counter(map(key, captured)):
        raise ValueError("Output AXI vectors/coordinates differ from PFN capture")
    axis.sort(key=lambda row: float(row["time_ns"]))
    axis_dir = run_dir / "axis_reconstructed"
    axis_dir.mkdir()
    axis_csv = axis_dir / "pfn_output_1024.csv"
    with axis_csv.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["time_ns", "voxel_x", "voxel_y", "data_hex"])
        writer.writeheader()
        writer.writerows(axis)
    export_pseudo_image(axis_csv, axis_dir, mode, records)
    _, axis_image = load_npy(axis_dir / "pseudo_image_64ch.npy")
    result = {"pfns": records, "channel_values_checked": records*c,
              "packed_pfn_matches_rtl_decimal_csv": True,
              "npy_matches_independent_decimal_reconstruction": True,
              "axis_packets_match_pfn_multiset": True,
              "axis_npy_matches_pfn_npy": axis_image == exported,
              "axis_npy_differing_values": sum(a != b for a, b in zip(axis_image, exported))}
    (run_dir / "capture_audit.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--points-bin", type=Path, required=True)
    parser.add_argument("--params-dir", type=Path, required=True)
    parser.add_argument("--hardware", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--frame-id")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--timeout-ns", type=int, default=10000000)
    parser.add_argument("--input-gap", type=int, default=0)
    parser.add_argument("--stall-period", type=int, default=0)
    parser.add_argument("--stall-cycles", type=int, default=0)
    parser.add_argument("--waves", action="store_true")
    args = parser.parse_args()
    if args.jobs < 1 or args.timeout_ns < 1 or args.input_gap < 0:
        parser.error("jobs/timeout must be positive; input-gap must be nonnegative")
    if not (args.stall_period == args.stall_cycles == 0 or 0 <= args.stall_cycles < args.stall_period):
        parser.error("stall settings must be 0/0 or 0 <= cycles < period")
    output = args.output_dir.resolve()
    if output.exists() and any(output.iterdir()):
        parser.error("Use a new or empty output directory")
    points = args.points_bin.resolve()
    params = args.params_dir.resolve()
    hardware = args.hardware.resolve()
    load_npy(hardware)
    weight, bias, relu = [params / name for name in ("pfn_weight.mem", "pfn_bias.mem", "bias_relu.mem")]
    for path, bits in ((weight, 144), (bias, 32), (relu, 16)):
        validate_rom(path, bits)
    frame = args.frame_id or points.stem
    if Path(frame).name != frame or frame in ("", ".", ".."):
        parser.error("Invalid frame-id")
    output.mkdir(parents=True, exist_ok=True)
    mem = output / "input/points_sim_bin.txt"
    conversion = convert(points, mem)
    count = conversion["points"]
    if count * 16 >= 1 << 23:
        raise ValueError("Point file exceeds the 23-bit frame byte count")
    build = output / "build"
    build.mkdir()
    top = build / "capture_top.sv"
    top.write_text(f'''`timescale 1ns/1ps
module capture_top;
    tb_hw_capture #(.POINT_COUNT({count}), .POINTS_FILE({verilog_string(mem)}),
      .WEIGHT_FILE({verilog_string(weight)}), .BIAS_FILE({verilog_string(bias)}),
      .BIAS_RELU_FILE({verilog_string(relu)})) tb_hw_capture();
endmodule
''')
    sources = [RTL / name for name in RTL_FILES]
    tracked = sources + [SIM / "tb_hw_capture.sv", Path(__file__).resolve(), top,
                         points, mem, weight, bias, relu, hardware]
    tracked += [UTILS / name for name in ("kitti_bin_to_mem.py", "run_pseudo_image.py",
                                         "compare_pseudo_images.py")]
    hashes = {str(p): digest(p) for p in tracked}
    binary = build / "hw_sim"
    command = [args.verilator, "--binary", "--timing", "--assert", "-Wno-fatal", "-j", str(args.jobs),
               "--top-module", "capture_top", "--Mdir", str(build / "obj_dir"), "-o", str(binary),
               *map(str, sources), str(SIM / "tb_hw_capture.sv"), str(top)]
    if args.waves:
        command.append("--trace")
    compile_command = command.copy()
    env = os.environ.copy()
    env["CCACHE_DISABLE"] = "1"
    run_command(command, output, env, build / "compile.log")
    summaries = {}
    for mode in ("latest", "max"):
        run_dir = output / mode / f"{frame}_pseudo_image"
        run_dir.mkdir(parents=True)
        command = [str(binary), f"+RUN_NS={args.timeout_ns}", f"+INPUT_GAP={args.input_gap}",
                   f"+STALL_PERIOD={args.stall_period}", f"+STALL_CYCLES={args.stall_cycles}"]
        if args.waves:
            command.append("+WAVES")
        run_command(command, run_dir, env, run_dir / "sim.log")
        done = json.loads((run_dir / "pfn_export_done.json").read_text())
        if not done["complete"] or done["input_points"] != count or done["axis_records"] != done["records"]:
            raise ValueError("Incomplete input or output frame")
        info = export_pseudo_image(run_dir / "pfn_output_1024.csv", run_dir, mode, done["records"])
        info["simulation"] = done
        info["audit"] = audit(run_dir, mode, done["records"])
        (run_dir / "info.json").write_text(json.dumps(info, indent=2) + "\n")
        report = compare(hardware, run_dir / "pseudo_image_64ch.npy",
                         output / "comparison" / ("hardware_vs_" + mode),
                         reference_label="hardware", candidate_label="hw_rtl_" + mode)
        summaries[mode] = {"export": info, "comparison": report}
        print(f"[{mode}] PFN={done['records']}; capture audit={info['audit']}; "
              f"different coordinates={report['coordinates']['changed']}", flush=True)
    compare(output / "latest" / f"{frame}_pseudo_image/pseudo_image_64ch.npy",
            output / "max" / f"{frame}_pseudo_image/pseudo_image_64ch.npy",
            output / "comparison/latest_vs_max", reference_label="latest", candidate_label="max")
    if any(digest(p) != hashes[str(p)] for p in tracked):
        raise ValueError("Sources or input files changed during the run")
    (output / "manifest.json").write_text(json.dumps({
        "completed_utc": datetime.now(timezone.utc).isoformat(),
        "rtl_directory": str(RTL), "rtl_sources": list(map(str, sources)),
        "sha256": hashes, "conversion": conversion, "frame_id": frame,
        "compile_command": compile_command,
        "simulator_version": subprocess.check_output([args.verilator, "--version"], text=True).strip(),
        "binary_sha256": digest(binary),
        "input_gap": args.input_gap, "output_stall_period": args.stall_period,
        "output_stall_cycles": args.stall_cycles,
        "scope": "voxelize core + behavioral MM2S source/AXIS sink; no DDR/AXI-Lite/vendor IP timing model"
    }, indent=2) + "\n")
    (output / "summary.json").write_text(json.dumps(summaries, indent=2) + "\n")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
