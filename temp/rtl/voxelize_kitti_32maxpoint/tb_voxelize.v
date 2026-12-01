`timescale 1ns / 1ps

module tb_voxelize #(
    parameter MEM_WEIGHT_FILE = "E:\\mmdetection3d\\my_output_parameters\\pfn_layer_fused_int_kitti_hardware\\pfn_weight.mem",
    parameter MEM_BIAS_FILE = "E:\\mmdetection3d\\my_output_parameters\\pfn_layer_fused_int_kitti_hardware\\pfn_bias.mem",
    parameter MEM_BIAS_RELU_FILE = "E:\\mmdetection3d\\my_output_parameters\\pfn_layer_fused_int_kitti_hardware\\bias_relu.mem",
    parameter integer MEM_FILE_LENGTH = 116000,
    parameter MEM_POINTS_FILE = "E:\\mmdetection3d\\data\\kitti\\scripts\\data\\points_sim_bin.txt"
);

    reg clk;
    reg rst_n;

    // DUT
    voxelize #(
        .MEM_WEIGHT_FILE(MEM_WEIGHT_FILE),
        .MEM_BIAS_FILE(MEM_BIAS_FILE),
        .MEM_BIAS_RELU_FILE(MEM_BIAS_RELU_FILE),
        .MEM_FILE_LENGTH(MEM_FILE_LENGTH),
        .MEM_POINTS_FILE(MEM_POINTS_FILE)
    ) dut (
        .clk_p  (clk),
        .clk_n  (~clk),
        .rst_n(rst_n)
    );

    // 100MHz clock: 10ns period
    initial begin
        clk = 1'b0;
        forever #2.5 clk = ~clk;
    end

    // reset
    initial begin
        rst_n = 1'b0;
        #100;
        rst_n = 1'b1;
    end

    // run control
    initial begin
        // 可选：波形（Icarus/部分仿真器可用）
        // $dumpfile("tb_voxelize.vcd");
        // $dumpvars(0, tb_voxelize);

        // 等待复位释放后跑一段时间
        @(posedge rst_n);
        #100000;

    end

endmodule
