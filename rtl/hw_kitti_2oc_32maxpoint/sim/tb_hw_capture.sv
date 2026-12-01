`timescale 1ns/1ps

// Reassemble only public AXI output beats and their public coordinate stream.
module axis_capture_lane #(parameter integer LANE = 0) (
    input wire clk, rst_n,
    input wire [127:0] data,
    input wire [15:0] keep,
    input wire valid, ready, last,
    input wire [10:0] x, y,
    input wire meta_valid, meta_ready,
    output integer records,
    output wire drained
);
    integer metadata_x[$], metadata_y[$];
    integer coordinate_x, coordinate_y;
    reg [1023:0] packet;
    integer beat = 0;
    integer fd;
    assign drained = (beat == 0) && (metadata_x.size() == 0) && (metadata_y.size() == 0);
    initial begin
        records = 0;
        fd = $fopen($sformatf("axis_lane%0d.csv", LANE), "w");
        if (fd == 0) $fatal(1, "Cannot open AXI capture");
        $fwrite(fd, "time_ns,voxel_x,voxel_y,data_hex\n");
    end
    always @(posedge clk) begin
        if (rst_n) begin
            if (valid && ready) begin
                if (keep != 16'hffff || last != (beat == 7))
                    $fatal(1, "Lane %0d: invalid TKEEP/TLAST at beat %0d", LANE, beat);
                packet[beat*128 +: 128] = data;
                if (last) begin
                    if (metadata_x.size() == 0 || metadata_y.size() == 0)
                        $fatal(1, "Output packet has no coordinates");
                    coordinate_x = metadata_x.pop_front();
                    coordinate_y = metadata_y.pop_front();
                    $fwrite(fd, "%0.3f,%0d,%0d,%0256h\n", $realtime,
                            coordinate_x, coordinate_y, packet);
                    records = records + 1;
                    beat = 0;
                end else beat = beat + 1;
            end
            if (meta_valid && meta_ready) begin
                metadata_x.push_back(int'($signed(x)));
                metadata_y.push_back(int'($signed(y)));
            end
        end
    end
    final $fclose(fd);
endmodule

module tb_hw_capture #(
    parameter integer POINT_COUNT = 1,
    parameter POINTS_FILE = "points_sim_bin.txt",
    parameter WEIGHT_FILE = "pfn_weight.mem",
    parameter BIAS_FILE = "pfn_bias.mem",
    parameter BIAS_RELU_FILE = "bias_relu.mem"
);
    reg clk = 0;
    reg rst_n = 0;
    always #2.5 clk = ~clk;
    reg [127:0] points [0:POINT_COUNT-1];
    reg [127:0] input_data = 0;
    reg input_valid = 0, input_last = 0, start = 0;
    wire input_ready, done, cmd_valid, cmd_idle;
    wire [71:0] cmd_data;
    wire [127:0] data0, data1;
    wire [15:0] keep0, keep1;
    wire valid0, valid1, last0, last1, meta_valid0, meta_valid1;
    wire [10:0] x0, y0, x1, y1;
    localparam [22:0] FRAME_BYTES = 23'(POINT_COUNT * 16);
    integer input_count = 0, pfn_count = 0;
    integer pfn_fd, done_fd;
    integer records0, records1;
    wire drained0, drained1;
    integer input_gap = 0;
    integer stall_period = 0, stall_cycles = 0;
    integer cycle = 0;
    // Optional deterministic backpressure for investigating timing sensitivity.
    wire output_ready = (stall_period == 0) || ((cycle % stall_period) >= stall_cycles);
    always @(negedge clk) if (rst_n) cycle <= cycle + 1;

    voxelize #(
        .MEM_WEIGHT_FILE(WEIGHT_FILE), .MEM_BIAS_FILE(BIAS_FILE),
        .MEM_BIAS_RELU_FILE(BIAS_RELU_FILE)
    ) dut (
        .aclk(clk), .aresetn(rst_n), .base_addr_in(32'h10000000),
        .frame_bytes_in(FRAME_BYTES),
        .s_axis_tdata(input_data), .s_axis_tvalid(input_valid),
        .s_axis_tready(input_ready), .s_axis_tkeep(16'hffff), .s_axis_tlast(input_last),
        .m_0_axis_tdata(data0), .m_0_axis_tvalid(valid0), .m_0_axis_tkeep(keep0),
        .m_0_axis_tready(output_ready), .m_0_axis_tlast(last0),
        .m_1_axis_tdata(data1), .m_1_axis_tvalid(valid1), .m_1_axis_tkeep(keep1),
        .m_1_axis_tready(output_ready), .m_1_axis_tlast(last1),
        .m_0_axis_voxel_x(x0), .m_0_axis_voxel_y(y0),
        .m_0_axis_voxel_valid(meta_valid0), .m_0_axis_voxel_ready(1'b1),
        .m_1_axis_voxel_x(x1), .m_1_axis_voxel_y(y1),
        .m_1_axis_voxel_valid(meta_valid1), .m_1_axis_voxel_ready(1'b1),
        .start_req(start), .voxelize_done(done), .mm2s_cmd_idle(cmd_idle),
        .m_axis_cmd_tvalid(cmd_valid), .m_axis_cmd_tready(1'b1), .m_axis_cmd_tdata(cmd_data)
    );
    axis_capture_lane #(.LANE(0)) lane0 (
        .clk(clk), .rst_n(rst_n), .data(data0), .keep(keep0), .valid(valid0),
        .ready(output_ready), .last(last0), .x(x0), .y(y0),
        .meta_valid(meta_valid0), .meta_ready(1'b1), .records(records0), .drained(drained0)
    );
    axis_capture_lane #(.LANE(1)) lane1 (
        .clk(clk), .rst_n(rst_n), .data(data1), .keep(keep1), .valid(valid1),
        .ready(output_ready), .last(last1), .x(x1), .y(y1),
        .meta_valid(meta_valid1), .meta_ready(1'b1), .records(records1), .drained(drained1)
    );

    initial begin
        if ($value$plusargs("INPUT_GAP=%d", input_gap)) begin end
        if ($value$plusargs("STALL_PERIOD=%d", stall_period)) begin end
        if ($value$plusargs("STALL_CYCLES=%d", stall_cycles)) begin end
        $readmemb(POINTS_FILE, points);
        pfn_fd = $fopen("pfn_output_1024.csv", "w");
        if (pfn_fd == 0) $fatal(1, "Cannot open PFN capture");
        $fwrite(pfn_fd, "time_ns,voxel_x,voxel_y,data_hex\n");
        repeat (20) @(negedge clk);
        rst_n = 1;
        start = 1;
        @(negedge clk);
        start = 0;
        do @(posedge clk); while (!cmd_valid);
        if (cmd_data[22:0] != FRAME_BYTES) $fatal(1, "Incorrect MM2S frame length");
        @(negedge clk);
        for (integer i = 0; i < POINT_COUNT; i = i + 1) begin
            input_data = points[i];
            input_last = (i == POINT_COUNT-1);
            input_valid = 1;
            do @(posedge clk); while (!input_ready);
            @(negedge clk);
            input_valid = 0;
            repeat (input_gap) @(negedge clk);
        end
        input_last = 0;
    end

    always @(posedge clk) begin
        if (rst_n) begin
            if (input_valid && input_ready) begin
                if (input_count >= POINT_COUNT || input_data !== points[input_count])
                    $fatal(1, "Input sequence mismatch at point %0d", input_count);
                input_count = input_count + 1;
            end
            if (dut.m_axis_pfn_valid && dut.m_axis_pfn_tready) begin
                if ($isunknown({dut.m_axis_pfn_data, dut.m_axis_pfn_voxel_x, dut.m_axis_pfn_voxel_y}))
                    $fatal(1, "Unknown PFN vector");
                $fwrite(pfn_fd, "%0.3f,%0d,%0d,%0256h\n", $realtime,
                        $signed(dut.m_axis_pfn_voxel_x), $signed(dut.m_axis_pfn_voxel_y), dut.m_axis_pfn_data);
                pfn_count = pfn_count + 1;
            end
        end
    end
    initial begin
        wait (done === 1'b1);
        @(negedge clk);
        while (!drained0 || !drained1 || valid0 || valid1 || records0+records1 != pfn_count)
            @(negedge clk);
        if (input_count != POINT_COUNT) $fatal(1, "Frame completed with missing input points");
        $fclose(pfn_fd);
        done_fd = $fopen("pfn_export_done.json", "w");
        $fwrite(done_fd, "{\"complete\":true,\"records\":%0d,\"axis_records\":%0d,\"input_points\":%0d,\"time_ns\":%0.3f}\n",
                pfn_count, records0+records1, input_count, $realtime);
        $fclose(done_fd);
        $display("[capture] complete: input=%0d PFN=%0d AXI=%0d at %0.3f ns",
                 input_count, pfn_count, records0+records1, $realtime);
        $finish;
    end
    real timeout_ns;
    initial begin
        if (!$value$plusargs("RUN_NS=%f", timeout_ns)) timeout_ns = 10000000;
        if ($test$plusargs("WAVES")) begin
            $dumpfile("capture.vcd");
            $dumpvars(0, tb_hw_capture);
        end
        #(timeout_ns);
        $fatal(1, "Timeout: input=%0d PFN=%0d AXI=%0d", input_count, pfn_count, records0+records1);
    end
endmodule
