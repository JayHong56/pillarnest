from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kitti_bin_to_mem import convert


class KittiConversionTests(unittest.TestCase):
    def test_word_order_bit_patterns_and_point_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "points.bin", Path(tmp) / "points.txt"
            source.write_bytes(struct.pack("<8I", 0x3f800000, 0x80000000, 0xbf800000, 0x3f000000,
                                           0x40000000, 0, 0xc0000000, 0x3e800000))
            info = convert(source, target)
            lines = target.read_text().splitlines()
            self.assertEqual(info["points"], 2)
            self.assertEqual(f"{int(lines[0], 2):032x}", "3f80000080000000bf8000003f000000")
            self.assertEqual(f"{int(lines[1], 2):032x}", "4000000000000000c00000003e800000")

    def test_incomplete_record_and_nonfinite_data_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "points.bin", Path(tmp) / "points.txt"
            for raw in (b"123", struct.pack("<4I", 0x7f800000, 0, 0, 0)):
                source.write_bytes(raw)
                with self.assertRaises(ValueError):
                    convert(source, target)
                self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
