`include "uvm_macros.svh"
class fixture_register extends uvm_reg;
    uvm_reg_field field;
    function new(string name);
        super.new(name, 32, UVM_NO_COVERAGE);
    endfunction
    function void build();
        field = new("value");
        field.configure(this, 32, 0, "RW", 0, '0, 0, 0, 1);
    endfunction
endclass

class dwc2_fixture extends uvm_reg_block;
    logic [31:0] words[int unsigned];
    realtime reset_begin, reset_hold;
    int writes;
    int setup_count, status_count;
    uvm_mem memory;
    byte unsigned dma_bytes[4096];
    byte unsigned peer_data[];
    byte unsigned setup_bytes[8];
    bit complete = 1;

    function new(string name);
        super.new(name, UVM_NO_COVERAGE);
    endfunction
    extern function void build(bit host);

    function void put(int unsigned addr, logic [31:0] value);
        logic [31:0] previous;
        writes++;
        previous = words[addr];
        case (addr)
            'h010: words[addr] = 'h80000000;
            'h014, 'h508, 'h928, 'hb28: words[addr] &= ~value;
            'h440: begin
                words[addr] = (previous & ~32'h1f1c0) | (value & 32'h1f1c0);
                words[addr] &= ~(value & 32'h2a);
                if (value[8] && !previous[8])
                    reset_begin = $realtime / 1us;
                if (!value[8] && previous[8]) begin
                    reset_hold = $realtime / 1us - reset_begin;
                    words[addr] |= 'hc;
                end
            end
            'h500: begin
                words[addr] = value;
                if (complete && value[31]) begin
                    words['h508] = 3;
                    if (words['h510][30:29] == 3) begin
                        setup_count++;
                        foreach (setup_bytes[index])
                            setup_bytes[index] = dma_bytes[words['h514] - 'h1000 + index];
                        words['h510] &= ~32'h7ffff;
                    end else if (value[15] && value[14:11] == 0 && words['h510][30:29] == 2) begin
                        if (int'(words['h510][18:0]) != int'(value[10:0]))
                            $fatal(1,"Host IN status transfer must reserve one packet");
                        status_count++;
                    end else if (value[15] && peer_data.size() != 0) begin
                        foreach (peer_data[index])
                            dma_bytes[words['h514] - 'h1000 + index] = peer_data[index];
                        words['h510][18:0] = 19'(int'(words['h510][18:0]) - peer_data.size());
                    end else
                        words['h510] &= ~32'h7ffff;
                    words[addr][31] = 0;
                end
            end
            'h804: begin
                words[addr] = value;
                if (!value[1])
                    words['h014] |= 'h3000;
            end
            'h920: begin
                words[addr] = value;
                if (complete && value[31]) begin
                    words['h928] = 1;
                    words['h930] &= ~32'h7ffff;
                    words[addr][31] = 0;
                end
            end
            'hb20: begin
                words[addr] = value;
                if (complete && value[31]) begin
                    words['hb28] = 1;
                    foreach (peer_data[index])
                        dma_bytes[words['hb34] - 'h1000 + index] = peer_data[index];
                    words['hb30][18:0] = 19'(int'(words['hb30][18:0]) - peer_data.size());
                    words[addr][31] = 0;
                end
            end
            default: words[addr] = value;
        endcase
    endfunction
endclass

class fixture_frontdoor extends uvm_reg_frontdoor;
    dwc2_fixture model;
    int unsigned addr;

    function new(dwc2_fixture model, int unsigned addr);
        super.new("fixture_frontdoor");
        this.model = model;
        this.addr = addr;
    endfunction

    task body();
        if (rw_info.get_kind() == UVM_WRITE)
            model.put(addr, 32'(rw_info.get_value()));
        else
            rw_info.set_value(model.words[addr]);
        rw_info.set_status(UVM_IS_OK);
    endtask
endclass

class fixture_memory_frontdoor extends uvm_reg_frontdoor;
    dwc2_fixture model;

    function new(dwc2_fixture model);
        super.new("fixture_memory_frontdoor");
        this.model = model;
    endfunction

    task body();
        int unsigned index;
        index = int'(rw_info.get_offset());
        if (rw_info.get_kind() == UVM_WRITE)
            model.dma_bytes[index] = byte'(rw_info.get_value());
        else
            rw_info.set_value(model.dma_bytes[index]);
        rw_info.set_status(UVM_IS_OK);
    endtask
endclass

function void dwc2_fixture::build(bit host);
    int unsigned offsets[] = '{
      'h008,'h00c,'h010,'h014,'h018,'h024,'h028,'h040,'h044,'h048,'h04c,'h050,'h100,'h104,
      'h400,'h404,'h418,'h440,'h500,'h504,'h508,'h50c,'h510,'h514,
      'h800,'h804,'h808,'h810,'h814,'h81c,'h900,'hb00,'h920,'h928,'h930,'h934,'hb20,'hb28,'hb30,'hb34
    };
    fixture_register register_handle;
    fixture_frontdoor frontdoor;
    fixture_memory_frontdoor memory_frontdoor;

    default_map = create_map("map", 'h1000, 4, UVM_LITTLE_ENDIAN, 1);
    foreach (offsets[index]) begin
        words[offsets[index]] = 0;
        register_handle = new($sformatf("reg_%h", offsets[index]));
        register_handle.configure(this);
        register_handle.build();
        frontdoor = new(this, offsets[index]);
        default_map.add_reg(register_handle, offsets[index], "RW", 0, frontdoor);
    end
    memory = new("memory", 4096, 8, "RW", UVM_NO_COVERAGE);
    memory.configure(this);
    memory_frontdoor = new(this);
    default_map.add_mem(memory, 'h2000, "RW", 0, memory_frontdoor);
    lock_model();
    words['h010] = 'h80000000;
    words['h014] = host ? 1 : 0;
    words['h040] = 'h4f54294a;
    words['h048] = (1 << 19) | (7 << 14) | (7 << 10) | (1 << 8) | (1 << 6) | (2 << 3);
    words['h04c] = (1024 << 16) | (6 << 4) | 8;
    words['h050] = (1 << 26) | (1 << 25);
    words['h440] = 1;
    words['h104] = 128 << 16;
endfunction

class fixture_transfer_req extends dw_usb_transfer_req;
    dw_usb_controller_types::role_e role;
    constraint cst_case {
        channel == 0;
        tx_fifo == 0;
        pid == dw_usb_controller_types::DATA0;
        transfer_type == dw_usb_controller_types::BULK;
        length_bytes inside {[17:31]};
        if (role == dw_usb_controller_types::HOST)
            endpoint_addr inside {['h81:'h87]};
        else
            endpoint_addr == 'h01;
    }

    function new(string name = "fixture_transfer_req");
        super.new(name);
    endfunction
endclass

class smoke_test extends uvm_test;
    `uvm_component_utils(smoke_test)
    dw_usb_agent host_agent, device_agent;
    dwc2_fixture host_hw, device_hw;

    function new(string name, uvm_component parent);
        super.new(name, parent);
    endfunction

    function void attach(dw_usb_agent agent, dwc2_fixture hardware, dw_usb_controller_types::role_e role);
        agent.settings.regmodel = hardware;
        agent.settings.map = hardware.default_map;
        agent.settings.dma_memory = hardware.memory;
        agent.settings.dma_map = hardware.default_map;
        agent.settings.dma_memory_base = 'h1000;
        agent.settings.id_mask = 'hffff0000;
        agent.settings.expected_id = 'h4f540000;
        agent.settings.cfg.role = role;
        agent.settings.phy_clock_hz = 60_000_000;
        agent.settings.poll_limit = 3;
    endfunction

    function void build_phase(uvm_phase phase);
        super.build_phase(phase);
        host_hw = new("host_hw");
        host_hw.build(1);
        device_hw = new("device_hw");
        device_hw.build(0);
        host_agent = dw_usb_agent::type_id::create("host_agent", this);
        device_agent = dw_usb_agent::type_id::create("device_agent", this);
        attach(host_agent, host_hw, dw_usb_controller_types::HOST);
        attach(device_agent, device_hw, dw_usb_controller_types::DEVICE);
    endfunction

    task run_phase(uvm_phase phase);
        dw_usb_host_init_rsp host_rsp;
        dw_usb_device_init_rsp device_rsp;
        dw_usb_transfer_req xfer;
        dw_usb_transfer_rsp transfer_rsp;
        dw_usb_finish_dma_rsp finish_rsp;
        dw_usb_host_set_address_req address;
        dw_usb_host_set_address_rsp address_rsp;
        dw_usb_receive_test_req receive_req;
        fixture_transfer_req rx;
        dw_usb_host_bulk_dma_rsp receive_rsp;
        dw_usb_device_enum_dma_rsp enum_rsp;
        uvm_status_e run_status;
        int count;
        int unsigned seed;

        phase.raise_objection(this);
        if (!$value$plusargs("fixture_seed=%d", seed))
            $fatal(1,"fixture_seed required");
        host_agent.settings.expected_id = 'h12340000;
        host_agent.sqr.host_init(host_rsp);
        assert (host_rsp.status == UVM_NOT_OK && host_hw.writes == 0) else $fatal(1,"ID failure took effect");
        host_agent.settings.expected_id = 'h4f540000;
        host_agent.sqr.host_init(host_rsp);
        assert (host_rsp.status == UVM_IS_OK && host_rsp.actual_id == 'h4f54294a)
            else $fatal(1,"Host init status=%s readback=%h", host_rsp.status.name(), host_rsp.actual_id);
        assert ((host_hw.reset_hold - 50.0)**2 < 1e-10 && host_hw.words['h404] == 7499)
            else $fatal(1,"Root port timing or frame interval wrong");
        address = dw_usb_host_set_address_req::type_id::create("address");
        address.speed = dw_usb_controller_types::HIGH_SPEED;
        address.max_packet_bytes = 64;
        address.dma_bus_addr = 'h1000;
        address.capacity_bytes = 64;
        if (!address.randomize() with { channel == 0; }) $fatal(1,"Address randomization");
        host_agent.sqr.host_set_address(address, address_rsp);
        assert (address_rsp.status == UVM_IS_OK && address_rsp.device_addr == address.device_addr
            && host_hw.setup_count == 1 && host_hw.status_count == 1
            && host_hw.setup_bytes == '{0, 5, byte'(address.device_addr), 0, 0, 0, 0, 0})
            else $fatal(1,"SET_ADDRESS did not write the setup request and complete DATA1 IN status");
        xfer = dw_usb_transfer_req::type_id::create("xfer");
        xfer.dma_bus_addr = 'h1000;
        xfer.capacity_bytes = 512;
        xfer.max_transfer_bytes = 512;
        xfer.speed = dw_usb_controller_types::HIGH_SPEED;
        if (!xfer.randomize() with {
            endpoint_addr == 'h01;
            transfer_type == dw_usb_controller_types::BULK;
            pid == dw_usb_controller_types::DATA0;
            channel == 0;
            tx_fifo == 0;
            length_bytes inside {[17:31]};
        }) $fatal(1,"Valid HS bulk constraints unsolvable");
        host_agent.sqr.transfer(xfer, transfer_rsp);
        assert (transfer_rsp.status == UVM_IS_OK && transfer_rsp.transferred_bytes == xfer.length_bytes
                && host_hw.words['h514] == xfer.dma_bus_addr)
            else $fatal(1,"Host DMA response invalid");
        count = host_hw.writes;
        xfer.max_packet_bytes = 64;
        host_agent.sqr.transfer(xfer, transfer_rsp);
        assert (transfer_rsp.status == UVM_NOT_OK && host_hw.writes == count)
            else $fatal(1,"Invalid HS bulk MPS accepted");
        xfer.max_packet_bytes = 512;
        host_hw.complete = 0;
        host_agent.sqr.transfer(xfer, transfer_rsp);
        assert (transfer_rsp.status == UVM_NOT_OK) else $fatal(1,"DMA timeout was swallowed");
        host_hw.words['h508] = 3;
        host_hw.words['h510] &= ~32'h7ffff;
        host_agent.sqr.finish_dma(finish_rsp);
        assert (finish_rsp.status == UVM_IS_OK && finish_rsp.transferred_bytes == xfer.length_bytes)
            else $fatal(1,"Timed out DMA released ownership");
        receive_req = new();
        rx = new();
        rx.speed = dw_usb_controller_types::HIGH_SPEED;
        rx.dma_bus_addr = 'h1000;
        rx.capacity_bytes = 512;
        rx.max_transfer_bytes = 512;
        rx.role = dw_usb_controller_types::HOST;
        rx.srandom(seed);
        receive_req.transfer = rx;
        host_hw.words['h500][31] = 0;
        host_hw.complete = 1;
        for (int trial = 0; trial < 4; trial++) begin
            if (!rx.randomize() || !receive_req.sample(seed + 32'(trial)))
                $fatal(1,"Host receive randomization failed");
            host_hw.peer_data = receive_req.expected;
            $display("DW_USB_HOST_VECTOR endpoint=%h length=%0d first=%h",
                rx.endpoint_addr, rx.length_bytes, receive_req.expected[0]);
            host_agent.sqr.run_test("host_bulk_dma", receive_req, run_status);
            assert (run_status == UVM_IS_OK) else $fatal(1,"Valid peer payload did not pass");
        end
        receive_req.expected[5] ^= 'h01;
        host_agent.sqr.host_bulk_dma(receive_req, receive_rsp);
        assert (receive_rsp.status == UVM_NOT_OK && receive_rsp.mismatch_index == 5)
            else $fatal(1,"Payload mismatch was not detected");
        device_agent.sqr.device_init(device_rsp);
        assert (device_rsp.status == UVM_IS_OK && device_hw.words['h900] == 'h8000
                && device_hw.words['hb00] == 'h8000 && device_hw.words['h014] == 0)
            else $fatal(1,"Device init sequence invalid");
        xfer.endpoint_addr = 'h81;
        xfer.tx_fifo = 1;
        xfer.length_bytes = 128;
        device_agent.sqr.transfer(xfer, transfer_rsp);
        assert (transfer_rsp.status == UVM_IS_OK && transfer_rsp.transferred_bytes == 128
                && device_hw.words['h934] == 'h1000)
            else $fatal(1,"Device DMA response invalid");
        rx.role = dw_usb_controller_types::DEVICE;
        if (!rx.randomize() || !receive_req.sample(seed + 1))
            $fatal(1,"Device receive randomization failed");
        device_hw.peer_data = receive_req.expected;
        device_agent.sqr.device_enum_dma(receive_req, enum_rsp);
        assert (enum_rsp.status == UVM_IS_OK && enum_rsp.transferred_bytes == receive_req.expected.size())
            else $fatal(1,"Device OUT peer payload did not pass");
        foreach (receive_req.expected[index])
            receive_req.expected[index] ^= 'h01;
        device_agent.sqr.device_enum_dma(receive_req, enum_rsp);
        assert (enum_rsp.status == UVM_NOT_OK && enum_rsp.mismatch_index == 0)
            else $fatal(1,"Device OUT mismatch was not detected");
        for (int speed = 1; speed <= 2; speed++) begin
            host_hw.words['h440][18:17] = 2'(speed);
            host_agent.sqr.host_init(host_rsp);
            assert (host_rsp.status == UVM_IS_OK && host_hw.words['h404] == 59999)
                else $fatal(1,"FS/LS Host timing incorrect");
            address.speed = dw_usb_controller_types::speed_e'(speed);
            address.max_packet_bytes = speed == 1 ? 64 : 8;
            host_agent.sqr.host_set_address(address, address_rsp);
            assert (address_rsp.status == UVM_IS_OK) else $fatal(1,"FS/LS control failed");
            xfer.speed = dw_usb_controller_types::speed_e'(speed);
            if (speed == 2 && xfer.randomize() with {
                transfer_type == dw_usb_controller_types::BULK;
            }) $fatal(1,"LS Bulk constraint accepted");
        end
        $display("DW_USB_DWC2_HOST_DEVICE_RAL_PASS");
        phase.drop_objection(this);
    endtask
endclass

module smoke_top;
    initial run_test("smoke_test");
endmodule
