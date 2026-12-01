# 000033：LIFE_CYCLE=150 重测

本次从当前 RTL 全新编译，未复用上次二进制。顶层 `voxelize.v` 的 `LIFE_CYCLE=150` 传入坐标与哈希模块。
输入仍为 `velodyne_resorted/000033.bin` 的 109347 个点；已核验转换文本可逐位恢复原始 BIN。
硬件基准仍为 `outputs_img/000033_pseudo_image/pseudo_image_64ch.npy`，SHA-256 与上次一致。
两次仿真均采集 15301 个向量、15217 个唯一坐标、84 条重复坐标记录。原始 PFN CSV 完全一致。
PFN 排空时间：1224627.500 ns。

## 与硬件对比

差值 = 仿真 - 硬件；容差为 0。MAE/RMSE 统计两者非零坐标并集中的全部 64 通道。

| 模式 | 不一致坐标 | 不一致通道值 | MAE | RMSE | 最大绝对差 | 余弦相似度 | 掩码 IoU |
|---|---:|---:|---:|---:|---:|---:|---:|
| latest | 155 | 5140 | 0.000778247377 | 0.0174992977 | 2.73046875 | 0.999442913 | 1 |
| max | 236 | 5751 | 0.00101860564 | 0.0216024613 | 2.73046875 | 0.999151826 | 1 |

## 与上次实验比较

| 模式 | 不一致坐标：上次 → 本次 | MAE：上次 → 本次 | MAE 降幅 | RMSE：上次 → 本次 | RMSE 降幅 |
|---|---:|---:|---:|---:|---:|
| latest | 215 → 155 | 0.00113074877 → 0.000778247377 | 31.17% | 0.0240205384 → 0.0174992977 | 27.15% |
| max | 243 → 236 | 0.00120962077 → 0.00101860564 | 15.79% | 0.0250472382 → 0.0216024613 | 13.75% |

硬件非零坐标 15217，仿真非零坐标 15217；硬件有值而仿真为零的坐标 0 个，仿真额外非零坐标 0 个。
上次缺少的 5 个非零坐标已全部出现；剩余差异为已有坐标上的通道值差异。

本次 latest 与 max 在 84 个坐标、621 个通道值上不同。latest 的 MAE/RMSE 仍低于 max。

## 文件

- [hardware vs latest](hardware_vs_latest/report.md)
- [hardware vs max](hardware_vs_max/report.md)
- [latest vs max](latest_vs_max/report.md)
- [本次 latest NPY](../latest/000033_pseudo_image/pseudo_image_64ch.npy)
- [本次 max NPY](../max/000033_pseudo_image/pseudo_image_64ch.npy)
- [参数及源码、输入、权重校验值](../run_manifest.json)
- [汇总 JSON](overview.json)
