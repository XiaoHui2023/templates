"""Validate DW SPI's generated feature matrix and 1x software CS routing."""

from itertools import product
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from check_template_pruning import ROOT, renderer


FAMILY = ROOT / "src/sv/agent/dw_spi"
KIT = "component/kit_sequencer.sv"
OP = "sequence/operation/transfer/op.sv"
ACCESS = "core/register_access.sv"
ADAPTER = "sequence/flow/flash_command_adapter.sv"
DMA_TEST = "sequence/test/dma.sv"
RW_TEST = "sequence/test/rw.sv"
SPEED_TEST = "sequence/test/speed.sv"
SOFTWARE_CS = re.compile(r"\b(?:SOFTWARE_CS|software_chip_select|set_chip_select)\b")
SELECT = "p_sequencer.set_chip_select(rq.cs_id, 1'b1);"
RELEASE = "p_sequencer.set_chip_select(rq.cs_id, 1'b0);"


def subprogram(source: str, name: str, keyword: str = "task") -> str:
    """Return the generated subprogram body including its declaration."""
    match = re.search(rf"^\s*{keyword} [^;\n]*\b{name}\(.*?\bend{keyword}\b", source, re.M | re.S)
    if match is None:
        raise ValueError(f"missing {keyword}: {name}")
    return match.group()


def verify_configuration_only(files: dict[str, str], dma: str) -> None:
    """Require one shared request path and a register-only side-effect boundary."""
    kit = files[KIT]
    prepare = subprogram(kit, "configure_flash")
    factory = subprogram(kit, "create_host_configuration", "function")
    if not re.search(r"extern protected function [^;\n]*create_host_configuration\(", kit):
        raise ValueError("host configuration factory must stay internal")
    if not re.search(r"configure_flash\(bit is_read = 1'b1,\s+int length = [1-9]\d*,"
                     r"\s+bit \[31:0\] address = '0,", prepare):
        raise ValueError("configure_flash requires explicit scalar defaults")
    entries = ("flash_read", "flash_write", "rw_test") + (("dma_test",) if dma != "off" else ())
    for name in (*entries, "configure_flash"):
        if subprogram(kit, name).count("create_host_configuration(") != 1:
            raise ValueError(f"{name} must use the shared host configuration factory")
    if kit.count(".randomize() with") != 1 or ".randomize() with" not in factory:
        raise ValueError("duplicated kit host configuration policy")
    for path in ("flash_read", "flash_write"):
        flow = files[f"sequence/flow/{path}.sv"]
        if flow.count("adapter.create_memory_command(") != 1 or "case (cfg.speed_multiplier)" in flow:
            raise ValueError(f"{path} must use the shared memory command adapter")
    if files[ADAPTER].count("function dw_spi_flash_command create_memory_command(") != 1:
        raise ValueError("missing shared memory command owner")
    if any(prepare.count(call) != 1 for call in (
        "adapter.create_memory_command(cfg, is_read)", "adapter.create_transfer_req(",
        "init_registers(transfer_req);",
    )):
        raise ValueError("configure_flash must build and apply exactly one request")
    init = files["sequence/operation/init_registers/op.sv"]
    apply = subprogram(files[ACCESS], "apply_configuration")
    for block in (prepare, subprogram(kit, "init_registers"), init, apply):
        if re.search(r"\b(?:transfer_seq|dw_spi_transfer_seq|flash_enable_qe_seq|"
                     r"scoreboard|DR0|set_chip_select|select_hardware_chip|start_external_dma)\b", block):
            raise ValueError("configuration-only path has a transfer side effect")
    if "register_access.apply_configuration(rsp.cfg);" not in init or "rm.SER.SER.set(0);" not in apply:
        raise ValueError("configuration-only path must apply registers with SER clear")


def verify_write_data_path(files: dict[str, str]) -> None:
    rw = subprogram(files[RW_TEST], "body")
    if len(re.findall(r"\brandomize\s*\(\s*write_data\s*\)", rw)) != 1:
        raise ValueError("rw_test must own the empty write payload fallback")
    if not re.search(r"read_data\s*=\s*rd_seq\.data\s*;.*?"
                     r"ok\s*=\s*p_sequencer\.scoreboard\.check_actual_read\(\s*address\s*,\s*read_data\s*,", rw, re.S):
        raise ValueError("rw_test must compare data from the read sequence")
    if "bit check_scoreboard = 1'b1;" not in files[RW_TEST]:
        raise ValueError("rw_test must compare data by default")
    speed = subprogram(files[SPEED_TEST], "run_mode")
    if not re.search(r"rw_test_seq::type_id::create\(.*?rw_seq\.start\(p_sequencer\);\s*mode_ok = rw_seq\.ok;", speed, re.S):
        raise ValueError("speed_test must propagate the shared readback result")
    mode_body = subprogram(files[SPEED_TEST], "body")
    runs = re.findall(r"\brun_mode\([^;]+;", mode_body)
    if not runs or len(runs) != len(re.findall(
        r"\brun_mode\([^;]+;\s*if \(!mode_ok\) begin\s*ok = 1'b0;[^;]+?\breturn;", mode_body, re.S,
    )):
        raise ValueError("speed_test must stop on a failed readback")
    if any(re.search(r"\.check_scoreboard\s*=", files[path]) for path in (SPEED_TEST, DMA_TEST) if path in files):
        raise ValueError("composed tests must not override shared readback comparison")
    if DMA_TEST not in files:
        return
    dma = subprogram(files[DMA_TEST], "body")
    if re.search(r"\brandomize\s*\(\s*write_data\s*\)", dma):
        raise ValueError("dma_test duplicates the rw_test write payload fallback")
    if not re.search(r"rw_seq\.write_data\s*=\s*write_data\s*;.*?"
                     r"rw_seq\.start\(p_sequencer\)\s*;\s*write_data\s*=\s*rw_seq\.write_data\s*;"
                     r"\s*ok\s*=\s*rw_seq\.ok\s*;", dma, re.S):
        raise ValueError("dma_test must forward the payload and propagate rw_test status")


def verify_fifo_and_scoreboard_ownership(files: dict[str, str]) -> None:
    access = files[ACCESS]
    callers = "\n".join(text for path, text in files.items() if path != ACCESS)
    for name in re.findall(r"^\s*task\s+(\w+)\s*\(", access, re.M):
        if not re.search(rf"\.\s*{name}\s*\(", callers) and len(re.findall(rf"\b{name}\s*\(", access)) == 1:
            raise ValueError(f"unused register-access task: {name}")

    if re.search(r"\.DR\d+\s*\.\s*(?:read|write)\s*\(", access) or any(
        f"data_register.{action}(" not in subprogram(access, name)
        for action, name in (("read", "read_dr_to_payload"), ("write", "write_items_to_dr"))
    ):
        raise ValueError("FIFO access must use the selected DR handle")
    select = subprogram(access, "select_data_register", "function")
    if not re.search(r"if \(data_register == null\)\s+report_fatal\(", select):
        raise ValueError("missing DR register must be fatal")
    transfer = subprogram(files[OP], "body")
    if ('get_reg_by_name($sformatf("DR%0d", dr_index))' not in select
            or "data_register = rm.DR0;" not in select
            or not re.search(r"!register_access\.select_data_register\(rq\.dr_index\)\) begin"
                             r"\s*rs\.ok = 1'b0;\s*rsp = rs;\s*return;.*?\.apply_configuration\(", transfer, re.S)
            or "op_req.dr_index = cfg.dr_index;" not in files[ADAPTER]):
        raise ValueError("transfer must resolve the requested DR before programming hardware")

    if any(re.search(r"\.\s*scoreboard\b", files[path]) for path in (
        KIT, OP, "sequence/flow/flash_read.sv", "sequence/flow/flash_write.sv",
        "sequence/flow/flash_enable_qe.sv",
    )):
        raise ValueError("ordinary flash transfers must not access the scoreboard")
    for name in ("flash_read", "flash_write"):
        kit = subprogram(files[KIT], name)
        if "int dr_index = 0" not in kit or "seq.configuration.dr_index = dr_index;" not in kit:
            raise ValueError(f"{name} must expose and forward the DR index")
    read = subprogram(files[KIT], "flash_read")
    if "output bit [7:0] data[$]" not in read or not re.search(r"if \(seq\.ok\)\s+data = seq\.data;", read):
        raise ValueError("flash_read must return actual data after success")
    flow = files["sequence/flow/flash_read.sv"]
    if "data = op_rsp.read_data;" not in flow or "if (ok && data.size() != length)" not in flow:
        raise ValueError("read flow must validate the length of actual data without scoreboard")
    rw = subprogram(files[RW_TEST], "body")
    if (not re.search(r"else if \(check_scoreboard\)\s+ok = p_sequencer\.scoreboard\.record_expected_write\(", rw)
            or not re.search(r"if \(ok && check_scoreboard\) begin.*?\.scoreboard\.check_actual_read\(", rw, re.S)):
        raise ValueError("rw_test must explicitly control mirror recording and comparison")


def verify(files: dict[str, str], software_cs: bool, byte_reorder: bool, dma: str) -> None:
    """Verify coverage and feature ownership in one generated profile."""
    listed = files["all.f"].splitlines()
    if len(listed) != len(set(listed)) or set(files) != {"all.f", *listed}:
        raise ValueError("all.f and generated source inventory disagree")
    if (DMA_TEST in files) != (dma != "off"):
        raise ValueError("DMA test presence disagrees with DMA mode")
    for path, source in files.items():
        if not source.strip() or re.search(r"\n[ \t]*\n[ \t]*\n", source):
            raise ValueError(f"empty or excessively spaced output: {path}")
    source = "\n".join(files.values())
    if bool(SOFTWARE_CS.search(source)) != software_cs:
        raise ValueError("software CS disabled-path isolation failed")
    if bool(re.search(r"\breorder_bytes\b", source)) != byte_reorder:
        raise ValueError("byte ordering disabled-path isolation failed")

    kit = files[KIT]
    for name in ("flash_write", "flash_read", "rw_test", "speed_test", "dma_test", "configure_flash"):
        signatures = re.findall(r"\btask (?:dw_spi_kit_sequencer::)?" + name + r"\((.*?)\);", kit, re.S)
        if name == "dma_test" and dma == "off":
            if signatures:
                raise ValueError("DMA kit API leaked")
            continue
        normalized = {" ".join(signature.split()) for signature in signatures}
        if len(signatures) != 2 or len(normalized) != 1:
            raise ValueError(f"kit declaration and definition disagree: {name}")
        if ("bit software_chip_select = 1'b0" in signatures[0]) != (software_cs and name != "dma_test"):
            raise ValueError(f"incorrect software CS argument: {name}")
    verify_configuration_only(files, dma)
    verify_write_data_path(files)
    verify_fifo_and_scoreboard_ownership(files)
    if not software_cs:
        return

    if kit.count("cs_control_mode == dw_spi_base_item::SOFTWARE_CS;") != 1:
        raise ValueError("kit chip-select constraint must have one owner")
    speed = files[SPEED_TEST]
    if "speed_value == 1 && software_chip_select ? SOFTWARE_CS : HARDWARE_CS" not in speed:
        raise ValueError("speed test must use software CS only at 1x")
    request = files["sequence/operation/transfer/req.sv"]
    if not re.search(
        r"if \(cs_control_mode == SOFTWARE_CS\)\s*\{"
        r"\s*host_mode == MASTER;\s*frame_mode == STANDARD;"
        r"\s*speed_multiplier == 1;\s*io_lanes == 1;",
        request,
    ):
        raise ValueError("software CS requires master 1x standard single-lane operation")
    op = files[OP]
    ser_start = "register_access.select_hardware_chip(cfg.ser);"
    ser_stop = "register_access.release_hardware_chip_selects();"
    if (op.count(SELECT) != 1 or op.count(RELEASE) != 1
            or not re.search(re.escape(SELECT) + r".*?" + re.escape(ser_start), op, re.S)
            or not re.search(re.escape(ser_stop) + r".*?" + re.escape(RELEASE), op, re.S)):
        raise ValueError("software CS must bracket native SER selection exactly once")


def main() -> None:
    """Render all combinations and reject deliberate feature and ordering defects."""
    render = renderer()
    reports = {}
    rejected = 0
    with TemporaryDirectory(prefix="dw-spi-generation-") as directory:
        root = Path(directory)
        for software_cs, byte_reorder, dma in product((False, True), (False, True), ("off", "internal", "external")):
            name = f"cs{int(software_cs)}-order{int(byte_reorder)}-{dma}"
            config = root / f"{name}.yaml"
            config.write_text(json.dumps(dict(software_cs=software_cs, byte_reorder=byte_reorder,
                                              internal_dma=dma == "internal", external_dma=dma == "external")),
                              encoding="utf-8")
            output = root / name
            subprocess.run([render, str(FAMILY), str(config), str(output)], cwd=ROOT,
                           capture_output=True, check=True, timeout=25)
            files = {p.relative_to(output).as_posix(): p.read_text(encoding="utf-8")
                     for p in output.rglob("*") if p.is_file()}
            verify(files, software_cs, byte_reorder, dma)
            reports[name] = len(files)
            if dma == "off" and not byte_reorder:
                controls = [
                    (files | {OP: files[OP].replace(SELECT, RELEASE)}, "bracket native SER") if software_cs else
                    (files | {KIT: files[KIT] + "\nextern task set_chip_select();\n"}, "disabled-path isolation"),
                ]
                if software_cs:
                    prepare = subprogram(files[KIT], "configure_flash")
                    controls.extend((
                        (files | {KIT: files[KIT].replace(prepare, prepare.replace(
                            "init_registers(transfer_req);", "init_registers(transfer_req);\n    scoreboard.clear();",
                        ))}, "configuration-only path has a transfer side effect"),
                        (files | {KIT: files[KIT].replace("seq.configuration = create_host_configuration(",
                                                         "seq.configuration = another_factory(", 1)},
                         "must use the shared host configuration factory"),
                    ))
            elif dma == "internal" and not software_cs and not byte_reorder:
                controls = [
                    (files | {DMA_TEST: files[DMA_TEST].replace("rw_seq.write_data = write_data;",
                        "if (write_data.size() == 0) void'(randomize(write_data));\n"
                        "    rw_seq.write_data = write_data;")}, "duplicates the rw_test write payload fallback"),
                    (files | {DMA_TEST: files[DMA_TEST].replace("ok = rw_seq.ok;", "ok = 1'b1;")},
                     "must forward the payload and propagate rw_test status"),
                    (files | {RW_TEST: files[RW_TEST].replace("address, read_data, \"rw_readback_actual\"",
                                                            "address, write_data, \"rw_readback_actual\"")},
                     "must compare data from the read sequence"),
                ]
                for path, old, new, expected in (
                    (ACCESS, "    task write_items_to_dr(", "    task dead_helper(); endtask\n    task write_items_to_dr(",
                     "unused register-access task: dead_helper"),
                    (ACCESS, "data_register.write(", "rm.DR0.write(", "FIFO access must use the selected DR handle"),
                    (OP, "select_data_register(rq.dr_index)", "select_data_register(0)",
                     "resolve the requested DR before programming hardware"),
                    (ACCESS, 'report_fatal("DW_SPI_REG", $sformatf("dr_index=',
                     'report_error("DW_SPI_REG", $sformatf("dr_index=', "missing DR register must be fatal"),
                    (RW_TEST, "bit check_scoreboard = 1'b1;", "bit check_scoreboard = 1'b0;",
                     "rw_test must compare data by default"),
                    (DMA_TEST, "rw_seq.start(p_sequencer);",
                     "rw_seq.check_scoreboard = 1'b0;\n    rw_seq.start(p_sequencer);",
                     "composed tests must not override shared readback comparison"),
                    (SPEED_TEST, "mode_ok = rw_seq.ok;", "mode_ok = 1'b1;",
                     "speed_test must propagate the shared readback result"),
                    (SPEED_TEST, "if (!mode_ok) begin", "if (1'b0) begin",
                     "speed_test must stop on a failed readback"),
                    (KIT, "data = seq.data;", "data.delete();", "flash_read must return actual data"),
                    (RW_TEST, "else if (check_scoreboard)", "else", "explicitly control mirror recording and comparison"),
                    ("sequence/flow/flash_read.sv", "data = op_rsp.read_data;",
                     "begin data = op_rsp.read_data; p_sequencer.scoreboard.clear(); end",
                     "ordinary flash transfers must not access the scoreboard"),
                ):
                    controls.append((files | {path: files[path].replace(old, new, 1)}, expected))
            else:
                controls = []
            for mutant, expected in controls:
                try:
                    verify(mutant, software_cs, byte_reorder, dma)
                except ValueError as error:
                    if expected not in str(error):
                        raise
                    rejected += 1
                else:
                    raise ValueError(f"negative control survived: {expected}")
    print(json.dumps(dict(passed=True, family=FAMILY.relative_to(ROOT).as_posix(),
                          profiles=reports, rejected_controls=rejected)))


if __name__ == "__main__":
    main()
