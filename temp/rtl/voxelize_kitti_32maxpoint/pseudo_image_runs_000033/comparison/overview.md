# 000033：Verilator 仿真与硬件对比

输入：`E:\mmdetection3d\data\kitti\training\velodyne_resorted\000033.bin`，109347 个点。
转换保持点顺序及每个 float32 的位模式；已逐点回转验证与原始文件完全一致。
两次独立仿真均在 1225757.500 ns 完成 PFN 排空，各采集 15249 个向量、15212 个唯一坐标、37 条重复坐标记录；原始 PFN CSV 完全一致。

硬件基准：`E:\verilog\board\lwIP\lwIP\outputs_img\000033_pseudo_image\pseudo_image_64ch.npy`。
三个 NPY 均为 float32、(64,496,432)、有符号 int16 / 256，不进行轴翻转或归一化。
以下 MAE/RMSE 统计非零坐标并集的全部 64 通道；差值 = 仿真 - 硬件，容差为 0。

| 仿真模式 | 不一致坐标 | 不一致通道值 | MAE | RMSE | 最大绝对差 | 相对 L2 | 余弦相似度 |
|---|---:|---:|---:|---:|---:|---:|---:|
| latest | 215 | 6278 | 0.00113074877 | 0.0240205384 | 5.3046875 | 0.0458322917 | 0.998950567 |
| max | 243 | 6508 | 0.00120962077 | 0.0250472382 | 5.3046875 | 0.0477912821 | 0.99885932 |

在本帧和当前权重下，latest 的 MAE、RMSE 及不一致坐标数均少于 max。
硬件有 15217 个非零坐标，两份仿真均有 15212 个；仿真非零坐标是硬件非零坐标的子集，掩码 IoU 为 0.999671420。

## 硬件有值、两份仿真为零的坐标

| x | y | 硬件非零通道数 | 硬件最大通道值 |
|---:|---:|---:|---:|
| 93 | 178 | 32 | 2.34375 |
| 13 | 234 | 50 | 5.3046875 |
| 49 | 292 | 31 | 1.5625 |
| 355 | 339 | 37 | 2.015625 |
| 194 | 456 | 29 | 0.94140625 |

两份仿真的最大绝对误差均位于 `(x=13,y=234,channel=33)`：硬件 5.3046875，仿真 0。
latest 与 max 自身仅在 37 个坐标、280 个通道值上不同；与硬件的差异更多，因此不能仅用重复坐标合并方式解释全部差异。
本次沿用 `pfn_layer_fused_int_kitti_hardware` 目录下的三份权重文件；硬件导出 info.txt 未记录构建版本和权重校验值，本报告未判断其他差异的根因。

## 详细数据

- [hardware vs latest](hardware_vs_latest/report.md)
- [hardware vs max](hardware_vs_max/report.md)
- [latest vs max](latest_vs_max/report.md)
- [缺失非零坐标 CSV](hardware_only_coordinates.csv)
- [完整汇总 JSON](overview.json)

各子目录保留逐通道、逐坐标和逐变化值 CSV。JSON/CSV 中 reference 为硬件、candidate 为对应仿真（latest_vs_max 子目录则分别为 latest 和 max）。
