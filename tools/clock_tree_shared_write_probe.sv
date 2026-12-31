class shared_write_probe_input extends clk_tree_node_base;
    real rate;
    time acquired, released;
    bit held;

    function new(string name, real rate);
        super.new(name);
        this.rate = rate;
    endfunction

    virtual function real clock_rate_hz(); return rate; endfunction

    virtual task acquire_requirement(clk_tree_config_context context_h, clk_tree_config_lease lease_h);
        held = 1;
        acquired = clk_tree_time_domain::now_ticks();
    endtask

    virtual task release_requirement(clk_tree_config_context context_h, clk_tree_config_lease lease_h);
        held = 0;
        released = clk_tree_time_domain::now_ticks();
    endtask
endclass

class shared_write_probe_sink extends clk_tree_node_base;
    virtual function bit is_observable(); return 1; endfunction
endclass

class shared_write_probe_io extends clk_tree_config_reg_core;
    shared_write_probe_input inputs[$];
    clk_tree_reg selector;
    int code, writes, reads;
    int expected_holds;
    bit disagree;
    time written;

    function new(clk_tree_core_tools tools_h);
        super.new(tools_h);
    endfunction

    virtual task read_reg(input clk_tree_reg field_h, output int value);
        if (field_h.field != selector.field) $fatal(1, "unexpected selector read");
        reads++;
        value = disagree && reads == 2 ? !code : code;
    endtask

    virtual task write_reg(input clk_tree_reg field_h, input int value);
        int holds;
        if (field_h.field != selector.field || field_h.offset != selector.offset)
            $fatal(1, "unexpected selector write");
        written = clk_tree_time_domain::now_ticks();
        holds = 0;
        foreach (inputs[i])
            if (inputs[i].held) begin
                holds++;
                if (written < inputs[i].acquired + 10_000_000)
                    $fatal(1, "selector written before the input budget");
            end
        if (holds != expected_holds) $fatal(1, "shared write did not wait for all active peers");
        writes++;
        code = value;
    endtask
endclass

class shared_write_probe_rejection extends uvm_report_catcher;
    int caught;
    virtual function action_e catch();
        string message;
        message = get_message();
        if (get_severity() == UVM_FATAL && get_id() == "CLK_TREE"
                && message.substr(0, 9) == "REG_SHARE:") begin
            caught++;
            return CAUGHT;
        end
        return THROW;
    endfunction
endclass

module clock_tree_shared_write_probe;
    task automatic check_mode(int mode);
        clk_tree_tree tree = new();
        fixture_ral regs = new();
        clk_tree_core_tools tools_h = new();
        shared_write_probe_io io = new(tools_h);
        shared_write_probe_sink sink = new();
        shared_write_probe_rejection rejection = new();
        shared_write_probe_input a0, a1, b0, b1;
        clk_tree_node_base applied;

        a0 = new("a0", 100.0e6);
        a1 = new("a1", 100.0e6);
        b0 = new("b0", 50.0e6);
        b1 = new("b1", 50.0e6);
        tree.shared_mux_a.set_source("0", a0);
        tree.shared_mux_a.set_source("1", a1);
        tree.shared_mux_b.set_source("0", b0);
        tree.shared_mux_b.set_source("1", b1);
        tree.shared_mux_c.set_source("0", b0);
        tree.shared_mux_c.set_source("1", b1);
        tree.shared_mux_a.f_reg.field = regs.ctrl.select;
        tree.shared_mux_b.f_reg.field = regs.ctrl.select;
        tree.shared_mux_c.f_reg.field = regs.ctrl.select;
        tree.shared_mux_a.f_reg.offset = 2;
        tree.shared_mux_b.f_reg.offset = 2;
        tree.shared_mux_c.f_reg.offset = 2;
        tree.shared_mux_a.f_reg.width = 2;
        tree.shared_mux_b.f_reg.width = 2;
        tree.shared_mux_c.f_reg.width = 2;
        tree.shared_mux_a._resolved_sel = mode inside {2, 3} ? 0 : 1;
        tree.shared_mux_b._resolved_sel = 1;
        tree.shared_mux_c._resolved_sel = 1;
        tree.shared_mux_a.sampled_scan = int'(mode == 2);
        sink.set_source("", tree.shared_mux_b);
        tree.nodes.delete();
        tree.nodes.push_back(tree.shared_mux_a);
        tree.nodes.push_back(tree.shared_mux_b);
        tree.nodes.push_back(tree.shared_mux_c);
        tree.nodes.push_back(sink);
        io.inputs = {a0, a1, b0, b1};
        io.selector = tree.shared_mux_b.f_reg;
        io.code = int'(mode == 1);
        io.expected_holds = mode == 2 ? 2 : 4;
        io.disagree = mode == 5;
        if (mode == 4) begin
            tree.inv0.f_reg.field = regs.ctrl.select;
            tree.inv0.f_reg.offset = 2;
            tree.inv0.f_reg.width = 2;
            tree.inv0.inverted = bit'(1) ^ !tree.inv0.REG_HIGH_MEANS_INVERTED;
        end
        if (mode >= 3) uvm_report_cb::add(null, rejection);
        io.configure_tree(tree);
        if (mode >= 3) begin
            uvm_report_cb::delete(null, rejection);
            if (rejection.caught != 1 || io.writes != 0 || (mode != 5 && io.reads != 0))
                $fatal(1, "unsafe alias was not rejected before execution: mode %0d", mode);
        end else begin
            if (io.code != 1 || io.writes != (mode == 1 ? 0 : 1) || io.reads != (mode == 2 ? 2 : 3))
                $fatal(1, "incorrect shared or unchanged selector action: mode %0d", mode);
            if (mode != 2) begin
                void'(tree.shared_mux_a.default_output_activity(applied));
                if (applied != a1) $fatal(1, "first unobserved peer did not complete");
            end
            void'(tree.shared_mux_c.default_output_activity(applied));
            if (applied != b1) $fatal(1, "other unobserved peer did not complete");
            if (mode != 1 && b0.released < io.written + 160_000_000)
                $fatal(1, "slow peer lost its input before switch completion");
            if (mode == 0 && a0.released < io.written + 80_000_000)
                $fatal(1, "fast peer lost its input before switch completion");
        end
    endtask

    initial begin
        for (int mode = 0; mode <= 5; mode++) check_mode(mode);
        $display("CLOCK_TREE_SHARED_WRITE_PASS");
        $finish;
    end
endmodule
