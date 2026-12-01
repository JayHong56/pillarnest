`timescale 1ns/1ps
module vcs_control;
    defparam tb_voxelize.dut.u_pointcloud_dram.MEM_FILE = "/home/user/pillarnest/temp/rtl/voxelize_kitti_32maxpoint/points_sim_bin.txt";
    defparam tb_voxelize.dut.MEM_WEIGHT_FILE = "/home/user/pillarnest/temp/rtl/voxelize_kitti_32maxpoint/pfn_weight.mem";
    defparam tb_voxelize.dut.MEM_BIAS_FILE = "/home/user/pillarnest/temp/rtl/voxelize_kitti_32maxpoint/pfn_bias.mem";
    defparam tb_voxelize.dut.MEM_BIAS_RELU_FILE = "/home/user/pillarnest/temp/rtl/voxelize_kitti_32maxpoint/bias_relu.mem";
    real run_ns;
    initial begin
        if (!$value$plusargs("RUN_NS=%f", run_ns)) run_ns = 1500000;
        if ($test$plusargs("WAVES")) begin
            $dumpfile("tb_voxelize.vcd");
            $dumpvars(0, tb_voxelize);
        end
        #(run_ns);
        $display("[VCS] Reached requested duration: %0t", $time);
        $finish;
    end
endmodule
