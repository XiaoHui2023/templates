`include "top/link_clock_interface.sv"

module dw_emmc_inline_phase_probe;
    timeunit 1fs;
    timeprecision 1fs;

    bit chip_clk, stopped;
    wire card_clk;
    wire unconnected = 1'bz;

    `PHASE_LINK_INTERFACE normal(chip_clk, card_clk);
    `PHASE_LINK_INTERFACE reversed(card_clk, chip_clk);
    `PHASE_LINK_INTERFACE direct(chip_clk, chip_clk);
    `PHASE_LINK_INTERFACE missing(chip_clk, unconnected);
    `PHASE_LINK_INTERFACE no_edges(stopped, stopped);
    `PHASE_LINK_INTERFACE short_budget(chip_clk, card_clk);
    `PHASE_LINK_INTERFACE zero_budget(chip_clk, card_clk);

    assign #15ns card_clk = chip_clk;
    always #1250ns chip_clk = ~chip_clk;

    initial begin
        time started;

        // Start between matching chip and card edges to exercise period unwrapping.
        #1255ns;
        started = $time;
        short_budget.measure_active_clock(400000, 100);
        if ($time - started != time'(100ns))
            $fatal(1, "initial measurement exceeded its short budget");
        zero_budget.measure_active_clock(400000, 0);

        fork
            normal.measure_active_clock(400000, 200000);
            reversed.measure_active_clock(400000, 200000);
            direct.measure_active_clock(400000, 200000);
            missing.measure_active_clock(400000, 200000);
            no_edges.measure_active_clock(400000, 200000);
        join
        if ($time - started != time'(20100ns))
            $fatal(1, "stopped taps did not honor the bounded observation");
        if (normal.measured_delay_fs != 15_000_000 || direct.measured_delay_fs != 0)
            $fatal(1, "valid propagation was not recovered");
        started = $time;
        // Both first attempts failed. Stable signals and a longer budget may not reopen them.
        short_budget.measure_active_clock(400000, 200000);
        zero_budget.measure_active_clock(400000, 200000);
        normal.measure_active_clock(200000, 200000);
        if ($time != started || short_budget.measured_delay_fs >= 0 ||
            zero_budget.measured_delay_fs >= 0 || normal.measured_delay_fs != 15_000_000)
            $fatal(1, "repeat request remeasured or replaced the initialization result");
        if (reversed.measured_delay_fs >= 0 || missing.measured_delay_fs >= 0 ||
            no_edges.measured_delay_fs >= 0)
            $fatal(1, "invalid taps produced a usable measurement");
        $display("INLINE_PHASE_PROBE_PASS");
        $finish;
    end
endmodule
