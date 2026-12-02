`timescale 1ns/1ps
`define uvm_info(ID, MESSAGE, LEVEL)
`define uvm_rand_send(SEQ)
`define uvm_fatal(ID, MESSAGE) $fatal(1, "%s", MESSAGE);

typedef bit [31:0] uvm_reg_data_t;
typedef enum {UVM_IS_OK, UVM_NOT_OK, UVM_HAS_X} uvm_status_e;

class uvm_reg;
    uvm_reg_data_t samples[3];
    uvm_reg_data_t desired;
    uvm_reg_data_t written;
    int reads, writes;

    task read(output uvm_status_e status, output uvm_reg_data_t value);
        #1ns;
        status = $test$plusargs("bad_status") && reads == 0 ? UVM_NOT_OK : UVM_IS_OK;
        value = samples[reads < 3 ? reads : 2];
        if ($test$plusargs("predict") && status == UVM_IS_OK)
            desired = value >> 5 & 1;
        reads++;
    endtask

    task write(output uvm_status_e status, input uvm_reg_data_t value);
        #1ns;
        status = UVM_IS_OK;
        written = value;
        writes++;
    endtask

    function string get_full_name();
        return "fixture.register";
    endfunction
endclass

class uvm_reg_field;
    uvm_reg parent_reg;
    int lsb = 5;
    int width = 1;

    function uvm_reg get_register();
        return parent_reg;
    endfunction

    function uvm_reg_data_t get();
        return parent_reg.desired;
    endfunction

    function int get_lsb_pos();
        return lsb;
    endfunction

    function int get_n_bits();
        return width;
    endfunction

    function string get_full_name();
        return "fixture.register.field";
    endfunction
endclass

class timeout_clock;
    task wait_timeout(int timeout_us);
        #(timeout_us * 1us);
    endtask
endclass

class sequencer;
    timeout_clock vif = new;
endclass

class wait_request;
    int timeout_us = 1;

    function string sprint();
        return "fixture timeout";
    endfunction
endclass

class wait_operation;
    sequencer p_sequencer = new;
    wait_request wait_field_request = new;
    uvm_status_e status;

    extern task wait_field(uvm_reg_field f, int value);
`ifdef DW_EMMC_READBACK_CANDIDATE
    extern local task wait_register_bits(uvm_reg parent_reg, uvm_reg_data_t mask,
                                         uvm_reg_data_t expected, string field_name);
    `include "ral_support.svh"
`endif
endclass

`include "ral_wait.svh"

module dw_emmc_ral_readback_probe;
    initial begin
        wait_operation sequence_under_test = new;
        uvm_reg register_model = new;
        uvm_reg_field field_model = new;
`ifdef DW_EMMC_READBACK_CANDIDATE
        uvm_reg_field other_field = new;
        uvm_reg_data_t field_value;
`endif
        bit falling = $test$plusargs("fall");

        field_model.parent_reg = register_model;
        register_model.samples = falling ? '{32'h20, 32'h20, 0} : '{0, 0, 32'h20};
        if ($test$plusargs("bad_status"))
            register_model.samples[0] = register_model.samples[2];
        sequence_under_test.wait_field(field_model, int'(!falling));
        if (register_model.reads != 3)
            $fatal(1, "wait returned before current readback matched");
`ifdef DW_EMMC_READBACK_CANDIDATE
        sequence_under_test.read_field(field_model, field_value);
        if (sequence_under_test.status != UVM_IS_OK || field_value != uvm_reg_data_t'(!falling))
            $fatal(1, "read_field did not return the current bus data");
        other_field.parent_reg = register_model;
        other_field.lsb = 12;
        other_field.width = 4;
        register_model.samples[2] = 32'hb127_ffff;
        sequence_under_test.update_register_fields('{field_model, other_field}, '{0, 5});
        if (register_model.reads != 5 || register_model.writes != 1 ||
            register_model.written != 32'hb127_5fdf)
            $fatal(1, "batched update did not preserve neighbours from the bus snapshot");
        other_field.lsb = 0;
        other_field.width = $bits(uvm_reg_data_t);
        if (sequence_under_test.field_from_readback(other_field, 32'hcafe_beef) != 32'hcafe_beef)
            $fatal(1, "full-width field was truncated");
`endif
        $display("RAL_READBACK_PROBE_PASS");
        $finish;
    end
endmodule
