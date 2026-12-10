"""Validate DW SPI's generated feature matrix and 1x software CS routing."""

from itertools import product
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from check_template_pruning import ROOT, renderer
from check_sv_declaration_ownership import TOKEN


FAMILY = ROOT / "src/sv/agent/dw_spi"
KIT = "component/kit_sequencer.sv"
OP = "sequence/operation/transfer/op.sv"
ACCESS = "core/register_access.sv"
FIFO_WORD = "sequence/operation/fifo_word/op.sv"
ADAPTER = "model/flash_command_adapter.sv"
DMA_TEST = "sequence/test/dma.sv"
RW_TEST = "sequence/test/rw.sv"
SPEED_TEST = "sequence/test/speed.sv"
SOFTWARE_CS = re.compile(r"\b(?:SOFTWARE_CS|software_chip_select|set_chip_select)\b")
SELECT = "p_sequencer.set_chip_select(rq.cs_id, 1'b1);"
RELEASE = "p_sequencer.set_chip_select(rq.cs_id, 1'b0);"


def verify_operation_layout(paths: set[str], *, suffix: str = ".sv") -> None:
    """Enforce one request, response and sequence source per operation."""
    root = "sequence/operation/"
    operations: dict[str, set[str]] = {}
    loose: list[str] = []
    for path in sorted(paths):
        if not path.startswith(root):
            continue
        parts = path[len(root):].split("/")
        if len(parts) != 2:
            loose.append(path)
        else:
            operations.setdefault(parts[0], set()).add(parts[1])
    required = {f"{name}{suffix}" for name in ("req", "rsp", "op")}
    malformed = {name: sorted(files) for name, files in operations.items() if files != required}
    if loose or malformed or not operations:
        raise ValueError(f"operation layout must use req/rsp/op triplets: loose={loose}, invalid={malformed}")


CLASS = re.compile(r"\bclass\s+(\w+)\b.*?;(?P<body>.*?)\bendclass\b", re.S)
METHOD = re.compile(
    r"\b(?P<flags>(?:(?:extern|protected|local|static|virtual|pure)\s+)*)"
    r"(?P<kind>function|task)\s+(?:(?![;()]).)*?\b(?P<name>\w+)\s*\(",
    re.S,
)
PARAMETER = re.compile(r"\b(\w+)\s*(?:\[[^\]]*\]\s*)*$")


def public_methods(files: dict[str, str]) -> dict[str, dict[str, set[str]]]:
    """Validate generated class declarations and report the public surface."""
    public: dict[str, dict[str, set[str]]] = {}
    for path, source in files.items():
        if not path.endswith(".sv"):
            continue
        # Keep offsets so documentation comments can be checked in the original text.
        code = TOKEN.sub(
            lambda item: re.sub(r"[^\n]", " ", item[0]) if item.lastgroup == "ignored" else item[0],
            source,
        )
        for declaration in CLASS.finditer(code):
            owner = declaration[1]
            names = public.setdefault(owner, {})
            start = declaration.start("body")
            for method in METHOD.finditer(declaration["body"]):
                name, kind = method["name"], method["kind"]
                flags = set(method["flags"].split())
                label = f"{path}: {owner}::{name}"
                if name == "new":
                    continue
                if "extern" not in flags:
                    raise ValueError(f"{label}: class method requires extern")
                preceding = source[:start + method.start()].rstrip(" \t")
                if not re.search(r"(?://[^\n]+|/\*(?:(?!\*/)[\s\S])+\*/)\n$", preceding):
                    raise ValueError(f"{label}: prototype requires an adjacent comment")
                if not re.search(rf"\b{kind}\s+[^;()]*?\b{owner}\s*::\s*{name}\s*\(", code):
                    raise ValueError(f"{label}: missing external implementation")
                if "local" in flags:
                    raise ValueError(f"{label}: internal method must use protected")
                if "protected" not in flags:
                    args = declaration["body"][method.end():].split(");", 1)[0].strip()
                    parameters = set()
                    for argument in args.split(",") if args else ():
                        parameter = PARAMETER.search(argument.split("=", 1)[0].strip())
                        if parameter is None:
                            raise ValueError(f"{label}: unrecognized parameter declaration")
                        parameters.add(parameter[1])
                    names[name] = parameters
    return public


def check_method_controls() -> int:
    source = """class fixture;
    // Runs one request.
    extern task run();
    // Builds the request before execution.
    extern protected function void setup();
endclass
task fixture::run(); setup(); endtask
function void fixture::setup(); endfunction
"""
    if public_methods({"fixture.sv": source}) != {"fixture": {"run": set()}}:
        raise ValueError("method checker did not honor the public boundary")
    for old, new, error in (
        ("extern task run();", "task run(); endtask", "requires extern"),
        ("// Runs one request.\n", "", "requires an adjacent comment"),
        ("task fixture::run();", "task fixture::other();", "missing external implementation"),
        ("extern protected function", "extern local function", "must use protected"),
    ):
        try:
            public_methods({"fixture.sv": source.replace(old, new, 1)})
        except ValueError as exc:
            if error in str(exc):
                continue
            raise
        raise ValueError(f"method checker accepted violation: {error}")
    return 4


def verify_api_document(source: str, compiled: dict[tuple[str, str], set[str]]) -> None:
    """Require exact public method coverage, including conditional methods."""
    entries = re.findall(r"^\| `(\w+)` \| `(\w+)` \| (\S[^\n]*?) \|$", source, re.M)
    documented = {(owner, method) for owner, method, _ in entries}
    if len(entries) != len(documented):
        raise ValueError("duplicate public method documentation")
    if documented != compiled.keys():
        raise ValueError(
            f"public API documentation mismatch: missing={sorted(compiled.keys() - documented)}, "
            f"nonpublic={sorted(documented - compiled.keys())}"
        )
    host_lines = [line for line in source.splitlines() if line.startswith("`host_args` ")]
    for owner, method, detail in entries:
        if owner == "kit_sequencer" and "host_args" in detail:
            detail += " " + " ".join(host_lines)
        words = set(re.findall(r"\b\w+\b", detail))
        if missing := compiled[owner, method] - words:
            raise ValueError(f"{owner}::{method}: undocumented parameters {sorted(missing)}")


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
    if files[ADAPTER].count("extern function dw_spi_flash_command create_memory_command(") != 1:
        raise ValueError("missing shared memory command owner")
    if any(prepare.count(call) != 1 for call in (
        "adapter.create_memory_command(cfg, is_read)", "adapter.populate_transfer_req(",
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
    for name in re.findall(r"^\s*extern\s+(?:protected\s+)?task\s+(\w+)\s*\(", access, re.M):
        if not re.search(rf"\.\s*{name}\s*\(", callers) and len(re.findall(rf"\b{name}\s*\(", access)) <= 2:
            raise ValueError(f"unused register-access task: {name}")

    if re.search(r"\.DR\d+\s*\.\s*(?:read|write)\s*\(", access) or any(
        call not in subprogram(access, name)
        for call, name in (("data_register.read(", "read_word_from_dr"), ("target.write(", "write_word_to_dr"))
    ):
        raise ValueError("FIFO access must use the selected DR handle")
    raw = subprogram(files[FIFO_WORD], "body")
    if any(text not in raw for text in (
        "access.select_data_register(req.dr_index)",
        "access.read_word_from_dr(rsp.read_data, rsp.ok, req.timeout_polls);",
        "access.write_word_to_dr(req.write_data, rsp.ok, req.timeout_polls);",
    )) or re.search(r"\.(?:scoreboard|apply_configuration|set_chip_select)\b", raw):
        raise ValueError("raw FIFO sequence must only transfer one selected word")
    if "data = reg_data[31:0];" not in subprogram(access, "read_word_from_dr"):
        raise ValueError("raw FIFO read must preserve all 32 bits")
    select = subprogram(access, "select_data_register", "function")
    if not re.search(r"if \(data_register == null\)\s+report_fatal\(", select):
        raise ValueError("missing DR register must be fatal")
    transfer = subprogram(files[OP], "body")
    if ('get_reg_by_name($sformatf("DR%0d", dr_index))' not in select
            or "data_register = rm.DR0;" not in select
            or not re.search(r"!register_access\.select_data_register\(rq\.dr_index, rq\.control_on_dr0\)\) begin"
                             r"\s*rs\.ok = 1'b0;\s*rsp = rs;\s*return;.*?\.apply_configuration\(", transfer, re.S)
            or "op_req.dr_index = cfg.dr_index;" not in files[ADAPTER]):
        raise ValueError("transfer must resolve the requested DR before programming hardware")
    pio = subprogram(files[OP], "write_pio_stream_under_cs")
    if any(text not in source for text, source in (
        ("control_register = control_on_dr0 ? rm.DR0 : data_register;", select),
        ("target = is_control ? control_register : data_register;", subprogram(access, "write_word_to_dr")),
        ("i < control_count", subprogram(access, "write_items_to_dr")),
        ("control_count = dr_items.size();\n    if (include_payload)", files[OP]),
        ('prefill_items, "pio_prefill_before_cs", ok, control_count);', pio),
        ('remaining_items, "pio_remaining_under_cs", ok, control_count - prefill_count);', pio),
    )) or pio.count("activate_transfer_cs(") != 1:
        raise ValueError("control window must remain distinct across one CS transaction")

    if any(re.search(r"\.\s*scoreboard\b", files[path]) for path in (
        KIT, OP, "sequence/flow/flash_read.sv", "sequence/flow/flash_write.sv",
        "sequence/flow/flash_enable_qe.sv",
    )):
        raise ValueError("ordinary flash transfers must not access the scoreboard")
    for name in ("flash_read", "flash_write", "rw_test"):
        kit = subprogram(files[KIT], name)
        if "int dr_index = 0" not in kit or "seq.configuration.dr_index = dr_index;" not in kit:
            raise ValueError(f"{name} must expose and forward the DR index")
        if "bit control_on_dr0 = 1'b0" not in kit or "seq.configuration.control_on_dr0 = control_on_dr0;" not in kit:
            raise ValueError(f"{name} must forward the opt-in control window")
    wren = files["sequence/flow/flash_write_enable.sv"]
    qe = files["sequence/flow/flash_enable_qe.sv"]
    if ("write_enable_flash_command::type_id::create(" not in wren or "super.body();" not in qe
            or "flash_write_enable_seq::type_id::create(" not in files["sequence/flow/flash_write.sv"]
            or "write_enable_flash_command::type_id::create(" in qe):
        raise ValueError("WREN and QE must reuse the independent write-enable sequence")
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
    request = files["model/transfer_request.sv"]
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
    templates = {p.relative_to(FAMILY).as_posix() for p in FAMILY.rglob("*") if p.is_file()}
    verify_operation_layout(templates, suffix=".sv.j2")
    for broken in (
        templates | {"sequence/operation/helper.sv.j2"},
        templates | {"sequence/operation/fifo_word/helper.sv.j2"},
        templates | {"sequence/operation/fifo_word/extra.md"},
        templates - {"sequence/operation/fifo_word/rsp.sv.j2"},
    ):
        try:
            verify_operation_layout(broken, suffix=".sv.j2")
        except ValueError:
            continue
        raise ValueError("operation layout checker accepted a malformed directory")
    render = renderer()
    reports = {}
    rejected = 4 + check_method_controls()
    api: dict[tuple[str, str], set[str]] = {}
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
            verify_operation_layout(set(files))
            verify(files, software_cs, byte_reorder, dma)
            for owner, methods in public_methods(files).items():
                for method_name, parameters in methods.items():
                    api.setdefault((owner.removeprefix("dw_spi_"), method_name), set()).update(parameters)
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
                    (ACCESS, "    extern task write_items_to_dr(",
                     "    extern task dead_helper();\n    extern task write_items_to_dr(",
                     "unused register-access task: dead_helper"),
                    (ACCESS, "target.write(", "rm.DR0.write(", "FIFO access must use the selected DR handle"),
                    (ACCESS, "data = reg_data[31:0];", "data = reg_data[7:0];", "raw FIFO read must preserve all 32 bits"),
                    (FIFO_WORD, "access.select_data_register(req.dr_index)", "access.select_data_register(0)",
                     "raw FIFO sequence must only transfer one selected word"),
                    (OP, "select_data_register(rq.dr_index, rq.control_on_dr0)", "select_data_register(0)",
                     "resolve the requested DR before programming hardware"),
                    (OP, "ok, control_count - prefill_count);", "ok, 0);",
                     "control window must remain distinct across one CS transaction"),
                    (KIT, "seq.configuration.control_on_dr0 = control_on_dr0;", "seq.configuration.control_on_dr0 = 0;",
                     "must forward the opt-in control window"),
                    ("sequence/flow/flash_enable_qe.sv", "super.body();", "ok = 1'b1;",
                     "WREN and QE must reuse the independent write-enable sequence"),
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
    reference = (FAMILY / "api.md").read_text(encoding="utf-8")
    verify_api_document(reference, api)
    for broken in (
        re.sub(r"^\| `agent` \| `build_phase` \| [^\n]*\n", "", reference, count=1, flags=re.M),
        reference + "\n| `mem` | `ensure_size` | Internal helper. |\n",
        reference.replace("`timeout_cycles, ok`", "`ok`", 1),
    ):
        try:
            verify_api_document(broken, api)
        except ValueError:
            rejected += 1
            continue
        raise ValueError("documentation checker accepted incorrect API coverage")
    print(json.dumps(dict(passed=True, family=FAMILY.relative_to(ROOT).as_posix(),
                          profiles=reports, rejected_controls=rejected)))


if __name__ == "__main__":
    main()
