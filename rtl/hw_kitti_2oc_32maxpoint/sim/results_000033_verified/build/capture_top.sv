`timescale 1ns/1ps
module capture_top;
    tb_hw_capture #(.POINT_COUNT(109347), .POINTS_FILE("/home/user/pillarnest/rtl/hw_kitti_2oc_32maxpoint/sim/results_000033_verified/input/points_sim_bin.txt"),
      .WEIGHT_FILE("/mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware/pfn_weight.mem"), .BIAS_FILE("/mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware/pfn_bias.mem"),
      .BIAS_RELU_FILE("/mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware/bias_relu.mem")) tb_hw_capture();
endmodule
