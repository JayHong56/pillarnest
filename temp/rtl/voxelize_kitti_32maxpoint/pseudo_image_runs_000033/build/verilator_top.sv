`timescale 1ns/1ps
module verilator_top;
    tb_voxelize #(
        .MEM_POINTS_FILE("/home/user/pillarnest/temp/rtl/voxelize_kitti_32maxpoint/sim_inputs/000033/points_sim_bin.txt"),
        .MEM_WEIGHT_FILE("/mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware/pfn_weight.mem"),
        .MEM_BIAS_FILE("/mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware/pfn_bias.mem"),
        .MEM_BIAS_RELU_FILE("/mnt/e/mmdetection3d/my_output_parameters/pfn_layer_fused_int_kitti_hardware/bias_relu.mem"),
        .MEM_FILE_LENGTH(109347)
    ) tb_voxelize();
    pfn_export_monitor monitor();
    real timeout_ns;
    initial begin
        if (!$value$plusargs("RUN_NS=%f", timeout_ns)) timeout_ns = 10000000;
        if ($test$plusargs("WAVES")) begin
            $dumpfile("tb_voxelize.vcd");
            $dumpvars(0, tb_voxelize);
        end
        #(timeout_ns);
        $fatal(1, "PFN frame not complete within RUN_NS");
    end
endmodule
