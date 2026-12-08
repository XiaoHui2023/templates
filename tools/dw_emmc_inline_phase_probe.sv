`include "top/link_clock_interface.sv"

module dw_emmc_inline_phase_probe;
    timeunit 1fs;
    timeprecision 1fs;

    bit chip_clk, stopped, steady_low_clk;
    logic card_clk = 0;
    bit startup_chip_clk;
    wire startup_card_clk;
    wire broken_startup_clk = 1'bz;
    time half_period = 20ns;

    `PHASE_LINK_INTERFACE normal(chip_clk, card_clk);
    `PHASE_LINK_INTERFACE reversed(card_clk, chip_clk);
    `PHASE_LINK_INTERFACE direct(chip_clk, chip_clk);
    `PHASE_LINK_INTERFACE no_edges(stopped, stopped);
    `PHASE_LINK_INTERFACE no_transition(steady_low_clk, steady_low_clk);
    `PHASE_LINK_INTERFACE startup(startup_chip_clk, startup_card_clk);
    `PHASE_LINK_INTERFACE startup_reversed(startup_card_clk, startup_chip_clk);
    `PHASE_LINK_INTERFACE startup_broken(startup_chip_clk, broken_startup_clk);
    bit startup_checked;

    assign #15ns startup_card_clk = startup_chip_clk;
    always #1250ns startup_chip_clk = ~startup_chip_clk;

    initial begin
        time started;
        // The chip edge has occurred but has not yet arrived at the card tap.
        #1255ns;
        started = $time;
        startup.measure_active_clock(400000, 100);
        if (startup.measurement_complete || $time - started != time'(100ns))
            $fatal(1, "startup measurement escaped budget: complete=%b elapsed=%0d fs",
                   startup.measurement_complete, $time - started);
        #2400ns;
        fork
            startup.measure_active_clock(400000, 200000);
            startup_reversed.measure_active_clock(400000, 200000);
            startup_broken.measure_active_clock(400000, 200000);
        join
        if (!startup.measurement_complete || startup.measured_delay_fs != 15_000_000 ||
            startup_reversed.measurement_complete || startup_broken.measurement_complete)
            $fatal(1, "incorrect startup propagation or invalid startup accepted");
        startup_checked = 1;
    end

    always #(half_period) chip_clk = ~chip_clk;
    always #83333333fs steady_low_clk = ~steady_low_clk;
    always @(chip_clk) begin
        fork
            automatic logic value = chip_clk;
            #15ns card_clk = value;
        join_none
    end

    initial begin
        string problem, reversed_problem, direct_problem;
        longint delay_fs, reversed_fs, direct_fs, ignored_fs;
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

        started = $time;
        normal.measure_low_speed(6000000, ready, ignored_fs, problem);
        if (problem != "" || ignored_fs != 15_000_000 || $time != started)
            $fatal(1, "second request did not reuse the link delay");

        started = $time;
        no_transition.measure_low_speed(6000000, ready, ignored_fs, problem);
        if (problem == "" || $time - started != 10us)
            $fatal(1, "a periodic clock without a marker produced an absolute delay");
        started = $time;
        no_edges.measure_low_speed(6000000, ready, ignored_fs, problem);
        if (ignored_fs != 0 || problem == "" || $time - started != 10us)
            $fatal(1, "stopped clock did not return an observation error");
        started = $time;
        no_edges.measure_low_speed(6000000, ready, ignored_fs, problem);
        if (problem == "" || $time != started)
            $fatal(1, "failed observation was retried");
        wait (startup_checked);
        $display("INLINE_PHASE_PROBE_PASS");
        $finish;
    end
endmodule
