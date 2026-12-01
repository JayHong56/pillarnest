import ast
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "run_pseudo_image.py"
spec = importlib.util.spec_from_file_location("pseudo", SCRIPT)
pseudo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pseudo)


def capture(rows):
    text = "time_ns,voxel_x,voxel_y,data_hex\n"
    for time, x, y, features in rows:
        packed = int.from_bytes(struct.pack("<64h", *features), "little")
        text += f"{time},{x},{y},{packed:0256x}\n"
    return text


def load_npy(path):
    # Independent reader for validating the standard .npy header and payload.
    with path.open("rb") as stream:
        assert stream.read(8) == b"\x93NUMPY\x01\x00"
        length = struct.unpack("<H", stream.read(2))[0]
        header = ast.literal_eval(stream.read(length).decode("ascii"))
        assert stream.tell() % 64 == 0
        data = stream.read()
    assert header["descr"] == "<f4"
    assert header["fortran_order"] is False
    return header["shape"], data


class PseudoImageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.first = [c * 256 - 8192 for c in range(64)]
        self.last = [512 if c % 2 else -512 for c in range(64)]
        self.first[63], self.last[63] = 32767, -32768
        self.rows = [(10, 1, 0, self.first), (30, 0, 1, [-256] * 64),
                     (40, 1, 0, self.last)]
        self.csv = self.root / "pfn_output_1024.csv"
        self.csv.write_text(capture(self.rows))

    def test_latest_and_elementwise_max_signed_chw(self):
        for mode in ("latest", "max"):
            out = self.root / mode
            stats = pseudo.export_pseudo_image(self.csv, out, mode, 3, height=2, width=3)
            shape, payload = load_npy(out / "pseudo_image_64ch.npy")
            self.assertEqual(shape, (64, 2, 3))
            values = struct.unpack("<384f", payload)
            for c in range(64):
                expected = self.last[c] if mode == "latest" else max(self.first[c], self.last[c])
                self.assertEqual(values[c * 6 + 1], expected / 256)
                self.assertEqual(values[c * 6 + 3], -1.0)  # first negative value retained
                self.assertEqual(values[c * 6], 0.0)  # empty pixel
            self.assertEqual(stats["unique_coordinates"], 2)
            self.assertEqual(stats["duplicate_records"], 1)

    def test_reject_unknown_out_of_bounds_and_truncated_capture(self):
        invalid = [capture([(1, 432, 0, self.first)]),
                   capture([(1, -1, 0, self.first)]),
                   capture([(1, 0, 0, self.first)]).replace("e000", "xxxx"),
                   capture([(2, 0, 0, self.first), (1, 0, 0, self.last)])]
        for text in invalid:
            self.csv.write_text(text)
            with self.assertRaises(ValueError):
                pseudo.export_pseudo_image(self.csv, self.root / "invalid", "max", 1)
        self.assertFalse((self.root / "invalid" / "pseudo_image_64ch.npy").exists())
        self.csv.write_text(capture(self.rows))
        with self.assertRaisesRegex(ValueError, "count mismatch"):
            pseudo.export_pseudo_image(self.csv, self.root, "latest", 4)

    def test_actual_point_count_and_validation(self):
        path = self.root / "points.txt"
        path.write_text("0" * 128 + " // first\n\n" + "1" * 128 + "\n")
        self.assertEqual(pseudo.count_points(path), 2)
        path.write_text("x" * 128)
        with self.assertRaises(ValueError):
            pseudo.count_points(path)

    def test_completed_frame_without_valid_voxels_is_zero(self):
        self.csv.write_text(capture([]))
        stats = pseudo.export_pseudo_image(self.csv, self.root, "max", 0, height=1, width=1)
        shape, payload = load_npy(self.root / "pseudo_image_64ch.npy")
        self.assertEqual(shape, (64, 1, 1))
        self.assertEqual(payload, bytes(64 * 4))
        self.assertEqual(stats["records"], 0)

    def prepare_run(self):
        inputs = self.root / "input files"
        inputs.mkdir()
        (inputs / "points_sim_bin.txt").write_text("0" * 128 + "\n")
        for name in ("pfn_weight.mem", "pfn_bias.mem", "bias_relu.mem"):
            (inputs / name).write_text("0\n" * 64)
        return pseudo.parse_args(["--data-dir", str(inputs), "--frame-id", "000006",
                                  "--output-dir", str(self.root / "results")])

    def test_compile_once_then_two_separate_simulations(self):
        args = self.prepare_run()
        calls = []

        def fake_command(command, cwd, env, log_path):
            calls.append((command, cwd, env))
            if "--binary" not in command:
                (cwd / "pfn_output_1024.csv").write_text(capture(self.rows))
                (cwd / "pfn_export_done.json").write_text(json.dumps(
                    {"complete": True, "records": 3, "time_ns": 50}))

        with patch.object(pseudo, "run_command", side_effect=fake_command), contextlib.redirect_stdout(io.StringIO()):
            pseudo.run_pair(args)
        self.assertEqual(len(calls), 3)
        self.assertIn("--binary", calls[0][0])
        self.assertIn(".MEM_FILE_LENGTH(1)", (args.output_dir / "build" / "verilator_top.sv").read_text())
        self.assertEqual([c[1].parent.name for c in calls[1:]], ["latest", "max"])
        for _, cwd, _ in calls[1:]:
            shape, payload = load_npy(cwd / "pseudo_image_64ch.npy")
            self.assertEqual(shape, (64, 496, 432))
            self.assertEqual(len(payload), 64 * 496 * 432 * 4)
        with self.assertRaisesRegex(ValueError, "not empty"):
            pseudo.run_pair(args)

    def test_no_completion_marker_does_not_export_partial_frame(self):
        args = self.prepare_run()
        with patch.object(pseudo, "run_command"), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "No complete PFN frame"):
                pseudo.run_pair(args)
        self.assertFalse(list(args.output_dir.rglob("*.npy")))

    def test_rom_validation_rejects_missing_or_unknown_words(self):
        path = self.root / "weights.mem"
        for contents in ("0\n" * 63, "x\n" * 64, "10000\n" * 64):
            path.write_text(contents)
            with self.assertRaises(ValueError):
                pseudo.validate_rom(path, 16)


if __name__ == "__main__":
    unittest.main()
