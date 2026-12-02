`define uvm_fatal(ID, MESSAGE) $fatal(1, "%s: %s", ID, MESSAGE);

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

class fixture_settings;
    fixture_regmodel regmodel;
endclass

class fixture_sequencer;
    fixture_settings settings = new;
endclass

virtual class uvm_sequence_base;
    pure virtual task start(input fixture_sequencer sqr);
endclass

class fixture_factory #(type T = int);
    static function T create(string name);
        T seq = new;
        return seq;
    endfunction
endclass

class fixture_check_clock_frequence_test_seq extends uvm_sequence_base;
    typedef fixture_factory#(fixture_check_clock_frequence_test_seq) type_id;
    static int starts;

    function void set_item_context(input uvm_sequence_base parent, input fixture_sequencer sqr);
    endfunction

    virtual task start(input fixture_sequencer sqr);
        fixture_regmodel model;
        model = sqr.settings.regmodel;
        if (model != null) begin
            if (!model.DWC_mshc_map_DWC_mshc_block.local_map.get_root_map().get_auto_predict() ||
                !model.DWC_mshc_map_DWC_mshc_vendor1_block.local_map.get_root_map().get_auto_predict())
                $fatal(1, "shortcut did not enable prediction before starting");
        end
        starts++;
    endtask
endclass

class fixture_kit_sequencer extends fixture_sequencer;
    `include "kit_launch.svh"
    extern task check_clock_frequence_test();
endclass

`include "kit_shortcut.svh"

module dw_emmc_kit_prediction_probe;
    initial begin
        fixture_kit_sequencer sqr = new;
        fixture_regmodel model = new;
        uvm_reg_map main_root = new;
        uvm_reg_map vendor_root = new;
        uvm_reg_map main_map = new;
        uvm_reg_map vendor_map = new;

        sqr.check_clock_frequence_test();
        sqr.settings.regmodel = model;
        model.DWC_mshc_map_DWC_mshc_block.local_map = main_map;
        model.DWC_mshc_map_DWC_mshc_vendor1_block.local_map = vendor_map;
        main_map.parent_map = main_root;
        vendor_map.parent_map = vendor_root;

        sqr.check_clock_frequence_test();
        if (main_root.enables != 1 || vendor_root.enables != 1)
            $fatal(1, "distinct roots were not enabled exactly once");

        main_root.set_auto_predict(0);
        vendor_map.parent_map = main_root;
        sqr.check_clock_frequence_test();
        if (main_root.enables != 2 || vendor_root.enables != 1)
            $fatal(1, "shared root was not restored exactly once");
        if (main_map.auto_predict || vendor_map.auto_predict ||
            fixture_check_clock_frequence_test_seq::starts != 3)
            $fatal(1, "changed a submap or did not start every shortcut");
        $display("KIT_PREDICTION_PASS");
        $finish;
    end
endmodule
