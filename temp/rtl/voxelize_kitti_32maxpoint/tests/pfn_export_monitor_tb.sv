`timescale 1ns/1ps
// Small protocol fixture: two accepted vectors at the same coordinate, with
// three stalled cycles between them. The monitor must produce exactly 2 rows.
module mock_voxelize;
    reg m_axis_pfn_valid = 0;
    reg m_axis_pfn_tready = 0;
    reg signed [10:0] m_axis_pfn_voxel_x = 1;
    reg signed [10:0] m_axis_pfn_voxel_y = 2;
    reg [1023:0] m_axis_pfn_data = 0;
    reg m_axis_pfn_flush_done = 0;
    reg read_done_flag = 0;
endmodule

module tb_voxelize;
    reg clk = 0;
    reg rst_n = 0;
    always #2.5 clk = ~clk;
    mock_voxelize dut();
    initial begin
        repeat (2) @(negedge clk);
        rst_n = 1;
        dut.m_axis_pfn_valid = 1;
        dut.m_axis_pfn_tready = 1;
        dut.m_axis_pfn_data[15:0] = 16'd256;
        dut.m_axis_pfn_data[1023:1008] = 16'h7fff;
        @(negedge clk);
        dut.m_axis_pfn_tready = 0;
        dut.m_axis_pfn_data[15:0] = 16'd512;
        dut.m_axis_pfn_data[1023:1008] = 16'h8000;
        repeat (3) @(negedge clk);
        dut.m_axis_pfn_tready = 1;
        @(negedge clk);
        dut.m_axis_pfn_valid = 0;
        dut.read_done_flag = 1;
        dut.m_axis_pfn_flush_done = 1;
    end
    initial begin
        #1000;
        $fatal(1, "Monitor did not terminate at flush_done");
    end
endmodule

module pfn_export_monitor_test;
    tb_voxelize tb_voxelize();
    pfn_export_monitor monitor();
endmodule
