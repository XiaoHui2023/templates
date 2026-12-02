class uvm_reg_map;
    uvm_reg_map parent_map;
    bit auto_predict;
    int enables;

    function uvm_reg_map get_root_map();
        return parent_map == null ? this : parent_map.get_root_map();
    endfunction

    function bit get_auto_predict();
        return auto_predict;
    endfunction

    function void set_auto_predict(bit enabled);
        auto_predict = enabled;
        if (enabled)
            enables++;
    endfunction
endclass

class fixture_block;
    uvm_reg_map local_map;

    function void get_maps(ref uvm_reg_map maps[$]);
        maps.push_back(local_map);
    endfunction
endclass

class fixture_regmodel;
    fixture_block DWC_mshc_map_DWC_mshc_block = new;
    fixture_block DWC_mshc_map_DWC_mshc_vendor1_block = new;
endclass

typedef fixture_regmodel `PROBE_MODEL_TYPE;

class fixture_settings;
    fixture_regmodel regmodel;
endclass

class fixture_sequencer;
    fixture_settings settings = new;
endclass

class fixture_uvm_sequence;
    fixture_sequencer p_sequencer;
    int starts, pre_starts;

    task start(input fixture_sequencer sqr);
        p_sequencer = sqr;
        pre_start();
        body();
        starts++;
    endtask

    virtual task pre_start();
        pre_starts++;
    endtask

    virtual task body();
    endtask
endclass

class fixture_base_sequence extends fixture_uvm_sequence;
    `include "pre_start.svh"
endclass

class fixture_operation extends fixture_base_sequence;
    virtual task pre_start();
        super.pre_start();
    endtask

    virtual task body();
        fixture_regmodel model;
        model = p_sequencer.settings.regmodel;
        if (model != null) begin
            if (!model.DWC_mshc_map_DWC_mshc_block.local_map.get_root_map().get_auto_predict() ||
                !model.DWC_mshc_map_DWC_mshc_vendor1_block.local_map.get_root_map().get_auto_predict())
                $fatal(1, "pre_start did not enable prediction before body");
        end
    endtask
endclass

module dw_emmc_sequence_prediction_probe;
    initial begin
        fixture_sequencer sqr = new;
        fixture_base_sequence base_seq = new;
        fixture_operation op = new;
        fixture_regmodel model = new;
        uvm_reg_map main_root = new;
        uvm_reg_map vendor_root = new;
        uvm_reg_map main_map = new;
        uvm_reg_map vendor_map = new;

        base_seq.start(null);
        op.start(sqr);
        sqr.settings.regmodel = model;
        model.DWC_mshc_map_DWC_mshc_block.local_map = main_map;
        model.DWC_mshc_map_DWC_mshc_vendor1_block.local_map = vendor_map;
        main_map.parent_map = main_root;
        vendor_map.parent_map = vendor_root;

        op.start(sqr);
        if (main_root.enables != 1 || vendor_root.enables != 1)
            $fatal(1, "distinct roots were not enabled exactly once");

        main_root.set_auto_predict(0);
        vendor_map.parent_map = main_root;
        op.start(sqr);
        if (main_root.enables != 2 || vendor_root.enables != 1)
            $fatal(1, "shared root was not restored exactly once");
        base_seq.start(sqr);
        if (main_map.auto_predict || vendor_map.auto_predict || main_root.enables != 2 ||
            op.starts != 3 || op.pre_starts != 3 || base_seq.starts != 2 || base_seq.pre_starts != 2)
            $fatal(1, "changed a submap, repeated prediction, or skipped a lifecycle call");
        $display("SEQUENCE_PREDICTION_PASS");
        $finish;
    end
endmodule
