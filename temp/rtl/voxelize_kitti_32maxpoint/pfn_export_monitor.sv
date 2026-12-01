`timescale 1ns/1ps

// Simulation-only top. Enable with +EXPORT_PFN; capture accepted PFN vectors
// before the two 128-bit output lanes split them. Channel 0 is bits [15:0].
module pfn_export_monitor;
    bit enabled;
    integer output_fd;
    integer done_fd;
    integer record_count;

    initial begin
        enabled = $test$plusargs("EXPORT_PFN");
        output_fd = 0;
        record_count = 0;
        if (enabled) begin
            if ($bits(tb_voxelize.dut.m_axis_pfn_data) != 1024)
                $fatal(1, "PFN export expects 64 channels x 16 bits");
            output_fd = $fopen("pfn_output_1024.csv", "w");
            if (output_fd == 0) $fatal(1, "Cannot open pfn_output_1024.csv");
            $fwrite(output_fd, "time_ns,voxel_x,voxel_y,data_hex\n");
        end
    end

    always @(posedge tb_voxelize.clk) begin
        if (enabled && tb_voxelize.rst_n) begin
            // Sample in the active region, just as the receiving RTL does.
            if (tb_voxelize.dut.m_axis_pfn_valid &&
                tb_voxelize.dut.m_axis_pfn_tready) begin
                if ($isunknown({tb_voxelize.dut.m_axis_pfn_voxel_x,
                                tb_voxelize.dut.m_axis_pfn_voxel_y,
                                tb_voxelize.dut.m_axis_pfn_data}))
                    $fatal(1, "PFN export encountered X/Z on an accepted vector");
                $fwrite(output_fd, "%0.3f,%0d,%0d,%0256h\n", $realtime,
                        $signed(tb_voxelize.dut.m_axis_pfn_voxel_x),
                        $signed(tb_voxelize.dut.m_axis_pfn_voxel_y),
                        tb_voxelize.dut.m_axis_pfn_data);
                record_count = record_count + 1;
            end

            // PFN asserts this only after the frame and its pipeline drain.
            if (tb_voxelize.dut.m_axis_pfn_flush_done) begin
                if (!tb_voxelize.dut.read_done_flag)
                    $fatal(1, "PFN export finished before the input frame was read");
                $fclose(output_fd);
                output_fd = 0;
                done_fd = $fopen("pfn_export_done.json", "w");
                if (done_fd == 0) $fatal(1, "Cannot write PFN completion marker");
                $fwrite(done_fd,
                        "{\"complete\":true,\"records\":%0d,\"time_ns\":%0.3f}\n",
                        record_count, $realtime);
                $fclose(done_fd);
                $display("[PFN export] Frame complete: %0d vectors at %0.3f ns",
                         record_count, $realtime);
                $finish;
            end
        end
    end
endmodule
