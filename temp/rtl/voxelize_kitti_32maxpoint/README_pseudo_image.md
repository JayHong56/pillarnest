# 两次 Verilator 仿真并导出伪图

`run_pseudo_image.py` 对同一份输入编译一次、启动两次独立的 Verilator 仿真：

1. `latest`：相同 `(voxel_x, voxel_y)` 后到的 **整个 64 通道向量**覆盖先前向量。
2. `max`：相同坐标的所有向量**逐通道取最大值**，即 `image[c,y,x] = max(values[c])`。

两次使用相同 RTL 和输入。上述差别在 Python 构建伪图时实现，不改变 PFN 计算或其内部 max-pooling。每次都独立采集自己的仿真数据。

## 运行

需要 Python 3.10+、支持 `--binary --timing` 的 Verilator、C++ 编译器和 make。导出脚本只使用 Python 标准库，无需安装 NumPy。本机已用 Verilator 5.051 实际完成两次仿真。

在当前机器上，点云和权重位于不同目录，可以这样运行：

```bash
cd /home/user/pillarnest/temp/rtl/voxelize_kitti_32maxpoint
python3 run_pseudo_image.py \
  --points /mnt/e/mmdetection3d/data/kitti/scripts/data/points_sim_bin.txt \
  --params-dir /mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware \
  --frame-id frame \
  --output-dir ./pseudo_image_runs_new
```

`--points` 接受 `$readmemb` 格式文本，每个非空行一个 128 位二进制点；不是 KITTI 原始 `.bin`。`--frame-id` 只设置结果名字，不会选择或转换输入帧。确认输入是 `000006` 时可设为 `--frame-id 000006`。

如果四个输入文件放在同一目录：

```bash
python3 run_pseudo_image.py --data-dir /path/to/data --frame-id 000006
```

目录中应有 `points_sim_bin.txt`、`pfn_weight.mem`、`pfn_bias.mem`、`bias_relu.mem`；也可用 `--weight`、`--bias`、`--bias-relu` 单独指定。

默认最长仿真时间为 10 ms，收到 PFN 的 `m_axis_pfn_flush_done` 后提前结束。用 `--timeout-ns 20000000` 调整上限，用 `--waves` 同时保存 VCD；`--jobs 4` 控制并行编译数，`--verilator /path/to/verilator` 指定可执行文件。超时、无帧结束标记、越界坐标或输出行数不一致均报错，不导出该次不完整伪图。每次实验使用新的或空的 `--output-dir`，避免混入旧结果。

Verilator 使用双态仿真，采集器的 X/Z 检测不能替代输入完整性检查。因此脚本在编译前检查点云二进制格式以及三份 ROM 各 64 行十六进制数据及位宽。

脚本根据输入文件自动计算点数，通过 `MEM_FILE_LENGTH` 参数控制读入与帧结束。RTL 默认值仍为 116000。当前 `points_sim_bin.txt` 实际有 115968 个点，运行时会自动使用 115968。

## 输出

```text
pseudo_image_runs/
  build/                         # voxelize_sim、compile.log、编译辅助文件
  latest/<frame-id>_pseudo_image/
    pseudo_image_64ch.npy
    pfn_output_1024.csv           # time_ns,voxel_x,voxel_y,data_hex
    pfn_export_done.json          # 完整帧的记录数与结束时间
    info.json                    # 布局、重复坐标计数、输入路径等
    sim.log
  max/<frame-id>_pseudo_image/
    ...                          # 第二次仿真自己的原始记录和结果
  summary.json
```

RTL 原有的调试 CSV 也保存在各自仿真目录。`pfn_output_1024.csv` 只在 `valid && ready` 时记录，反压保持的数据不会重复采样。`data_hex` 为完整 1024 位数据的 256 个十六进制字符，最右边 4 个字符对应通道 0。

NPY 与参考目录 `E:\verilog\board\lwIP\lwIP\outputs_img\000006_pseudo_image` 的格式一致：

- 文件名 `pseudo_image_64ch.npy`。
- `float32`、形状 `(64, 496, 432)`，索引 `[channel, voxel_y, voxel_x]`，不翻转坐标轴。
- 通道 `c` 来自 `m_axis_pfn_data[16*c +: 16]`，按有符号 int16 解码后除以 256。
- 无数据的像素为零；不做图片归一化。重复坐标的 max 不会把初始零当作候选值。

在有 NumPy 的环境中可直接读取：

```python
import numpy as np
latest = np.load("pseudo_image_runs/latest/frame_pseudo_image/pseudo_image_64ch.npy")
maximum = np.load("pseudo_image_runs/max/frame_pseudo_image/pseudo_image_64ch.npy")
```

## 验证

Python 测试覆盖通道及坐标顺序、有符号边界、latest/max、输入计数、无效/不完整输出，以及编译一次后调用两次仿真的流程（后者使用模拟的进程结果）：

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

`tests/pfn_export_monitor_tb.sv` 是采集器协议测试，提供两个同坐标向量，中间保持三拍反压；预期只记录两行。可在有 Verilator 的环境中运行：

```bash
verilator --binary --timing --top-module pfn_export_monitor_test \
  --Mdir /tmp/pfn_monitor_obj -o /tmp/pfn_monitor_sim \
  tests/pfn_export_monitor_tb.sv pfn_export_monitor.sv
mkdir -p /tmp/pfn_monitor_run
(cd /tmp/pfn_monitor_run && /tmp/pfn_monitor_sim +EXPORT_PFN)
```

当前真实数据结果保存在 `pseudo_image_runs/`：每次输入 115968 个点，输出 14100 个向量、14055 个唯一坐标、45 条重复坐标记录，PFN 在 1405222.500 ns 完成排空。输入文件未确认属于 `000006`，因此使用 `frame` 作为结果标签。

## 两次结果差异量化

仿真结束后运行（不需要重新仿真，也无需安装 NumPy）：

```bash
python3 compare_pseudo_images.py
```

默认读取 `pseudo_image_runs/latest/frame_pseudo_image/pseudo_image_64ch.npy` 和对应的 `max` 文件。比较其他实验可用：

```bash
python3 compare_pseudo_images.py --run-dir ./pseudo_image_runs_new --frame-id frame
# 或显式指定两份文件
python3 compare_pseudo_images.py \
  --latest /path/to/latest.npy \
  --maximum /path/to/max.npy \
  --output-dir ./comparison
```

默认报告目录为 `pseudo_image_runs/comparison/frame/`：

- `report.md`：可读报告，包含统计范围对比、最大差异位置和差异最大的坐标。
- `summary.json`：完整统计，包括 MAE、MSE、RMSE、最大绝对差、平均有符号差、相对 L2、余弦相似度、非零坐标掩码 IoU、增大/减小数量及差值直方图。
- `per_channel.csv`：每个通道的误差和变化数量。
- `changed_coordinates.csv`：全部变化坐标，按各坐标全部通道差值的 L2 降序。
- `changed_elements.csv`：每个变化通道值的 `(channel,x,y,reference,candidate,delta)`，按 channel、y、x 排序。

差值定义为 `max - latest`。分别统计全图、非零坐标的全部通道、变化坐标的全部通道、仅变化的通道值，避免把零背景稀释后的平均误差误读为局部差异。相对 L2 以 latest 的 L2 范数为分母；不把 latest 或 max 当作真值。

默认容差为零，适合这些以 1/256 为步长的定点输出；可用 `--atol`、`--rtol` 调整变化判定：`abs(delta) > atol + rtol * abs(latest)`。容差不改变 MAE/MSE/RMSE 使用的原始差值。`--top-k 20` 控制报告中的排名长度，不截断 CSV。

若输入 NPY 同目录有 `pfn_output_1024.csv`，脚本还会校验两次原始采集文件的 SHA-256 是否一致。报告中的非零坐标按 NPY 的通道值定义，不等同于包含全零向量在内的 PFN 占用坐标。

## KITTI BIN 输入及硬件结果对比

`kitti_bin_to_mem.py` 将 KITTI 的小端 float32 XYZI 数据转为 RTL 的 `{x,y,z,intensity}` 128 位字，保持全部点的顺序和浮点位模式。以 000033 为例：

```bash
python3 kitti_bin_to_mem.py \
  /mnt/e/mmdetection3d/data/kitti/training/velodyne_resorted/000033.bin \
  ./sim_inputs/000033/points_sim_bin.txt
python3 run_pseudo_image.py \
  --points ./sim_inputs/000033/points_sim_bin.txt \
  --params-dir /mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware \
  --frame-id 000033 --output-dir ./pseudo_image_runs_000033_new
```

硬件结果作为 reference，仿真作为 candidate。分别对 latest、max 执行：

```bash
for mode in latest max; do
  python3 compare_pseudo_images.py \
    --reference /mnt/e/verilog/board/lwIP/lwIP/outputs_img/000033_pseudo_image/pseudo_image_64ch.npy \
    --candidate "./pseudo_image_runs_000033_new/$mode/000033_pseudo_image/pseudo_image_64ch.npy" \
    --reference-label hardware --candidate-label "sim_$mode" \
    --output-dir "./pseudo_image_runs_000033_new/comparison/hardware_vs_$mode"
done
```

JSON 和 CSV 字段统一使用 reference/candidate；差值为 candidate - reference，相对 L2 的分母为 reference 的 L2 范数。原来的 `--latest` / `--maximum` 参数仍作为 `--reference` / `--candidate` 的别名可用。

已完成的 000033 实验保存在 `pseudo_image_runs_000033/`，总览见 `comparison/overview.md`，包含两组硬件对比和仅硬件非零的坐标列表。
