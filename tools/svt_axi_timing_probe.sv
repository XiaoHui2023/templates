`define uvm_object_utils_begin(T)
`define uvm_object_utils_end
`define uvm_object_utils(T)
`define uvm_field_int(F, FLAGS)
`define uvm_info(ID, MSG, LEVEL)
`define uvm_fatal(ID, MSG) $fatal(1, MSG);
`define uvm_send(REQ)
`define SVT_AXI_MAX_ARREADY_DELAY 400
`define SVT_AXI_MAX_RVALID_DELAY 400
`define SVT_AXI_MAX_WREADY_DELAY 400

class uvm_sequence_item;
    function new(string name = "");
    endfunction
endclass

class svt_axi_transaction;
    typedef enum { ADDR_VALID, OTHER } address_event_t;
endclass

class svt_axi_slave_transaction;
    typedef enum { READ, WRITE } operation_t;
    operation_t xact_type;
    svt_axi_transaction::address_event_t reference_event_for_addr_ready_delay;
    int addr_ready_delay;
    int rvalid_delay[3];
    function void reasonable_rvalid_delay_constraint_mode(bit enabled);
    endfunction
    function void reasonable_wready_delay_constraint_mode(bit enabled);
    endfunction
endclass

class request_port;
    task peek(output svt_axi_slave_transaction value);
        value = null;
        #1;
    endtask
endclass

class slave_sequencer;
    request_port response_request_port = new;
endclass

class svt_axi_slave_base_sequence;
    svt_axi_slave_transaction req;
    slave_sequencer p_sequencer = new;
    function new(string name = "");
    endfunction
    task sink_responses();
    endtask
    function void put_write_transaction_data_to_mem(svt_axi_slave_transaction txn);
    endfunction
    function void get_read_data_from_mem_to_transaction(svt_axi_slave_transaction txn);
    endfunction
endclass

`include "cfg.sv"
`include "slave_response_seq.sv"

class timing_probe_sequence extends axi_vip_slave_response_seq;
    function void apply_to(svt_axi_slave_transaction txn);
        resp_req = txn;
        apply_read_timing();
    endfunction
endclass

module svt_axi_timing_probe;
    initial begin
        automatic timing_probe_sequence seq = new;
        automatic svt_axi_slave_transaction txn = new;
        seq.cfg = new;
        seq.cfg.validate_read_timing();
        txn.reference_event_for_addr_ready_delay = svt_axi_transaction::OTHER;
        txn.addr_ready_delay = 42;
        txn.rvalid_delay = '{5, 6, 7};
        seq.apply_to(txn);
        if (txn.addr_ready_delay != 400 ||
            txn.reference_event_for_addr_ready_delay != svt_axi_transaction::ADDR_VALID ||
            txn.rvalid_delay != '{5, 6, 7})
            $fatal(1, "fixed ARREADY changed inherited RVALID or did not apply 400 cycles");

        seq.cfg.arready_min_cycles = -1;
        seq.cfg.arready_max_cycles = -1;
        seq.cfg.rvalid_min_cycles = 2;
        seq.cfg.rvalid_max_cycles = 5;
        seq.cfg.validate_read_timing();
        txn.addr_ready_delay = 42;
        txn.reference_event_for_addr_ready_delay = svt_axi_transaction::OTHER;
        repeat (20) begin
            txn.rvalid_delay = '{-1, -1, -1};
            seq.apply_to(txn);
            if (txn.addr_ready_delay != 42 ||
                txn.reference_event_for_addr_ready_delay != svt_axi_transaction::OTHER)
                $fatal(1, "RVALID pressure changed inherited ARREADY");
            foreach (txn.rvalid_delay[i])
                if (txn.rvalid_delay[i] < 2 || txn.rvalid_delay[i] > 5)
                    $fatal(1, "per-beat RVALID delay outside configured bounds");
        end
        $display("SVT AXI timing transaction probe passed");
        $finish;
    end
endmodule
