`include "top/link_clock_interface.sv"

module dw_emmc_inline_phase_probe;
    timeunit 1fs;
    timeprecision 1fs;

    bit chip_clk, stopped, steady_low_clk, unstable_clk;
    bit forward_card_clk = 1;
    logic card_clk = 0;
    time half_period = 20ns;

    `PHASE_LINK_INTERFACE normal(chip_clk, card_clk);
    `PHASE_LINK_INTERFACE reversed(card_clk, chip_clk);
    `PHASE_LINK_INTERFACE direct(chip_clk, chip_clk);
    `PHASE_LINK_INTERFACE no_edges(stopped, stopped);
    `PHASE_LINK_INTERFACE no_transition(steady_low_clk, steady_low_clk);
    `PHASE_LINK_INTERFACE unstable(unstable_clk, stopped);

    always #(half_period) chip_clk = ~chip_clk;
    always #83333333fs steady_low_clk = ~steady_low_clk;
    always begin
        #1ns unstable_clk = 1;
        #1ns unstable_clk = 0;
        #1ns unstable_clk = 1;
        #4ns unstable_clk = 0;
    end
    always @(chip_clk) if (forward_card_clk) begin
        fork
            automatic logic value = chip_clk;
            #15ns card_clk = value;
        join_none
    end

    initial begin
        string problem, reversed_problem, direct_problem;
        longint period_fs, delay_fs, reversed_fs, direct_fs, ignored_fs;
        event ready, reverse_ready, direct_ready;
        time started;

        #100ns;
        fork
            begin
                normal.measure_low_speed(6000000, ready, delay_fs, problem);
            end
            begin
                reversed.measure_low_speed(6000000, reverse_ready, reversed_fs, reversed_problem);
            end
            begin
                direct.measure_low_speed(6000000, direct_ready, direct_fs, direct_problem);
            end
            begin
                wait (ready.triggered);
                half_period = 83333333fs;
            end
        join
        if (problem != "" || delay_fs != 15_000_000)
            $fatal(1, "incorrect propagation: %0d %s", delay_fs, problem);
        if (reversed_problem == "" || reversed_fs != 0)
            $fatal(1, "reversed observation points were accepted");
        if (direct_problem != "" || direct_fs != 0)
            $fatal(1, "direct connection did not measure zero: %0d %s", direct_fs, direct_problem);

        forward_card_clk = 0;
        half_period = 2500ps;
        #250ns;
        normal.measure_target_period(period_fs, problem);
        if (problem != "" || period_fs != 5_000_000)
            $fatal(1, "200 MHz measurement depended on the stopped card tap: %0d %s", period_fs, problem);
        half_period = 4ns;
        #40ns;
        normal.measure_target_period(period_fs, problem);
        if (problem != "" || period_fs != 8_000_000)
            $fatal(1, "did not measure the actual 125 MHz output: %0d %s", period_fs, problem);
        unstable.measure_target_period(period_fs, problem);
        if (period_fs != 0 || problem != "target-speed chip CLK period is unstable")
            $fatal(1, "unstable target clock was not identified: %0d %s", period_fs, problem);

        started = $time;
        no_transition.measure_low_speed(6000000, ready, ignored_fs, problem);
        if (problem == "" || $time - started != 10us)
            $fatal(1, "a periodic clock without a marker produced an absolute delay");
        started = $time;
        no_edges.measure_target_period(period_fs, problem);
        if (period_fs != 0 || problem == "" || $time - started != 10us)
            $fatal(1, "stopped clock did not return an observation error");
        $display("INLINE_PHASE_PROBE_PASS");
        $finish;
    end
endmodule
