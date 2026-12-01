#!/usr/bin/env python3
"""Regression check for signed coordinates, beat order and AXI handshakes."""
import argparse
import csv
import os
from pathlib import Path
import subprocess
import tempfile

FIXTURE = r"""`timescale 1ns/1ps
module probe_test;
    reg clk = 0;
    always #2.5 clk = ~clk;
    reg rst_n = 0;
    reg [127:0] data = 0;
    reg [15:0] keep = 16'hffff;
    reg valid = 0, ready = 0, last = 0;
    reg [10:0] x = 0, y = 0;
    reg meta_valid = 0, meta_ready = 0;
    wire drained;
    integer records;
    reg [1023:0] word;
    axis_capture_lane #(.LANE(0)) probe (.*);
    initial begin
        repeat (2) @(negedge clk);
        rst_n = 1;
        for (integer p = 0; p < 3; p = p + 1) begin
            case (p)
              0: begin x = 232; y = 248; end
              1: begin x = 431; y = 495; end
              2: begin x = 11'(-1); y = 11'(-2); end
            endcase
            // Ignore cycles without a metadata handshake.
            meta_valid = 1;
            meta_ready = 0;
            repeat (2) @(negedge clk);
            meta_ready = 1;
            @(negedge clk);
            meta_valid = 0;
            for (integer ch = 0; ch < 64; ch = ch + 1)
                word[ch*16 +: 16] = 16'(p*12345 + ch*997);
            for (integer b = 0; b < 8; b = b + 1) begin
                // Data is valid but must not be captured while ready is low.
                data = word[b*128 +: 128];
                last = (b == 7);
                valid = 1;
                ready = 0;
                repeat (2) @(negedge clk);
                ready = 1;
                @(negedge clk);
                // Ignored invalid beat, even though ready remains high.
                valid = 0;
                data = '1;
                last = 1;
                @(negedge clk);
            end
        end
        if (records != 3 || !drained) $fatal(1, "Probe did not drain three packets");
        $finish;
    end
    initial begin #10000; $fatal(1, "Timeout"); end
endmodule
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    sim = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="hw_axis_capture_test_") as directory:
        root = Path(directory)
        fixture = root / "probe_test.sv"
        fixture.write_text(FIXTURE)
        binary = root / "probe_test"
        command = [args.verilator, "--binary", "--timing", "--assert", "-Wno-fatal", "-j", "2",
                   "--top-module", "probe_test", "--Mdir", str(root / "obj_dir"), "-o", str(binary),
                   str(sim / "tb_hw_capture.sv"), str(fixture)]
        env = os.environ.copy()
        env["CCACHE_DISABLE"] = "1"
        for cmd in (command, [str(binary)]):
            result = subprocess.run(cmd, cwd=root, env=env, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if result.returncode:
                raise RuntimeError(result.stdout)
        with (root / "axis_lane0.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        expected_xy = [(232, 248), (431, 495), (-1, -2)]
        assert len(rows) == len(expected_xy), rows
        for packet, (row, xy) in enumerate(zip(rows, expected_xy)):
            assert (int(row["voxel_x"]), int(row["voxel_y"])) == xy, row
            expected = sum(((packet*12345 + ch*997) & 65535) << (16*ch) for ch in range(64))
            assert int(row["data_hex"], 16) == expected, packet
    print("PASS: three packets, signed/full-range coordinates, 64 channels, stalls and invalid beats")


if __name__ == "__main__":
    main()
