#!/usr/bin/env python3
"""Use Verilator to simulate twice and scatter PFN output as latest/max NPY.

Only Python's standard library is required. The output is directly readable by
numpy.load: (64, 496, 432), CHW, signed int16 / 256, matching lwIP's export.
"""
from __future__ import annotations

import argparse
from array import array
import csv
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

RTL_DIR = Path(__file__).resolve().parent
CHANNELS = 64
HEX_VECTOR = re.compile(r"[0-9a-fA-F]{256}\Z")


def positive_int(text: str) -> int:
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


def count_points(path: Path) -> int:
    """Accept one 128-bit binary word per line, as consumed by $readmemb."""
    count = 0
    with path.open(encoding="ascii") as stream:
        for line_number, line in enumerate(stream, 1):
            word = line.partition("//")[0].strip()
            if not word:
                continue
            if len(word) != 128 or set(word) - {"0", "1"}:
                raise ValueError(f"{path}:{line_number}: expected one 128-bit binary word")
            count += 1
    # The current DUT's DRAM address and end-of-frame comparison are 23 bits.
    if not 0 < count < (1 << 23):
        raise ValueError(f"Input must have 1..{(1 << 23) - 1} points, got {count}")
    return count


def write_npy(path: Path, values: array, shape: tuple[int, ...]) -> None:
    """Write a NumPy v1.0 little-endian float32 array without needing NumPy."""
    if values.typecode != "f" or values.itemsize != 4 or len(values) != math.prod(shape):
        raise ValueError("Expected a float32 array matching shape")
    header = repr({"descr": "<f4", "fortran_order": False, "shape": shape}).encode("ascii")
    header += b" " * ((-(10 + len(header) + 1)) % 64) + b"\n"
    temporary = path.with_suffix(".npy.tmp")
    if sys.byteorder != "little":
        values.byteswap()
    try:
        with temporary.open("wb") as stream:
            stream.write(b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header)
            values.tofile(stream)
        temporary.replace(path)
    finally:
        if sys.byteorder != "little":
            values.byteswap()


def export_pseudo_image(csv_path: Path, output_dir: Path, mode: str,
                        expected_records: int, height: int = 496,
                        width: int = 432) -> dict:
    if mode not in ("latest", "max"):
        raise ValueError(f"Unknown reduction: {mode}")
    if height <= 0 or width <= 0:
        raise ValueError("Grid dimensions must be positive")
    plane = height * width
    image = array("f", [0.0]) * (CHANNELS * plane)
    seen = bytearray(plane)
    records = duplicates = 0
    previous_time = -1.0
    with csv_path.open(newline="", encoding="ascii") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["time_ns", "voxel_x", "voxel_y", "data_hex"]:
            raise ValueError(f"{csv_path}: unexpected PFN capture header")
        for row in reader:
            try:
                timestamp = float(row["time_ns"])
                x, y = int(row["voxel_x"]), int(row["voxel_y"])
                packed = row["data_hex"]
                if None in row or not isinstance(packed, str) or not HEX_VECTOR.fullmatch(packed):
                    raise ValueError("vector must contain exactly 256 hex digits, with no X/Z")
                if not math.isfinite(timestamp) or timestamp < previous_time:
                    raise ValueError("capture times must be finite, nonnegative and ordered")
                if timestamp < 0 or not (0 <= x < width and 0 <= y < height):
                    raise ValueError(f"invalid time/coordinate: t={timestamp}, x={x}, y={y}")
                # A %h dump writes MSB first; reversing to little-endian bytes
                # puts data[15:0] first, i.e. channel 0, as in the lwIP binary.
                features = struct.unpack("<64h", int(packed, 16).to_bytes(128, "little"))
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{csv_path}:{reader.line_num}: {exc}") from exc
            pixel = y * width + x
            is_duplicate = bool(seen[pixel])
            duplicates += is_duplicate
            for channel, raw_value in enumerate(features):
                offset = channel * plane + pixel
                value = raw_value / 256.0
                # First observation is assigned even if negative; an empty
                # zero pixel must not bias the signed per-channel maximum.
                if mode == "latest" or not is_duplicate or value > image[offset]:
                    image[offset] = value
            seen[pixel] = 1
            records += 1
            previous_time = timestamp
    if records != expected_records:
        raise ValueError(f"PFN record count mismatch: capture={records}, marker={expected_records}")
    output_dir.mkdir(parents=True, exist_ok=True)
    write_npy(output_dir / "pseudo_image_64ch.npy", image, (CHANNELS, height, width))
    return {
        "reduction": mode,
        "shape_chw": [CHANNELS, height, width],
        "dtype": "float32",
        "dequantization": "signed int16 / 256",
        "channel_order": "channel c = data[16*c +: 16]",
        "coordinate_mapping": "image[c, voxel_y, voxel_x]; no axis flip",
        "records": records,
        "unique_coordinates": records - duplicates,
        "duplicate_records": duplicates,
        "value_min": min(image),
        "value_max": max(image),
    }


def run_command(command: list[str], cwd: Path, env: dict, log_path: Path) -> None:
    print(f"[RUN] {command[0]}; log={log_path}", flush=True)
    # No shell: paths and arguments containing spaces remain intact.
    with log_path.open("w") as log:
        result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        tail = "\n".join(log_path.read_text(errors="replace").splitlines()[-25:])
        raise RuntimeError(f"{command[0]} exited with {result.returncode}; see {log_path}\n{tail}")


def verilog_string(path: Path) -> str:
    text = str(path)
    if any(c in text for c in "\n\r\0"):
        raise ValueError("Input filenames cannot contain control characters")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def validate_rom(path: Path, bits: int) -> None:
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(encoding="ascii"), flags=re.S)
    words = text.split()
    if len(words) != CHANNELS or any(not re.fullmatch(r"[0-9a-fA-F]+", w)
                                    or len(w) > bits // 4 for w in words):
        raise ValueError(f"{path}: expected 64 hexadecimal words of at most {bits} bits")


def build_verilator(args: argparse.Namespace, inputs: dict, point_count: int,
                    build_dir: Path, env: dict) -> Path:
    build_dir.mkdir(parents=True)
    top = build_dir / "verilator_top.sv"
    top.write_text(f'''`timescale 1ns/1ps
module verilator_top;
    tb_voxelize #(
        .MEM_POINTS_FILE({verilog_string(inputs["POINTS_FILE"])}),
        .MEM_WEIGHT_FILE({verilog_string(inputs["WEIGHT_FILE"])}),
        .MEM_BIAS_FILE({verilog_string(inputs["BIAS_FILE"])}),
        .MEM_BIAS_RELU_FILE({verilog_string(inputs["BIAS_RELU_FILE"])}),
        .MEM_FILE_LENGTH({point_count})
    ) tb_voxelize();
    pfn_export_monitor monitor();
    real timeout_ns;
    initial begin
        if (!$value$plusargs("RUN_NS=%f", timeout_ns)) timeout_ns = 10000000;
        if ($test$plusargs("WAVES")) begin
            $dumpfile("tb_voxelize.vcd");
            $dumpvars(0, tb_voxelize);
        end
        #(timeout_ns);
        $fatal(1, "PFN frame not complete within RUN_NS");
    end
endmodule
''', encoding="utf-8")
    binary = build_dir / "voxelize_sim"
    sources = [str(p) for p in sorted(RTL_DIR.glob("*.v")) if p.name != "design_1.v"]
    command = [args.verilator, "--binary", "--timing", "--assert", "-Wno-fatal",
               "--top-module", "verilator_top", "--Mdir", str(build_dir / "obj_dir"),
               "-j", str(args.jobs), "-o", str(binary), "-I" + str(RTL_DIR),
               *sources, str(RTL_DIR / "pfn_export_monitor.sv"), str(top)]
    if args.waves:
        command.append("--trace")
    # Keep build tooling's temporary files inside this experiment directory.
    env["CCACHE_DISABLE"] = "1"
    (build_dir / "build_command.json").write_text(json.dumps(command, indent=2) + "\n")
    run_command(command, RTL_DIR, env, build_dir / "compile.log")
    return binary


def run_pair(args: argparse.Namespace) -> None:
    points = (args.points or args.data_dir / "points_sim_bin.txt").resolve()
    params_dir = (args.params_dir or args.data_dir).resolve()
    inputs = {
        "POINTS_FILE": points,
        "WEIGHT_FILE": (args.weight or params_dir / "pfn_weight.mem").resolve(),
        "BIAS_FILE": (args.bias or params_dir / "pfn_bias.mem").resolve(),
        "BIAS_RELU_FILE": (args.bias_relu or params_dir / "bias_relu.mem").resolve(),
    }
    for name, path in inputs.items():
        if not path.is_file():
            raise ValueError(f"Missing {name}: {path}")
    point_count = count_points(points)
    for name, bits in (("WEIGHT_FILE", 144), ("BIAS_FILE", 32), ("BIAS_RELU_FILE", 16)):
        validate_rom(inputs[name], bits)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.frame_id):
        raise ValueError("frame-id must contain only letters, digits, '_' or '-'")
    output_root = args.output_dir.resolve()
    # A fresh directory prevents mixing stale completion markers/NPY files with
    # an interrupted rerun. Select a new output directory for each experiment.
    if output_root.exists() and any(output_root.iterdir()):
        raise ValueError(f"Output directory is not empty: {output_root}; choose a new --output-dir")
    output_root.mkdir(parents=True, exist_ok=True)
    build_dir = output_root / "build"
    env = os.environ.copy()
    print(f"[INPUT] {points}: {point_count} points", flush=True)
    binary = build_verilator(args, inputs, point_count, build_dir, env)
    results = {}
    # Two independent simulator processes, in the order requested.
    for mode in ("latest", "max"):
        run_dir = output_root / mode / f"{args.frame_id}_pseudo_image"
        run_dir.mkdir(parents=True)
        command = [str(binary), "+EXPORT_PFN", f"+RUN_NS={args.timeout_ns}"]
        if args.waves:
            command.append("+WAVES")
        run_command(command, run_dir, env, run_dir / "sim.log")
        done_path = run_dir / "pfn_export_done.json"
        if not done_path.is_file():
            raise ValueError(f"No complete PFN frame in {run_dir}; inspect sim.log")
        done = json.loads(done_path.read_text(encoding="utf-8"))
        if done.get("complete") is not True or type(done.get("records")) is not int:
            raise ValueError(f"Invalid completion marker: {done_path}")
        info = export_pseudo_image(run_dir / "pfn_output_1024.csv", run_dir,
                                   mode, done["records"])
        info.update(frame_id=args.frame_id, simulator="verilator", input_files={k: str(v) for k, v in inputs.items()},
                    input_points=point_count, simulation=done)
        (run_dir / "info.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        results[mode] = info
        print(f"[{mode}] {run_dir / 'pseudo_image_64ch.npy'}; "
              f"{info['records']} vectors, {info['duplicate_records']} repeated coordinates", flush=True)
    (output_root / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("DATA_DIR", RTL_DIR)),
                        help="directory with points_sim_bin.txt and the three .mem files")
    parser.add_argument("--points", type=Path, default=os.environ.get("POINTS_FILE"),
                        help="one 128-bit binary point per line ($readmemb format)")
    parser.add_argument("--params-dir", type=Path, help="directory containing the three .mem files")
    parser.add_argument("--weight", type=Path, default=os.environ.get("WEIGHT_FILE"))
    parser.add_argument("--bias", type=Path, default=os.environ.get("BIAS_FILE"))
    parser.add_argument("--bias-relu", type=Path, default=os.environ.get("BIAS_RELU_FILE"))
    parser.add_argument("--frame-id", default="frame", help="output label, e.g. 000006; does not select input")
    parser.add_argument("--output-dir", type=Path, default=RTL_DIR / "pseudo_image_runs",
                        help="new or empty directory for build and both simulations")
    parser.add_argument("--timeout-ns", type=positive_int, default=10_000_000,
                        help="maximum simulation time; stops earlier when PFN drains (default: 10 ms)")
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    parser.add_argument("--jobs", type=positive_int, default=min(4, os.cpu_count() or 1),
                        help="parallel compiler jobs (default: up to 4)")
    parser.add_argument("--waves", action="store_true", help="save VCD in each simulation directory")
    return parser.parse_args(argv)


def main() -> int:
    try:
        run_pair(parse_args())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
