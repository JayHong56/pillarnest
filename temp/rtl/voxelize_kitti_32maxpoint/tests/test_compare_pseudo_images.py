from array import array
import csv
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compare_pseudo_images import compare, load_npy
from run_pseudo_image import write_npy


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.latest = self.root / "latest" / "image.npy"
        self.maximum = self.root / "max" / "image.npy"
        self.latest.parent.mkdir()
        self.maximum.parent.mkdir()
        write_npy(self.latest, array("f", [1, 0, 2, 0, 3, 0, 0, 0]), (2, 2, 2))
        write_npy(self.maximum, array("f", [2, 0, 1, 0, 3, 0, 4, 0]), (2, 2, 2))

    def test_metrics_denominators_direction_and_locations(self):
        report = compare(self.latest, self.maximum, self.root / "report",
                         reference_label="hardware", candidate_label="sim_latest")
        self.assertEqual(report["reference_label"], "hardware")
        self.assertEqual(report["candidate_label"], "sim_latest")
        self.assertIn("sim_latest - hardware", (self.root / "report" / "report.md").read_text())
        total = report["scopes"]["all_elements"]
        self.assertEqual(total["changed_elements"], 3)
        self.assertEqual(total["increased_elements"], 2)
        self.assertEqual(total["decreased_elements"], 1)
        self.assertEqual(total["mae"], 0.75)
        self.assertEqual(total["mse"], 2.25)
        self.assertEqual(total["rmse"], 1.5)
        self.assertAlmostEqual(total["relative_l2_to_reference"], math.sqrt(18 / 14))
        self.assertAlmostEqual(total["cosine_similarity"], 13 / math.sqrt(420))
        active = report["scopes"]["nonzero_coordinates_all_channels"]
        self.assertEqual(active["elements"], 4)
        self.assertEqual(active["mae"], 1.5)
        changed = report["scopes"]["changed_elements_only"]
        self.assertEqual(changed["mae"], 2.0)
        self.assertEqual(report["coordinates"]["changed"], 2)
        self.assertEqual(report["coordinates"]["nonzero_mask_iou"], 1.0)
        self.assertFalse(report["candidate_ge_reference_within_tolerance"])
        self.assertEqual(report["worst_element"], {
            "channel": 1, "voxel_x": 0, "voxel_y": 1, "reference": 0.0, "candidate": 4.0, "delta": 4.0})
        self.assertEqual(sum(h["count"] for h in report["changed_abs_delta_histogram"]), 3)
        with (self.root / "report" / "changed_elements.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[-1]["channel"], "1")
        self.assertEqual(rows[-1]["voxel_y"], "1")
        self.assertEqual(json.loads((self.root / "report" / "summary.json").read_text()), report)

    def test_tolerance_changes_selection_but_not_all_grid_error(self):
        report = compare(self.latest, self.maximum, self.root / "report", atol=1)
        self.assertEqual(report["scopes"]["all_elements"]["changed_elements"], 1)
        self.assertEqual(report["scopes"]["all_elements"]["mae"], 0.75)
        self.assertEqual(report["scopes"]["changed_coordinates_all_channels"]["mae"], 2.5)
        self.assertTrue(report["candidate_ge_reference_within_tolerance"])
        report = compare(self.latest, self.maximum, self.root / "relative", rtol=0.5)
        self.assertEqual(report["scopes"]["all_elements"]["changed_elements"], 2)

    def test_zero_norms_empty_masks_and_new_nonzero_pixel(self):
        write_npy(self.latest, array("f", [0, 0]), (1, 1, 2))
        write_npy(self.maximum, array("f", [0, 0]), (1, 1, 2))
        report = compare(self.latest, self.maximum, self.root / "zero")
        self.assertEqual(report["coordinates"]["nonzero_mask_iou"], 1)
        self.assertEqual(report["coordinates"]["changed"], 0)
        self.assertIsNone(report["worst_element"])
        self.assertIsNone(report["scopes"]["all_elements"]["cosine_similarity"])
        self.assertIsNone(report["scopes"]["changed_elements_only"]["mae"])
        write_npy(self.maximum, array("f", [0, -2]), (1, 1, 2))
        report = compare(self.latest, self.maximum, self.root / "new_pixel")
        self.assertEqual(report["coordinates"]["nonzero_mask_iou"], 0)
        self.assertIsNone(report["scopes"]["all_elements"]["relative_l2_to_reference"])

    def test_shape_nan_and_truncated_payload_fail(self):
        write_npy(self.maximum, array("f", [1]), (1, 1, 1))
        with self.assertRaisesRegex(ValueError, "Shape mismatch"):
            compare(self.latest, self.maximum, self.root / "bad")
        write_npy(self.maximum, array("f", [math.nan] * 8), (2, 2, 2))
        with self.assertRaisesRegex(ValueError, "NaN/Inf"):
            compare(self.latest, self.maximum, self.root / "bad")
        self.maximum.write_bytes(self.maximum.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, "payload size"):
            load_npy(self.maximum)

    def test_big_endian_and_capture_identity(self):
        data = self.latest.read_bytes()
        payload_start = 10 + struct.unpack("<H", data[8:10])[0]
        header = data[:payload_start].replace(b"<f4", b">f4")
        payload = struct.pack(">8f", *struct.unpack("<8f", data[payload_start:]))
        self.maximum.write_bytes(header + payload)
        for path in (self.latest, self.maximum):
            (path.parent / "pfn_output_1024.csv").write_text("identical capture\n")
        report = compare(self.latest, self.maximum, self.root / "same")
        self.assertEqual(report["scopes"]["all_elements"]["mae"], 0)
        self.assertTrue(report["raw_capture_check"]["identical"])


if __name__ == "__main__":
    unittest.main()
