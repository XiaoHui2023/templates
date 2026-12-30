module clock_tree_external_controls_probe;
    clk_tree_tree tree;

    initial begin
        tree = new();
        clk_tree_apply_config(tree);
        tree.set_external_control("scan", 0);
        tree.set_external_control("packed_selector", 16);
        tree.set_external_control("effective_polarity", 1);
        tree.set_external_control("div_code", 19);
        tree.build();
        if (tree.route["2"].source != tree.alternate ||
                tree.mux_scan.source != tree.root || tree.polarity.source != tree.alternate ||
                tree.peripheral._resolved_ratio != 20 || tree.peripheral.has_configuration())
            $fatal(1, "incorrect normal external routes or ratio");
        if (tree.synth_sink.source != tree.synth["clkoutr"] ||
                tree.enable_sink.source != tree.with_enable["hclken"])
            $fatal(1, "alias must resolve to the canonical node");

        tree.clear_external_controls();
        tree.set_external_control("scan", 1);
        tree.set_external_control("effective_polarity", 0);
        if (!tree.resolve_configuration() ||
                tree.route["0"].source != tree.root || tree.route["1"].source != tree.alternate ||
                tree.route["2"].source != tree.root || tree.mux_scan.source != tree.route["2"] ||
                tree.polarity.source != tree.root || tree.peripheral._resolved_ratio != 1)
            $fatal(1, "scan override must not need the normal-mode samples");

        tree.set_external_control("scan", 0);
        if (tree.resolve_configuration())
            $fatal(1, "scan exit accepted a missing selector");
        tree.set_external_control("packed_selector", 63);
        tree.set_external_control("div_code", 64);
        if (tree.resolve_configuration())
            $fatal(1, "out-of-range divider code accepted");
        tree.set_external_control("div_code", 0);
        if (!tree.resolve_configuration() || tree.peripheral._resolved_ratio != 1 ||
                tree.mux_scan.source != tree.root || tree.route["2"].source != tree.root)
            $fatal(1, "normal route was not restored");
        $display("CLOCK_TREE_EXTERNAL_CONTROLS_PASS");
        $finish;
    end
endmodule
