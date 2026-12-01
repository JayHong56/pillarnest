#!/usr/bin/env python
"""Run the existing KITTI entry point with bounded loading and scatter hooks.

Python 3.6 compatible for the existing Windows pillarnest environment.
The project files are imported without modification; only this process is patched.
"""
import argparse
import hashlib
import importlib.util
import itertools
import json
import os
from pathlib import Path
import sys


def digest(path):
    h = hashlib.sha256()
    with open(str(path), "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--frames", type=int, default=10)
    parser.add_argument("--legacy", choices=("true", "false"),
                        help="Override PillarFeatureNet legacy; omit to retain the original config")
    args = parser.parse_args()
    if args.frames != 10:
        parser.error("This experiment is fixed to exactly 10 frames")
    project, output = Path(args.project).resolve(), Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    if (output / "manifest.json").exists():
        raise RuntimeError("This float export already completed; use a new output directory")
    os.chdir(str(project))
    sys.path.insert(0, str(project))
    import numpy as np
    import torch
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cudnn.deterministic = True
    torch.set_num_threads(4)
    entry = project / "2-kitti_pointpillar.py"
    spec = importlib.util.spec_from_file_location("pointpillars_original_entry", str(entry))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    expected = (project / "data/kitti/ImageSets/val.txt").read_text().split()[:10]
    state = {"records": [], "expected_frames": expected, "current": None}
    original_get_path = module.get_bin_path_from_each_data

    def get_path(batch):
        path, sample = original_get_path(batch)
        frame = Path(path).stem
        if frame != expected[len(state["records"])]:
            raise RuntimeError("Unexpected frame order: " + frame)
        state["current"] = {"frame_id": frame, "input_path": str(path), "input_sha256": digest(path)}
        return path, sample

    def scatter_hook(layer, inputs, tensor):
        current = state["current"]
        if current is None:
            raise RuntimeError("No current frame metadata")
        if tuple(tensor.shape) != (1, 64, 496, 432) or tensor.dtype != torch.float32:
            raise RuntimeError("Unexpected scatter output: {} {}".format(tensor.shape, tensor.dtype))
        values = np.ascontiguousarray(tensor.detach().cpu().numpy()[0])
        if not np.isfinite(values).all():
            raise RuntimeError("Nonfinite scatter features")
        frame_dir = output / current["frame_id"]
        frame_dir.mkdir(parents=True, exist_ok=True)
        np.save(str(frame_dir / "pseudo_image_float32.npy"), values)
        np.save(str(frame_dir / "coordinates.npy"), inputs[1].detach().cpu().numpy())
        current.update({"shape_chw": list(values.shape), "dtype": str(values.dtype),
                        "nonzero_coordinates": int(np.any(values != 0, axis=0).sum()),
                        "min": float(values.min()), "max": float(values.max()),
                        "output_sha256": digest(frame_dir / "pseudo_image_float32.npy")})
        (frame_dir / "info.json").write_text(json.dumps(current, indent=2))
        state["records"].append(dict(current))
        print("[FLOAT] {} saved; occupied={}, range=[{},{}]".format(
            current["frame_id"], current["nonzero_coordinates"], current["min"], current["max"]), flush=True)
        state["current"] = None

    original_builder = module.build_model

    def build_model(cfg, *a, **kw):
        if cfg["type"] == "VoxelNet":
            cfg["hw_pseudo_image_path"] = None
            cfg["hw_pseudo_image_root"] = None
        model = original_builder(cfg, *a, **kw)
        encoder = getattr(model, "middle_encoder", None)
        if encoder is None:
            encoder = model.pts_middle_encoder
        encoder.register_forward_hook(scatter_hook)
        state["model_type"] = type(model).__name__
        state["model_config"] = dict(cfg)
        voxel_encoder = getattr(model, "voxel_encoder", None)
        if voxel_encoder is None:
            voxel_encoder = model.pts_voxel_encoder
        state["effective_legacy"] = bool(voxel_encoder.legacy)
        if args.legacy is not None and state["effective_legacy"] != (args.legacy == "true"):
            raise RuntimeError("The requested legacy override did not take effect")
        state["scatter_module"] = type(encoder).__module__ + "." + type(encoder).__name__
        print("[MODEL] type={}, scatter={}".format(state["model_type"], state["scatter_module"]), flush=True)
        print("[MODEL] effective legacy={}".format(state["effective_legacy"]), flush=True)
        return model

    original_loader = module.build_dataloader

    class LimitedLoader:
        def __init__(self, loader):
            self.loader = loader
            self.dataset = loader.dataset

        def __iter__(self):
            return itertools.islice(iter(self.loader), 10)

        def __len__(self):
            return 10

    original_parallel = module.MMDataParallel
    module.get_bin_path_from_each_data = get_path
    module.build_model = build_model
    module.build_dataloader = lambda *a, **kw: LimitedLoader(original_loader(*a, **kw))
    module.MMDataParallel = lambda model, *a, **kw: original_parallel(model.cuda(), *a, **kw)
    module.show_result_meshlab = lambda *a, **kw: None
    sys.argv = [str(entry),
                r"configs\pointpillars\hv_pointpillars_secfpn_6x8_160e_kitti-3d-3class.py",
                r"checkpoints\hv_pointpillars_secfpn_6x8_160e_kitti-3d-3class_20200620_230421-aa0f3adb.pth",
                "--seed", "0", "--deterministic", "--cfg-options", "data.test.pts_prefix=velodyne_resorted"]
    if args.legacy is not None:
        sys.argv.append("model.voxel_encoder.legacy=" + ("True" if args.legacy == "true" else "False"))
    module.main()
    if [r["frame_id"] for r in state["records"]] != expected:
        raise RuntimeError("Did not export exactly the ten expected frames")
    state.pop("current", None)
    state.update({"entrypoint": str(entry), "entrypoint_sha256": digest(entry),
                  "torch_version": torch.__version__, "cuda_device": torch.cuda.get_device_name(0),
                  "input_prefix": "velodyne_resorted", "tf32": False, "visualization": False,
                  "legacy_override": args.legacy,
                  "checkpoint_sha256": digest(project / sys.argv[2])})
    (output / "manifest.json").write_text(json.dumps(state, indent=2, default=str))
    print("[DONE] Exactly 10 FP32 middle-encoder images exported", flush=True)


if __name__ == "__main__":
    main()
