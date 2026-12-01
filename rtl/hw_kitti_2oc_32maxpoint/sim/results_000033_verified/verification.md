# 000033 硬件 RTL 捕获核验

本次仿真未逐值复现硬件 NPY，不能据此确认该文件由当前这份源码生成。

RTL：`/home/user/pillarnest/rtl/hw_kitti_2oc_32maxpoint`；实际编译列表和文件 SHA256 见 `manifest.json`。
参数 ROM、输入 BIN、生成的点文件、捕获逻辑和 Python 工具均记录 SHA256。

| 重复坐标处理 | 差异坐标 | 差异通道值 | MAE | RMSE | 最大绝对误差 |
|---|---:|---:|---:|---:|---:|
| latest | 155 | 5140 | 0.0007782473768 | 0.01749929774 | 2.73046875 |
| max | 236 | 5751 | 0.001018605643 | 0.02160246131 | 2.73046875 |

MAE/RMSE 统计两图非零坐标并集的全部 64 通道；差异判断使用零容差。

## 捕获与转换核验

- latest：输入 109347 点，PFN/AXI 均输出 15301 个向量，15217 个坐标，84 条重复记录。
- latest 核验结果：`{"pfns": 15301, "channel_values_checked": 979264, "packed_pfn_matches_rtl_decimal_csv": true, "npy_matches_independent_decimal_reconstruction": true, "axis_packets_match_pfn_multiset": true, "axis_npy_matches_pfn_npy": true, "axis_npy_differing_values": 0}`
- max：输入 109347 点，PFN/AXI 均输出 15301 个向量，15217 个坐标，84 条重复记录。
- max 核验结果：`{"pfns": 15301, "channel_values_checked": 979264, "packed_pfn_matches_rtl_decimal_csv": true, "npy_matches_independent_decimal_reconstruction": true, "axis_packets_match_pfn_multiset": true, "axis_npy_matches_pfn_npy": true, "axis_npy_differing_values": 0}`
- 硬件 BIN → NPY：核对 13,713,408 个值，差异 0。
- 两次仿真的原始 PFN CSV 完全相同：True。
- 与旧仿真逐项对照：`{"latest": {"previous_file": "/home/user/pillarnest/temp/rtl/voxelize_kitti_32maxpoint/pseudo_image_runs_000033_life150/latest/000033_pseudo_image/pseudo_image_64ch.npy", "npy_bytes_identical": true, "ordered_pfn_vectors_and_coordinates_identical": true}, "max": {"previous_file": "/home/user/pillarnest/temp/rtl/voxelize_kitti_32maxpoint/pseudo_image_runs_000033_life150/max/000033_pseudo_image/pseudo_image_64ch.npy", "npy_bytes_identical": true, "ordered_pfn_vectors_and_coordinates_identical": true}}`。

## 差异定位

latest 的差异坐标按输出次数分类：`{'single_output': 152, 'multiple_outputs': 3}`。
在 155 个坐标上，共有 5136 个硬件通道值从未出现在该坐标的任一仿真 PFN 输出中。仅调整 latest/max 或同坐标写入顺序不能得到这些值。

最大差异示例：`{"channel": 33, "voxel_x": 13, "voxel_y": 234, "reference": 5.3046875, "candidate": 2.57421875, "delta": -2.73046875, "all_pfn_outputs_at_coordinate": [{"pt_cnt": 32, "value": 2.57421875}]}`。

## 可得出的结论与边界

本报告通过 PFN 握手、RTL 原有十进制日志、公共双路 AXI 的八拍重建进行交叉核对。该运行中已排除捕获漏包、坐标配对、通道解包、Q8 解码、NPY 排列造成这些差异。

仿真覆盖 voxelize 核；行为源/接收端没有还原板上 DDR、DataMover、AXI-Lite 和S2MM 写入完成时序。输入间隔、反压、复位/启动状态、实际综合源码与 ROM 是否一致仍需板上证据。目前不能把剩余误差直接归因于某一项，也不能反推历史 bitstream 的来源。

逐项差异：`comparison/hardware_vs_latest/`、`comparison/hardware_vs_max/`；两模式比较：`comparison/latest_vs_max/`。
