#!/usr/bin/env python3
"""Run the same 10 resorted KITTI frames through independent latest/max RTL jobs."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

WORKSPACE = Path(__file__).resolve().parents[1]
RTL = WORKSPACE / "temp/rtl/voxelize_kitti_32maxpoint"
sys.path.insert(0, str(RTL))
from kitti_bin_to_mem import convert


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--project", type=Path, default=Path("/mnt/e/mmdetection3d"))
    args = parser.parse_args()
    root = args.output.resolve()
    frames = (args.project / "data/kitti/ImageSets/val.txt").read_text().split()[:10]
    assert len(frames) == 10
    params = args.project / "my_output_parameters/pfn_layer_fused_int_kitti_hardware"
    sources = [p for p in sorted(RTL.glob("*.v")) if p.name != "design_1.v"]
    sources += [RTL / "pfn_export_monitor.sv", RTL / "run_pseudo_image.py"]
    sources += [params / n for n in ("pfn_weight.mem", "pfn_bias.mem", "bias_relu.mem")]
    hashes = {str(p): sha(p) for p in sources}
    life = int(re.search(r"LIFE_CYCLE\s*=\s*16'd(\d+)", (RTL / "voxelize.v").read_text()).group(1))
    root.mkdir(parents=True, exist_ok=True)
    (root / "logs").mkdir(exist_ok=True)
    manifest = {"frames": frames, "life_cycle": life, "source_sha256": hashes, "runs": {}}
    prior = None
    if (root / "rtl_manifest.json").exists():
        prior = json.loads((root / "rtl_manifest.json").read_text())
        if prior["source_sha256"] != hashes or prior["frames"] != frames:
            raise RuntimeError("RTL, weights or frame list changed; use a new experiment directory")
    for frame in frames:
        if any(sha(p) != hashes[str(p)] for p in sources):
            raise RuntimeError("RTL or weights changed during the batch")
        source = args.project / "data/kitti/training/velodyne_resorted" / (frame + ".bin")
        frame_dir = root / "rtl" / frame
        summary = frame_dir / "summary.json"
        if summary.exists():
            recorded = (prior or {}).get("runs", {}).get(frame)
            if recorded is None or recorded["input"]["source_sha256"] != sha(source):
                raise RuntimeError("Cannot reuse unverified or changed frame input: " + frame)
        points = root / "inputs" / frame / "points_sim_bin.txt"
        info = convert(source, points)
        points.with_suffix(".json").write_text(json.dumps(info, indent=2) + "\n")
        if not summary.exists():
            command = [sys.executable, str(RTL / "run_pseudo_image.py"), "--points", str(points),
                       "--params-dir", str(params), "--frame-id", frame, "--output-dir", str(frame_dir)]
            print("[RTL] {}: {} points, LIFE_CYCLE={}".format(frame, info["points"], life), flush=True)
            with (root / "logs" / (frame + "_rtl.log")).open("w") as stream:
                subprocess.run(command, check=True, stdout=stream, stderr=subprocess.STDOUT)
        data = json.loads(summary.read_text())
        captures = [frame_dir / mode / (frame + "_pseudo_image") / "pfn_output_1024.csv" for mode in ("latest", "max")]
        if sha(captures[0]) != sha(captures[1]):
            raise RuntimeError("Independent PFN captures differ for " + frame)
        manifest["runs"][frame] = {"input": info, "summary": data, "captures_identical": True,
                                   "capture_sha256": sha(captures[0])}
        (root / "rtl_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print("[RTL DONE] {}: vectors={}, duplicate_records={}".format(
            frame, data["latest"]["records"], data["latest"]["duplicate_records"]), flush=True)
    assert all(sha(p) == hashes[str(p)] for p in sources)
    print("[DONE] All ten frames simulated twice; RTL and weight hashes unchanged", flush=True)


if __name__ == "__main__":
    main()
