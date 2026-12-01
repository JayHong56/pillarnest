# 硬件 RTL 的 PFN 捕获与硬件 NPY 比对

`run_capture.py` 使用 Verilator 编译本目录上一级的 `voxelize.v` 双输出核，
同一输入独立运行两次：第一次将同坐标的最后一个向量写入伪图；第二次逐通道取最大值。
两次运行使用相同 RTL 和激励；latest/max 是输出向量的聚合策略，不修改 DUT 内部逻辑。

每个 PFN 向量为 **1024 bit = 64 × int16**，保存成 `(64,496,432)` 的 float32 NPY。
通道 `c` 对应 `data[16*c +: 16]`，有符号数除以 256，映射到 `image[c,y,x]`。
不翻转坐标，不对 NPY 做归一化。

## 运行 000033

需要 Python 3.10+、Verilator 和 C++ 编译器，不需要 NumPy。
下面命令从仓库根目录运行。每次使用新的输出目录，脚本会拒绝覆盖已有结果。

```bash
python3 rtl/hw_kitti_2oc_32maxpoint/sim/run_capture.py \
  --points-bin /mnt/e/mmdetection3d/data/kitti/training/velodyne_resorted/000033.bin \
  --params-dir /mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware \
  --hardware /mnt/e/verilog/board/lwIP/lwIP/outputs_img/000033_pseudo_image/pseudo_image_64ch.npy \
  --output-dir rtl/hw_kitti_2oc_32maxpoint/sim/results_000033_new

python3 rtl/hw_kitti_2oc_32maxpoint/sim/verify_run.py \
  --run-dir rtl/hw_kitti_2oc_32maxpoint/sim/results_000033_new \
  --hardware-bin /mnt/e/verilog/board/lwIP/lwIP/outputs/000033_pseudo_image.bin \
  --previous-run temp/rtl/voxelize_kitti_32maxpoint/pseudo_image_runs_000033_life150
```

`--verilator /home/user/tools/verilator/bin/verilator` 可指定安装位置；默认使用 PATH。
可用 `--jobs 4`、`--timeout-ns 10000000`、`--waves` 控制构建和波形。
`--input-gap N` 在每个已接收点之后插入 N 个空周期；
`--stall-period P --stall-cycles S` 每 P 个周期对两路数据同时反压 S 个周期，要求 `0 <= S < P`。
默认输入连续发送（遵守 ready），两路接收端无反压，时钟 200 MHz。

## 捕获核验

`tb_hw_capture.sv` 只在 `valid && ready` 的上升沿握手时采样。
采样值是该边沿实际传输的数据，不等待 NBA 更新后再读取下一拍值。

- 输入按原始顺序发送所有点，保持原始 float32 位模式，并检查每次输入握手。
- PFN 内部输出保存坐标和 256 位十六进制字符表示的完整 1024-bit 向量。
- 与 RTL 已有 `pfn_layer_out.csv` 的十进制输出逐通道核对，独立重建 NPY。
- 两个公共 AXI 口分别按握手重建八拍 128-bit 数据，单独排队配对坐标。
  检查 TKEEP、TLAST、包数、坐标和向量；按包完成时间重建另一份 NPY。
- 等待 PFN 完成且两路 AXI 真正排空后结束，避免丢失末尾数据。
- 核验两路 AXI 与 PFN 的包多重集合是否一致；另行报告 AXI 完成顺序与 PFN 顺序
  聚合出的 NPY 是否一致。改变反压后，双路完成顺序可能不同，报告会显式列出差异。
- `verify_run.py` 进一步核对硬件原始 BIN → NPY、旧仿真，以及差异是否涉及重复坐标。

输出目录包含：

| 路径 | 内容 |
|---|---|
| `latest/<帧号>_pseudo_image/` | 最后值 NPY、完整 PFN/AXI 日志、`capture_audit.json` |
| `max/<帧号>_pseudo_image/` | 逐通道最大值 NPY 和对应日志 |
| `*/<帧号>_pseudo_image/axis_reconstructed/` | 仅从公共 AXI 重建的 NPY |
| `comparison/hardware_vs_latest/` | 硬件与最后值的指标、差异坐标/通道 CSV |
| `comparison/hardware_vs_max/` | 硬件与最大值的指标、差异坐标/通道 CSV |
| `comparison/latest_vs_max/` | 两种聚合方式的量化比较 |
| `manifest.json` | 编译命令、版本、实际源码列表、输入/ROM/工具 SHA256 |
| `summary.json` | 两次仿真及比较结果 |
| `verification.md`、`verification.json` | `verify_run.py` 生成的交叉核验报告 |

比较使用零容差；报告同时提供全图、非零坐标并集、差异坐标等统计范围。
已完成的本次基准结果在 `results_000033_verified/verification.md`。

## 模型范围和源码选择

硬件核源码未修改。脚本使用显式依赖列表，排除另一个也声明 `module voxelize` 的
`voxelize_1oc.v`，避免同名模块由文件顺序决定。
只复用 `temp/rtl/voxelize_kitti_32maxpoint/` 的三个 Python 格式/比较工具，
编译的 DUT Verilog 全部来自当前硬件目录。LIFE_CYCLE 保持 `voxelize.v` 中的当前值。

仿真从 `voxelize` 的 MM2S 命令与 AXI-Stream 输入/输出边界驱动，
不包含 `design_1.v`、板上 DDR、DataMover、AXI-Lite、S2MM 实际写入时序。
仿真结果能检查当前核在给定激励下是否复现保存的 NPY；历史 bitstream 的源码/ROM
来源仍须综合构建记录或板上采样证据确认。

AXI 探针的专项回归测试（坐标符号、通道顺序、反压和无效拍）：

```bash
python3 rtl/hw_kitti_2oc_32maxpoint/sim/test_axis_capture.py
```
