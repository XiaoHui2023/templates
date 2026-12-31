class clock_tree_probe_register extends uvm_reg;
    function new(string name);
        super.new(name, 32, UVM_NO_COVERAGE);
    endfunction
endclass

class clock_tree_probe_io extends clk_tree_config_reg_core;
    clk_tree_reg divider;
    clk_tree_reg selector;
    int div_code = 0;
    int sel_code = 0;
    int divider_writes = 0;
    int selector_writes = 0;
    int pll_regs[int];
    int pll_writes = 0;
    clk_tree_reg delayed_lock;
    clk_tree_reg start_lock_on_write;
    clk_tree_reg reference_checked_on_write;
    int required_selector_code;
    time lock_ready;
    bit lock_started;
    bit lock_seen;
    int unlocked_polls;
    bit check_write_time;
    time write_tick;
    clk_tree_reg forbidden_lock_read;

    function new(clk_tree_core_tools tools_h, clk_tree_reg divider, clk_tree_reg selector);
        super.new(tools_h);
        this.divider = divider;
        this.selector = selector;
    endfunction

    virtual task read_reg(input clk_tree_reg field_h, output int value);
        if (field_h == forbidden_lock_read)
            $fatal(1, "PLL programming read the readiness field");
        if (field_h == divider) value = div_code;
        else if (field_h == selector) value = sel_code;
        else if (field_h == delayed_lock) begin
            value = int'(lock_started && $time >= lock_ready);
            if (value == 1) lock_seen = 1;
            else if (lock_started) unlocked_polls++;
        end else if (pll_regs.exists(field_h.field.get_inst_id())) value = pll_regs[field_h.field.get_inst_id()];
        else $fatal(1, "unexpected read");
    endtask

    virtual task write_reg(input clk_tree_reg field_h, input int value);
        if (check_write_time && clk_tree_time_domain::now_ticks() != write_tick)
            $fatal(1, "PLL programming advanced simulation time before writing");
        if (field_h == divider) begin
            if (delayed_lock != null && !lock_seen)
                $fatal(1, "dependent divider written before PLL lock was observed");
            divider_writes++;
            div_code = value;
        end else if (field_h == selector) begin
            selector_writes++;
            sel_code = value;
        end else if (pll_regs.exists(field_h.field.get_inst_id())) begin
            if (field_h == reference_checked_on_write && sel_code != required_selector_code)
                $fatal(1, "PLL written before its reference selector was configured");
            pll_writes++;
            pll_regs[field_h.field.get_inst_id()] = value;
            if (field_h == start_lock_on_write) begin
                lock_started = 1;
                lock_ready = $time + 7us;
            end
        end else $fatal(1, "unexpected write");
    endtask

    virtual task write_regs(input clk_tree_reg fields[$], input int values[$]);
        foreach (fields[i]) write_reg(fields[i], values[i]);
    endtask

    function void bind_pll(clk_tree_reg field_h, string name, int width, int reset_value, bit use_ral_width = 0);
        clock_tree_probe_register parent_h;
        field_h.field = new(name);
        parent_h = new(name);
        field_h.field.configure(parent_h, width, 0, "RW", 0, reset_value, 1, 1, 0);
        field_h.width = use_ral_width ? 0 : width;
        pll_regs[field_h.field.get_inst_id()] = reset_value;
    endfunction

    function int pll_value(clk_tree_reg field_h);
        return pll_regs[field_h.field.get_inst_id()];
    endfunction
endclass

class clock_tree_plan_rejection extends uvm_report_catcher;
    int caught;
    string message;
    bit prefix_match;

    function new(string message, bit prefix_match = 0);
        super.new();
        this.message = message;
        this.prefix_match = prefix_match;
    endfunction

    virtual function action_e catch();
        string actual;
        actual = get_message();
        if (get_severity() == UVM_FATAL && get_id() == "CLK_TREE"
                && (actual == message || (prefix_match && actual.substr(0, message.len() - 1) == message))) begin
            caught++;
            return CAUGHT;
        end
        return THROW;
    endfunction
endclass

class clock_tree_shared_gate_io extends clk_tree_config_reg_core;
    clk_tree_reg control;
    int open_code;
    int code;
    int codes[$];
    int consumers;
    bit input_ready;

    function new(clk_tree_core_tools tools_h);
        super.new(tools_h);
    endfunction

    virtual task read_reg(input clk_tree_reg field_h, output int value);
        if (field_h.field != control.field) $fatal(1, "unexpected shared field read");
        value = code;
    endtask

    virtual task write_reg(input clk_tree_reg field_h, input int value);
        if (field_h.field != control.field || !input_ready)
            $fatal(1, "shared write lacked the independent input");
        if (value != open_code && consumers != 2)
            $fatal(1, "shared field closed before both consumers completed");
        code = value;
        codes.push_back(value);
    endtask
endclass

class clock_tree_shared_gate_source extends clk_tree_node_base;
    virtual task acquire_requirement(input clk_tree_config_context context_h, input clk_tree_config_lease lease_h);
        clock_tree_shared_gate_io io;
        if (!$cast(io, context_h.io)) $fatal(1, "incorrect shared gate IO");
        io.input_ready = 1;
    endtask

    virtual task release_requirement(input clk_tree_config_context context_h, input clk_tree_config_lease lease_h);
        clock_tree_shared_gate_io io;
        if (!$cast(io, context_h.io)) $fatal(1, "incorrect shared gate IO");
        io.input_ready = 0;
    endtask
endclass

class clock_tree_shared_gate_user extends clk_tree_node_base;
    virtual function bit has_configuration(); return 1; endfunction
    virtual function bit is_observable(); return 1; endfunction

    virtual function void plan_configuration(clk_tree_config_context context_h, clk_tree_config_action target);
        require_source(context_h, target);
    endfunction

    virtual task execute_configuration(input clk_tree_config_context context_h, input int token);
        clock_tree_shared_gate_io io;
        if (!$cast(io, context_h.io)) $fatal(1, "incorrect shared gate IO");
        if (!io.input_ready || io.code != io.open_code)
            $fatal(1, "consumer ran without its shared clock");
        io.consumers++;
    endtask
endclass

module clock_tree_plugins_probe;
    clk_tree_tree tree;
    fixture_ral regmodel;
    clk_tree_core_tools tools_h;
    clock_tree_probe_io probe_io;
    longint expected[4] = '{24_000_000, 30_000_000, 48_000_000, 48_000_000};

    initial begin
        tree = new();
        clk_tree_apply_config(tree);
        regmodel = new();
        tree.prog_div.ratio = 20;
        tree.prog_div.unfix_ratio = 0;
        tree.prog_pick["0"].unfix_sel = 0;
        tree.prog_pick["1"].unfix_sel = 0;
        tree.prog_pick["2"].unfix_sel = 0;
        tree.build(regmodel);
        if (tree.dual["left"]._resolved_freq != 480_000_000
                || tree.dual["right"]._resolved_freq != 240_000_000
                || tree.watch.source != tree.dual["right"])
            $fatal(1, "two PLL outputs were not independent");
        for (int code = 0; code < 64; code++) begin
            foreach (tree.pick[lane]) tree.pick[lane].sel = code;
            if (!tree.randomize()) $fatal(1, "selector randomize failed for %0d", code);
            if (tree.pick["0"]._resolved_freq != expected[code % 4]
                    || tree.pick["1"]._resolved_freq != expected[(code / 4) % 4]
                    || tree.pick["2"]._resolved_freq != expected[code / 16])
                $fatal(1, "wrong output route for packed selector %0d", code);
            if (tree.scan_div.clock_rate_hz() != real'(expected[code / 16])
                    || tree.fixed_div.clock_rate_hz() != real'(expected[(code / 4) % 4]) / 20.0)
                $fatal(1, "wrong divider rate for packed selector %0d", code);
        end
        tools_h = new();
        probe_io = new(tools_h, tree.prog_div.f_div, tree.prog_pick["0"].f_reg);
        probe_io.configure_tree(tree);
        if (probe_io.div_code != 19 || probe_io.sel_code != 36
                || probe_io.divider_writes != 1 || probe_io.selector_writes != 1)
            $fatal(1, "configuration did not use one packed selector and encoded divisor");
        probe_io.configure_tree(tree);
        if (probe_io.divider_writes != 1 || probe_io.selector_writes != 1)
            $fatal(1, "unchanged settings were written again");
        $display("clock_tree_plugins_probe PASS: 64 selectors, divided and bypassed rates, packed writes");
        $finish;
    end
endmodule

module clock_tree_register_probe;
    clk_tree_tree tree;
    fixture_ral regmodel;
    clk_tree_core_tools tools_h;
    clock_tree_probe_io probe_io;
    clk_tree_node_base expected[4];

    task automatic check_shared_gates(int mode);
        clk_tree_tree_base graph;
        clk_tree_gate a, b, peer;
        clock_tree_shared_gate_source root;
        clock_tree_shared_gate_user use_a, use_b;
        clock_tree_shared_gate_io io;
        clock_tree_plan_rejection rejection;
        clk_tree_node_base applied_source;
        fixture_ral regs;

        graph = new();
        regs = new();
        a = new("gate_a"); b = new("gate_b"); peer = new("pruned_peer");
        root = new(); use_a = new(); use_b = new();
        io = new(tools_h);
        a.f_reg.field = regs.ctrl.select;
        a.f_reg.width = 1;
        b.f_reg.field = a.f_reg.field;
        b.f_reg.width = 1;
        peer.f_reg.field = a.f_reg.field;
        peer.f_reg.width = 1;
        a.bind_control_reg(a.f_reg);
        b.bind_control_reg(b.f_reg);
        peer.bind_control_reg(peer.f_reg);
        io.control = a.f_reg;
        io.open_code = int'(a.REG_HIGH_MEANS_OPEN);
        io.code = !io.open_code;
        a._resolved_open = mode != 1;
        b._resolved_open = a._resolved_open;
        peer._resolved_open = mode == 2 ? 1'b0 : a._resolved_open;
        a.set_source("", root);
        b.set_source("", a);
        use_a.set_source("", a);
        use_b.set_source("", b);
        peer.set_source("", mode == 3 ? use_b : root);
        graph.nodes = '{use_b, peer, b, root, use_a, a};

        if (mode >= 2) begin
            rejection = new(mode == 2 ? "shared configuration target conflict: gate_b and pruned_peer"
                                       : "configuration dependency cycle; no actions executed");
            uvm_report_cb::add(null, rejection);
        end
        io.configure_tree(graph);
        if (mode >= 2) begin
            uvm_report_cb::delete(null, rejection);
            if (rejection.caught != 1 || io.codes.size() != 0 || io.consumers != 0)
                $fatal(1, "shared plan rejection did not stop all execution");
            return;
        end
        if (io.codes.size() != (mode == 0 ? 1 : 2) || io.codes[0] != io.open_code
                || io.code != (mode == 0 ? io.open_code : !io.open_code) || io.consumers != 2)
            $fatal(1, "shared gates mode %0d: writes=%0d final=%0d consumers=%0d",
                mode, io.codes.size(), io.code, io.consumers);
        if (mode == 0) begin
            void'(a.default_output_activity(applied_source));
            if (applied_source != root) $fatal(1, "upstream alias did not complete");
            void'(b.default_output_activity(applied_source));
            if (applied_source != a) $fatal(1, "downstream alias did not complete");
            void'(peer.default_output_activity(applied_source));
            if (applied_source != root) $fatal(1, "unobserved alias did not complete");
        end
    endtask

    task automatic check_register_policy(int mode);
        clock_tree_shared_gate_io io;
        clk_tree_config_context ctx;
        clk_tree_gate a;
        clk_tree_inv b;
        clock_tree_plan_rejection rejection;
        fixture_ral regs;
        int encoded_open;
        clk_tree_config_context::sharing_e policy;
        bit invalid;

        regs = new();
        a = new("policy_gate");
        b = new("policy_inv");
        io = new(tools_h);
        ctx = new(io);
        a.f_reg.field = regs.ctrl.select;
        b.f_reg.field = regs.ctrl.select;
        a.f_reg.width = 1;
        b.f_reg.width = mode == 4 ? 2 : 1;
        io.control = a.f_reg;
        a._resolved_open = 1;
        encoded_open = int'(a.REG_HIGH_MEANS_OPEN);
        b.inverted = bit'(encoded_open) ^ !b.REG_HIGH_MEANS_INVERTED;
        io.code = !encoded_open;
        io.open_code = encoded_open;
        io.input_ready = 1;

        case (mode)
            0, 4: policy = clk_tree_config_context::MERGE;
            1, 2: policy = clk_tree_config_context::OWNER;
            default: policy = clk_tree_config_context::ORDERED;
        endcase
        if (mode == 3) b.set_source("", a);
        invalid = mode inside {2, 3, 4};
        if (invalid) begin
            rejection = new("REG_SHARE:", 1);
            uvm_report_cb::add(null, rejection);
        end
        ctx.declare_field(a, "a", "reg", a.f_reg, policy, encoded_open);
        ctx.declare_field(b, "b", "reg", b.f_reg, policy, encoded_open, mode != 1);
        if (invalid) begin
            uvm_report_cb::delete(null, rejection);
            if (rejection.caught != 1 || !ctx.has_failed() || io.codes.size() != 0)
                $fatal(1, "register policy mode %0d accepted an unsafe alias", mode);
        end else if (ctx.has_failed()) begin
            $fatal(1, "register policy mode %0d rejected a supported claim", mode);
        end else if (mode == 0) begin
            ctx.enlist(a);
            ctx.enlist(b);
            ctx.execute();
            if (ctx.has_failed() || io.codes.size() != 1 || io.code != encoded_open)
                $fatal(1, "gate and inverter did not merge by physical encoded target");
        end
    endtask

    task automatic expect_route(clk_tree_clk_mux_3to3 lane, clk_tree_node_base want);
        clk_tree_node_base actual;
        void'(lane.default_output_activity(actual));
        if (actual != want)
            $fatal(1, "wrong source for %s, expected %s", lane.get_name(), want.get_name());
    endtask

    task automatic expect_program(int packed_sel, int ratio, int selector_writes, int divider_writes);
        tree.prog_pick["0"]._resolved_sel = packed_sel;
        tree.prog_div._resolved_ratio = ratio;
        probe_io.configure_tree(tree);
        if (probe_io.sel_code != packed_sel || probe_io.div_code != ratio - 1
                || probe_io.selector_writes != selector_writes || probe_io.divider_writes != divider_writes)
            $fatal(1, "wrong packed write or divide/bypass encoding");
        expect_route(tree.prog_pick["0"], expected[packed_sel % 4]);
        expect_route(tree.prog_pick["1"], expected[(packed_sel / 4) % 4]);
        expect_route(tree.prog_pick["2"], expected[packed_sel / 16]);
    endtask

    task automatic check_inno_pair();
        clk_tree_pll_inno primary_node;
        clk_tree_pll_inno secondary_node;
        clock_tree_plan_rejection expected_failure;
        longint numerator;
        longint denominator;
        int writes;
        primary_node = tree.dual["right"];
        secondary_node = tree.dual["left"];
        primary_node.group_id = "0";
        secondary_node.group_id = "1";
        primary_node._hardwired = 0;
        secondary_node._hardwired = 0;
        primary_node._resolved_active = 1;
        secondary_node._resolved_active = 1;
        probe_io.bind_pll(primary_node.f_lock, "lock", 1, 1);
        probe_io.bind_pll(primary_node.f_pd, "pd", 1, 1);
        probe_io.bind_pll(primary_node.f_refdiv, "refdiv", 6, 0);
        probe_io.bind_pll(primary_node.f_fbdiv, "fbdiv", 12, 0);
        secondary_node.f_lock = primary_node.f_lock;
        secondary_node.f_pd = primary_node.f_pd;
        secondary_node.f_refdiv = primary_node.f_refdiv;
        secondary_node.f_fbdiv = primary_node.f_fbdiv;
        probe_io.bind_pll(primary_node.f_postdiv1, "primary_post1", 3, 0);
        probe_io.bind_pll(primary_node.f_postdiv2, "primary_post2", 3, 0);
        probe_io.bind_pll(secondary_node.f_postdiv1, "secondary_post1", 3, 0);
        probe_io.bind_pll(secondary_node.f_postdiv2, "secondary_post2", 3, 0);
        primary_node.post_register_bind();
        secondary_node.post_register_bind();
        probe_io.configure_tree(tree);
        numerator = tree.a.freq * probe_io.pll_value(primary_node.f_fbdiv);
        denominator = probe_io.pll_value(primary_node.f_refdiv);
        if (probe_io.pll_writes == 0 || probe_io.pll_value(primary_node.f_pd) != 0
                || numerator != denominator * primary_node.freq
                    * (probe_io.pll_value(primary_node.f_postdiv1) + 1)
                    * (probe_io.pll_value(primary_node.f_postdiv2) + 1)
                || numerator != denominator * secondary_node.freq
                    * (probe_io.pll_value(secondary_node.f_postdiv1) + 1)
                    * (probe_io.pll_value(secondary_node.f_postdiv2) + 1))
            $fatal(1, "wrong jointly encoded INNO rates");
        writes = probe_io.pll_writes;
        probe_io.configure_tree(tree);
        if (probe_io.pll_writes != writes) $fatal(1, "unchanged INNO settings were rewritten");
        expected_failure = new("INNO pll2 has no common encoding for both target frequencies");
        uvm_report_cb::add(null, expected_failure);
        secondary_node.freq--;
        probe_io.configure_tree(tree);
        uvm_report_cb::delete(null, expected_failure);
        if (expected_failure.caught != 1 || probe_io.pll_writes != writes)
            $fatal(1, "incompatible INNO targets were not rejected before writing");
    endtask

    function automatic void bind_dw(clk_tree_pll_dw node_h);
        probe_io.bind_pll(node_h.f_lock, "dw_lock", 1, 1);
        probe_io.bind_pll(node_h.f_fbdiv, "dw_fbdiv", 7, 0, 1);
        probe_io.bind_pll(node_h.f_prediv, "dw_prediv", 2, 0);
        probe_io.bind_pll(node_h.f_reset, "dw_reset", 1, 1);
        probe_io.bind_pll(node_h.f_pwron, "dw_pwron", 1, 0);
        probe_io.bind_pll(node_h.f_shift, "dw_shift", 1, 0);
        probe_io.bind_pll(node_h.f_bypass, "dw_bypass", 1, 0);
        probe_io.bind_pll(node_h.f_divvcor, "dw_divvcor", 1, 0);
        probe_io.bind_pll(node_h.f_r, "dw_r", 3, 0);
        probe_io.bind_pll(node_h.f_p, "dw_p", 3, 0, 1);
        probe_io.bind_pll(node_h.f_divvcop, "dw_divvcop", 1, 0);
        probe_io.bind_pll(node_h.f_enr, "dw_enr", 1, 0);
        probe_io.bind_pll(node_h.f_enp, "dw_enp", 1, 0);
    endfunction

    task automatic expect_dw_write_only(clk_tree_pll_dw node_h);
        bit configured;
        int writes;
        writes = probe_io.pll_writes;
        probe_io.check_write_time = 1;
        probe_io.write_tick = clk_tree_time_domain::now_ticks();
        probe_io.forbidden_lock_read = node_h.f_lock;
        node_h.program_configuration(probe_io, 1'b1, configured);
        probe_io.forbidden_lock_read = null;
        probe_io.check_write_time = 0;
        if (!configured || probe_io.pll_writes != writes + 14
                || clk_tree_time_domain::now_ticks() != probe_io.write_tick)
            $fatal(1, "DW write-only operation did not program at the entry timestamp");
    endtask

    task automatic check_dw();
        clk_tree_pll_dw node_h;
        clock_tree_plan_rejection expected_failure;
        int writes;
        node_h = tree.single;
        node_h._hardwired = 0;
        node_h._resolved_active = 1;
        node_h.set_source("", tree.a);
        bind_dw(node_h);
        node_h.freq = 700_000_000;
        expect_dw_write_only(node_h);
        probe_io.configure_tree(tree);
        if (probe_io.pll_value(node_h.f_fbdiv) != 117 || probe_io.pll_value(node_h.f_p) != 3
                || probe_io.pll_value(node_h.f_r) != 4)
            $fatal(1, "DW feedback width or VCO bounds ignored");
        writes = probe_io.pll_writes;
        probe_io.configure_tree(tree);
        if (probe_io.pll_writes != writes) $fatal(1, "unchanged DW settings were rewritten");
        node_h.freq = 1_300_000_000;
        probe_io.configure_tree(tree);
        if (probe_io.pll_value(node_h.f_fbdiv) != 54 || probe_io.pll_value(node_h.f_p) != 0)
            $fatal(1, "wrong DW encoding for second target");
        writes = probe_io.pll_writes;
        expected_failure = new("DW single has no legal encoding for the target frequency");
        uvm_report_cb::add(null, expected_failure);
        node_h.freq = 240_000_000;
        probe_io.configure_tree(tree);
        uvm_report_cb::delete(null, expected_failure);
        if (expected_failure.caught != 1 || probe_io.pll_writes != writes)
            $fatal(1, "device p_max was not applied before writing");
        node_h.freq = 591_000_000;
        probe_io.bind_pll(node_h.f_p, "dw_p_narrow", 1, 0, 1);
        probe_io.configure_tree(tree);
        if (probe_io.pll_value(node_h.f_fbdiv) != 50 || probe_io.pll_value(node_h.f_p) != 1)
            $fatal(1, "DW rejected the legal VCO boundary candidate");
        writes = probe_io.pll_writes;
        node_h.freq = 580_000_000;
        expected_failure = new("DW single has no legal encoding for the target frequency");
        uvm_report_cb::add(null, expected_failure);
        probe_io.configure_tree(tree);
        uvm_report_cb::delete(null, expected_failure);
        if (expected_failure.caught != 1 || probe_io.pll_writes != writes)
            $fatal(1, "DW wrote before rejecting an out-of-tolerance frequency");
        node_h.freq = 591_000_000;
        node_h.f_fbdiv.width = 8;
        expected_failure = new("DW single has no legal encoding for the target frequency");
        uvm_report_cb::add(null, expected_failure);
        probe_io.configure_tree(tree);
        uvm_report_cb::delete(null, expected_failure);
        if (expected_failure.caught != 1 || probe_io.pll_writes != writes)
            $fatal(1, "DW planned a slice wider than its RAL field");
        node_h.f_fbdiv.width = 0;
    endtask

    task automatic check_dw_pair();
        clk_tree_pll_dw p_node, r_node;
        clock_tree_plan_rejection rejected;
        int writes, divider_writes;
        p_node = tree.dw_dual["left"];
        r_node = tree.dw_dual["right"];
        p_node._hardwired = 0;
        r_node._hardwired = 0;
        p_node._resolved_active = 1;
        r_node._resolved_active = 1;
        p_node.freq = 600_000_000;
        r_node.freq = 400_000_000;
        bind_dw(p_node);
        expect_dw_write_only(p_node);
        bind_dw(p_node);
        if (r_node.has_configuration() || r_node.configuration_owner() != p_node)
            $fatal(1, "DW R output does not use the P configuration owner");
        tree.prog_div.set_source("", r_node);
        tree.prog_div._resolved_ratio = 7;
        probe_io.delayed_lock = p_node.f_lock;
        probe_io.start_lock_on_write = p_node.f_enp;
        probe_io.lock_started = 0;
        probe_io.lock_seen = 0;
        probe_io.unlocked_polls = 0;
        writes = probe_io.pll_writes;
        divider_writes = probe_io.divider_writes;
        probe_io.configure_tree(tree);
        if (probe_io.pll_writes != writes + 14
                || probe_io.pll_value(p_node.f_fbdiv) != 50
                || probe_io.pll_value(p_node.f_p) != 1
                || probe_io.pll_value(p_node.f_r) != 2
                || probe_io.unlocked_polls == 0 || !probe_io.lock_seen
                || probe_io.divider_writes != divider_writes + 1 || probe_io.div_code != 6)
            $fatal(1, "DW pair did not jointly program and lock before its R consumer");
        writes = probe_io.pll_writes;
        probe_io.configure_tree(tree);
        if (probe_io.pll_writes != writes) $fatal(1, "unchanged DW pair was written again");
        probe_io.bind_pll(p_node.f_r, "dw_r_narrow", 1, 0, 1);
        rejected = new("DW dw_dual[left] and dw_dual[right] have no common encoding for both target frequencies");
        uvm_report_cb::add(null, rejected);
        probe_io.configure_tree(tree);
        uvm_report_cb::delete(null, rejected);
        if (rejected.caught != 1 || probe_io.pll_writes != writes)
            $fatal(1, "DW pair did not reject a too-narrow R divider before writing");
        probe_io.bind_pll(p_node.f_r, "dw_r_restored", 3, 2);
        probe_io.delayed_lock = null;
        probe_io.start_lock_on_write = null;
        tree.prog_div.set_source("", tree.a);
    endtask

    task automatic check_configure_chain();
        localparam int PACKED_REF_SEL = 36;
        int selector_writes;
        int writes;
        writes = probe_io.divider_writes;
        selector_writes = probe_io.selector_writes;
        foreach (tree.prog_pick[lane]) begin
            clk_tree_clk_mux_3to3 output_h;
            output_h = tree.prog_pick[lane];
            output_h._resolved_sel = PACKED_REF_SEL;
            output_h._selected_input = (PACKED_REF_SEL >> output_h.shift) & 3;
            if (output_h._selected_input == 3) output_h._selected_input = 2;
            output_h.post_randomize();
        end
        tree.single.freq = 1_296_000_000;
        tree.single._resolved_freq = tree.single.freq;
        tree.single.set_source("", tree.prog_pick["0"]);
        tree.prog_div.set_source("", tree.single);
        tree.prog_div._resolved_ratio = 6;
        probe_io.reference_checked_on_write = tree.single.f_fbdiv;
        probe_io.required_selector_code = PACKED_REF_SEL;
        probe_io.delayed_lock = tree.single.f_lock;
        probe_io.start_lock_on_write = tree.single.f_enp;
        probe_io.configure_tree(tree);
        if (probe_io.unlocked_polls == 0 || !probe_io.lock_seen
                || probe_io.divider_writes != writes + 1 || probe_io.div_code != 5)
            $fatal(1, "PLL/divider order: unlocked polls=%0d, locked=%0b, divider writes=%0d, code=%0d",
                probe_io.unlocked_polls, probe_io.lock_seen, probe_io.divider_writes - writes, probe_io.div_code);
        if (probe_io.selector_writes != selector_writes + 1 || probe_io.sel_code != PACKED_REF_SEL)
            $fatal(1, "PLL reference selector was not programmed once");
        probe_io.reference_checked_on_write = null;
        probe_io.delayed_lock = null;
        probe_io.start_lock_on_write = null;
        tree.single.set_source("", tree.a);
        tree.prog_div.set_source("", tree.a);
    endtask

    task automatic reject_invalid_build();
        clk_tree_tree invalid_tree;
        fixture_ral narrow_model;
        clock_tree_plan_rejection expected_failure;
        invalid_tree = new();
        clk_tree_apply_config(invalid_tree);
        narrow_model = new(5);
        expected_failure = new("build: invalid RAL slice at ctrl.div");
        uvm_report_cb::add(null, expected_failure);
        invalid_tree.build(narrow_model);
        uvm_report_cb::delete(null, expected_failure);
        if (expected_failure.caught != 1 || invalid_tree.built)
            $fatal(1, "invalid RAL slice did not stop generated tree build");
    endtask

    initial begin
        tree = new();
        clk_tree_apply_config(tree);
        regmodel = new();
        expected[0] = tree.a;
        expected[1] = tree.b;
        expected[2] = tree.c;
        expected[3] = tree.c;
        // Exercise the configuration layer with explicit resolved values, without testing the solver.
        tree.prog_div.f_div.field = regmodel.ctrl.div;
        tree.prog_div.f_div.width = 6;
        tree.prog_pick["0"].f_reg.field = regmodel.ctrl.select;
        tree.prog_pick["0"].f_reg.width = 6;
        foreach (tree.nodes[i]) tree.nodes[i].post_register_bind();
        if (tree.dual["left"] == tree.dual["right"] || tree.watch.source != tree.dual["right"])
            $fatal(1, "two PLL outputs were not independently connected");
        for (int code = 0; code < 64; code++) begin
            foreach (tree.pick[lane]) tree.pick[lane].sel = code;
            expect_route(tree.pick["0"], expected[code % 4]);
            expect_route(tree.pick["1"], expected[(code / 4) % 4]);
            expect_route(tree.pick["2"], expected[code / 16]);
        end
        tools_h = new();
        probe_io = new(tools_h, tree.prog_div.f_div, tree.prog_pick["0"].f_reg);
        expect_program(36, 20, 1, 1);
        expect_program(36, 20, 1, 1);
        expect_program(57, 1, 2, 2);
        expect_program(57, 64, 2, 3);
        check_dw();
        for (int mode = 0; mode < 4; mode++) check_shared_gates(mode);
        for (int mode = 0; mode < 6; mode++) check_register_policy(mode);
        check_configure_chain();
        check_dw_pair();
        check_inno_pair();
        reject_invalid_build();
        $display("clock_tree_register_probe PASS: selectors, divide/bypass, PLL encoding, lock order and RAL slices");
        $finish;
    end
endmodule
