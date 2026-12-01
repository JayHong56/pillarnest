#!/usr/bin/env bash
# Run tb_voxelize without modifying the RTL or its Windows-path defaults.
set -euo pipefail
RTL_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
usage() {
    cat <<'HELP'
Usage: ./run_vcs.sh [--compile-only] [simv arguments...]
Environment:
  DATA_DIR       Directory containing points_sim_bin.txt, pfn_weight.mem,
                 pfn_bias.mem and bias_relu.mem (default: script directory)
  POINTS_FILE    Override point-cloud file
  WEIGHT_FILE    Override weight file
  BIAS_FILE      Override bias file
  BIAS_RELU_FILE Override ReLU bias file
  RUN_NS         Simulation duration in ns (default: 1500000)
  POINT_COUNT    Override input frame length (default: RTL parameter)
  EXPORT_PFN     1 to capture 1024-bit PFN vectors and stop at frame completion;
                 RUN_NS becomes a timeout (default: 0)
  WAVES          1 to write tb_voxelize.vcd (default: 0)
  BUILD_DIR      Build/log/output directory (default: script directory/vcs_build)
  VCS            VCS executable (default: vcs)
Example:
  DATA_DIR=/path/to/data RUN_NS=1500000 WAVES=1 ./run_vcs.sh
HELP
}
compile_only=0
case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    --compile-only) compile_only=1; shift ;;
esac
RUN_NS=${RUN_NS:-1500000}
WAVES=${WAVES:-0}
EXPORT_PFN=${EXPORT_PFN:-0}
POINT_COUNT=${POINT_COUNT:-}
[[ "$RUN_NS" =~ ^[1-9][0-9]*$ ]] || { echo 'RUN_NS must be a positive integer' >&2; exit 2; }
[[ "$WAVES" =~ ^[01]$ ]] || { echo 'WAVES must be 0 or 1' >&2; exit 2; }
[[ "$EXPORT_PFN" =~ ^[01]$ ]] || { echo 'EXPORT_PFN must be 0 or 1' >&2; exit 2; }
[[ -z "$POINT_COUNT" || "$POINT_COUNT" =~ ^[1-9][0-9]*$ ]] || { echo 'POINT_COUNT must be a positive integer' >&2; exit 2; }
VCS=${VCS:-vcs}
command -v "$VCS" >/dev/null || { echo "VCS not found: $VCS" >&2; exit 127; }
DATA_DIR=${DATA_DIR:-$RTL_DIR}
inputs=("${POINTS_FILE:-$DATA_DIR/points_sim_bin.txt}" "${WEIGHT_FILE:-$DATA_DIR/pfn_weight.mem}" "${BIAS_FILE:-$DATA_DIR/pfn_bias.mem}" "${BIAS_RELU_FILE:-$DATA_DIR/bias_relu.mem}")
if (( ! compile_only )); then
    for input in "${inputs[@]}"; do
        [[ -r "$input" ]] || { echo "Missing input: $input (set DATA_DIR or the corresponding *_FILE variable)" >&2; exit 2; }
    done
fi
BUILD_DIR=${BUILD_DIR:-$RTL_DIR/vcs_build}
mkdir -p -- "$BUILD_DIR"
BUILD_DIR=$(cd -- "$BUILD_DIR" && pwd)
# Resolve paths before changing directory. Escape Verilog string metacharacters.
python3 - "$BUILD_DIR/vcs_control.sv" "$POINT_COUNT" "${inputs[@]}" <<'PY'
import os
import sys
def verilog_string(path):
    path = os.path.abspath(path)
    if any(c in path for c in '\n\r\0'):
        raise ValueError('Input filenames cannot contain control characters')
    return '"' + path.replace('\\', '\\\\').replace('"', '\\"') + '"'
paths = [verilog_string(p) for p in sys.argv[3:]]
with open(sys.argv[1], 'w') as f:
    f.write('''`timescale 1ns/1ps
module vcs_control;
''')
    if sys.argv[2]:
        f.write('    defparam tb_voxelize.dut.MEM_FILE_LENGTH = %s;\n' % sys.argv[2])
    f.write('''
    defparam tb_voxelize.dut.u_pointcloud_dram.MEM_FILE = %s;
    defparam tb_voxelize.dut.MEM_WEIGHT_FILE = %s;
    defparam tb_voxelize.dut.MEM_BIAS_FILE = %s;
    defparam tb_voxelize.dut.MEM_BIAS_RELU_FILE = %s;
    real run_ns;
    initial begin
        if (!$value$plusargs("RUN_NS=%%f", run_ns)) run_ns = 1500000;
        if ($test$plusargs("WAVES")) begin
            $dumpfile("tb_voxelize.vcd");
            $dumpvars(0, tb_voxelize);
        end
        #(run_ns);
        if ($test$plusargs("EXPORT_PFN"))
            $fatal(1, "PFN frame not complete within RUN_NS; increase the timeout or inspect RTL");
        $display("[VCS] Reached requested duration: %%0t", $time);
        $finish;
    end
endmodule
''' % tuple(paths))
PY
sources=()
for source in "$RTL_DIR"/*.v; do
    # Vivado block design is unrelated to this standalone testbench.
    [[ "${source##*/}" == design_1.v ]] && continue
    sources+=("$source")
done
cd -- "$BUILD_DIR"
"$VCS" -full64 -sverilog -timescale=1ns/1ps -debug_access+all \
    +incdir+"$RTL_DIR" -top tb_voxelize -top vcs_control -top pfn_export_monitor \
    "${sources[@]}" "$BUILD_DIR/vcs_control.sv" "$RTL_DIR/pfn_export_monitor.sv" \
    -Mdir="$BUILD_DIR/csrc" -o "$BUILD_DIR/simv" -l "$BUILD_DIR/compile.log"
if (( compile_only )); then
    echo "Compiled: $BUILD_DIR/simv"
    exit 0
fi
args=("+RUN_NS=$RUN_NS")
[[ "$WAVES" == 1 ]] && args+=(+WAVES)
[[ "$EXPORT_PFN" == 1 ]] && args+=(+EXPORT_PFN)
"$BUILD_DIR/simv" -l "$BUILD_DIR/sim.log" "${args[@]}" "$@"
