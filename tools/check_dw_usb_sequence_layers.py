"""Enforce the rendered DW USB sequencer, operation, flow, and test boundaries."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


from build_dw_usb import generate
from check_sv_comments import comment_issues


ROOT = Path(__file__).resolve().parents[1]
FAMILY = "src/sv/agent/dw_usb"
CONTRACT = "sequence.contract.json"
KIT = "component/kit_sequencer.sv"
SETTINGS = "model/settings.sv"
SEQUENCER = "component/sequencer.sv"
TEST_PREFIX = "gate_dw_usb_"
LAYER_FILES = {"operation": "op", "flow": "flow", "test": "test"}
CHILD_LAYERS = {"flow": {"operation", "flow"}, "test": {"flow", "operation"}}
TASK = re.compile(r"^task\s+(\w+)::(\w+)\s*\((.*?)\);(.*?)^endtask", re.M | re.S)
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


class LayerError(ValueError):
    """The rendered Agent violates its sequence contract."""


def require(condition: bool, message: str) -> None:
    """Reject a specific rule violation."""
    if not condition:
        raise LayerError(message)


def without_comments(text: str) -> str:
    """Keep executable content available to the structural checks."""
    return COMMENT.sub("", text)


def statements(body: str) -> list[str]:
    """Normalize each statement in the restricted kit task body."""
    return [" ".join(part.split()) for part in body.split(";") if part.strip()]


def verify_kit(source: str, prefix: str, sequences: dict) -> None:
    """Require one sequence launch per public shortcut, with typed request and response copying."""
    source = without_comments(source)
    expected = set(sequences) | {"run_test"}
    prototypes = re.findall(r"\bextern\s+task\s+(\w+)\s*\((.*?)\);", source, re.S)
    declared = [name for name, _ in prototypes]
    functions = re.findall(r"\bfunction\s+(\w+)\s*\(", source)
    methods = TASK.findall(source)
    require(set(declared) == expected and len(declared) == len(expected), "kit declarations differ from contract")
    require({name for owner, name, _, _ in methods if owner == f"{prefix}kit_sequencer"} == expected
            and len(methods) == len(expected) and functions == ["new"], "kit defines an unexpected entry")
    shell = TASK.sub("", source)
    require(not re.search(r"(?m)^\s*(?:virtual\s+)?task\b|\b(controller|reg_bus)\b", shell),
            "kit contains an unregistered task or a core handle")
    dispatcher = next((params, body) for _, name, params, body in methods if name == "run_test")
    signature = "input string name, input uvm_sequence_item req, output uvm_status_e status"
    require(" ".join(dispatcher[0].split()) == signature, "run_test signature differs")
    cases = ["status = UVM_NOT_OK; case (name)"]
    for name, entry in sequences.items():
        if entry["layer"] == "test":
            cases.append(
                f'"{name}": begin {prefix}{entry["request"]} typed_req; {prefix}{name}_rsp rsp; '
                f'if (req == null || !$cast(typed_req, req)) return; {name}(typed_req, rsp); '
                "status = rsp.status; end"
            )
    require(" ".join(dispatcher[1].split()) == " ".join(cases + ["default: return; endcase"]),
            "run_test must only dispatch registered typed tests")
    prototypes = [(name, params) for name, params in prototypes if name != "run_test"]
    methods = [method for method in methods if method[1] != "run_test"]
    for name, params in prototypes + [(name, params) for _, name, params, _ in methods]:
        names = re.findall(r"\b(\w+)\s*(?=,|$)", params.strip())
        require(names == sequences[name]["parameters"], f"{name}: named task parameters differ from contract")
    for _, name, params, body in methods:
        parts = statements(body)
        seq_types = [re.fullmatch(rf"{prefix}{name}_seq (\w+)", p) for p in parts]
        members = [m.group(1) for m in seq_types if m]
        require(len(members) == 1, f"{name}: expected a single typed sequence")
        var = members[0]
        initial = [
            f'{prefix}{name}_seq {var}',
            f'{var} = {prefix}{name}_seq::type_id::create("{var}")',
        ]
        if sequences[name].get("request"):
            initial.append(f"{var}.req = req")
        launch = f"{var}.start(this)"
        require(parts[:len(initial)] == initial and parts.count(launch) == 1, f"{name}: use one factory-created sequence")
        launch_at = parts.index(launch)
        expected_params = []
        if request := sequences[name].get("request"):
            expected_params.append(f"input {prefix}{request} req")
        if name != "reset_host_port":
            expected_params.append(f"output {prefix}{name}_rsp rsp")
        require(" ".join(params.split()) == ", ".join(expected_params), f"{name}: incorrect req/rsp type")
        require(launch_at == len(initial), f"{name}: kit can only forward a provided req")
        copies = {"rsp = " + var + ".rsp"} if name != "reset_host_port" else set()
        tail = parts[launch_at + 1:]
        if name == "reset_host_port":
            report = (f'if ({var}.rsp.status != UVM_IS_OK) '
                      f'`uvm_error("DW_USB_RESET", $sformatf("Host port reset failed: %s", {var}.rsp.status.name()))')
            require(tail == [report], "reset_host_port: report reset failure")
        else:
            require(len(tail) == len(copies) and set(tail) == copies,
                    f"{name}: kit can only forward outputs from rsp")


def verify_sequence(source: str, prefix: str, name: str, record: dict, layers: dict[str, str]) -> None:
    """Constrain a sequence to its own behavior or to declared lower-level sequences."""
    code = without_comments(source)
    require(not re.search(r"\bkit_sequencer\b|\w+_kit_sequencer\b|\$cast\s*\(", code),
            f"{name}: sequence cannot depend on kit")
    stage = record["layer"]
    base = "base_seq"
    require(re.search(rf"\bclass\s+{prefix}{name}_seq\s+extends\s+{prefix}{base}\s*#\(", code) is not None,
            f"{name}: unexpected sequence base")
    require(re.search(r"\buvm_config_db\b", code) is None, f"{name}: sequence cannot acquire its own core")
    body = TASK.findall(code)
    require(len(body) == 1 and not re.search(r"#\s*[\w(]|\b(?:uvm_reg|uvm_mem|UVM_FRONTDOOR)\b", body[0][3]),
            f"{name}: sequence body cannot own delays or register access")
    member_calls = re.findall(r"\b(\w+)\s*\.\s*(\w+)\s*\(", code)
    require(member_calls.count(("super", "new")) == 1, f"{name}: expected one base constructor call")
    member_calls.remove(("super", "new"))
    scope_calls = set(re.findall(r"\b(\w+)::(\w+)\s*\(", code))
    require(scope_calls <= {("type_id", "create"), (f"{prefix}{name}_seq", "body")},
            f"{name}: disallowed scope-qualified call")
    if stage == "operation":
        verify_operation(code, name, record["action"])
        return
    require(not re.search(r"\b(controller|reg_bus|read32|write32)\b|\bp_sequencer\s*\.\s*(?!settings\b)\w+", code),
            f"{name}: flow/test crossed the core boundary")
    child_types = dict((var, child) for child, var in re.findall(rf"\b{prefix}(\w+)_seq\s+(\w+)\s*;", code))
    launches = list(re.finditer(r"\b(\w+)\s*\.\s*start\s*\(\s*p_sequencer\s*,\s*this\s*\)", code))
    launch_vars = [match.group(1) for match in launches]
    require([call for call in member_calls if call[1] not in {"size"}] == [(var, "start") for var in launch_vars], f"{name}: children require parented starts")
    children = [child_types.get(var) for var in launch_vars]
    require(children == record["children"] and all(layers.get(child) in CHILD_LAYERS[stage] for child in children),
            f"{name}: child sequence order or layer differs from contract")
    for index, launch in enumerate(launches):
        stop = launches[index + 1].start() if index + 1 < len(launches) else len(code)
        tail = code[launch.end():stop]
        reply = rf"\brsp\.status\s*=\s*{launch.group(1)}\.rsp\.status;"
        require(re.search(reply, tail) is not None, f"{name}: preserve each child status")
        if index + 1 < len(launches):
            require(re.search(reply + r"(?:\s*rsp\.\w+\s*=\s*[^;]+;)*\s*if\s*\(rsp\.status != UVM_IS_OK\)\s*return;", tail) is not None,
                    f"{name}: stop before the next child on failure")



def verify_operation(code: str, name: str, action: str) -> None:
    calls = re.findall(r"\bp_sequencer\s*\.\s*controller\s*\.\s*(\w+)\s*\(", code)
    require(calls == [action], f"{name}: operation must call its owning controller action exactly once")
    require(re.search(r"\b(?:read32|write32|uvm_reg|uvm_mem|for|foreach|while)\b|#\s*\(?(?:\s*\d)", code) is None,
            f"{name}: operation includes bus, retry or timing logic")


def verify_naming_review(profile: dict, documentation: str) -> None:
    """Require a usage review for every documented field, type, and named argument."""
    signatures = profile["sequences"]
    names = {
        "class_prefix", "regmodel", "map", "cfg", "reset_us", "recovery_us", "poll_limit", "poll_us",
        "id_mask", "expected_id", "actual_id", "status", "endpoint_addr", "max_packet_bytes",
        "length_bytes", "capacity_bytes", "dma_bus_addr", "dma_map", "dma_memory", "dma_memory_base",
        "max_transfer_bytes", "fs_ep0_packet_bytes", "phy_clock_hz",
    }
    for name in names:
        require(f"`{name}`" in documentation, f"{name}: documented field drifted")
    for name, entry in signatures.items():
        parameters = entry["parameters"]
        signature = f"`{name}({', '.join(parameters)})`"
        require(signature in documentation, f"{name}: documented task signature drifted")
        names.update(parameters)
    reviews = profile.get("naming_review", {})
    require(set(reviews) == names, f"naming review coverage differs for {sorted(set(reviews) ^ names)}")
    for name, review in reviews.items():
        meaning = review.get("meaning")
        alternatives = review.get("alternatives")
        require(isinstance(meaning, str) and meaning.strip() and isinstance(alternatives, dict) and alternatives,
                f"{name}: naming review needs call-site meaning and alternatives")
        for candidate, rejection in alternatives.items():
            require(candidate != name and re.fullmatch(r"[a-z][a-z0-9_]*", candidate) is not None,
                    f"{name}: invalid naming alternative {candidate}")
            if rejection is None:
                require(len(name) <= len(candidate), f"{name}: shorter equivalent name {candidate}")
            else:
                require(isinstance(rejection, str) and rejection.strip(),
                        f"{name}: rejected name {candidate} needs a reason")


def naming_negative_controls(profile: dict, documentation: str) -> int:
    """Reject incomplete reviews, missed shorter equivalents, and stale documentation."""
    missing_review = deepcopy(profile)
    del missing_review["naming_review"]["id_mask"]
    shorter_name = deepcopy(profile)
    shorter_name["naming_review"]["id_mask"]["alternatives"]["m"] = None
    stale_documentation = documentation.replace("check_core_id(rsp)", "check_core_id(req, rsp)")
    controls = (
        (missing_review, documentation, "naming review coverage"),
        (shorter_name, documentation, "shorter equivalent name"),
        (profile, stale_documentation, "documented task signature drifted"),
    )
    for candidate, doc, expected_error in controls:
        try:
            verify_naming_review(candidate, doc)
        except LayerError as exc:
            require(expected_error in str(exc), f"naming control triggered the wrong rule: {exc}")
        else:
            raise LayerError(f"naming control escaped: {expected_error}")
    return len(controls)


def verify(files: dict[str, str], profile: dict, prefix: str, timing: tuple[int, int]) -> None:
    """Check the generated set, filelist order, shortcut routing, and allowed dependencies."""
    for path, source in files.items():
        if path.endswith(".sv"):
            issues = comment_issues(source)
            require(not issues, f"{path}: generated comment violates style: {issues}")
    sequences = profile["sequences"]
    layers = {name: item["layer"] for name, item in sequences.items()}
    entries = files["all.f"].splitlines()
    require(set(entries) == set(files) - {"all.f"} and len(entries) == len(set(entries)),
            "all.f must list each rendered source exactly once")
    require(all(files[name].strip() and not re.search(r"\n[ \t]*\n[ \t]*\n", files[name]) for name in entries)
            and all(name.endswith(".sv") for name in entries), "empty or excessively spaced generated source")
    position = {path: i for i, path in enumerate(entries)}
    sequences_files = set()
    endpoints = {}
    request_paths = {}
    for name, record in sequences.items():
        stage = record["layer"]
        directory = f"sequence/{stage}/{name}"
        members = ["req"] if record.get("owns_request") else []
        members += ["rsp", LAYER_FILES[stage]]
        paths = [f"{directory}/{member}.sv" for member in members]
        if record.get("owns_request"):
            request_paths[record["request"]] = paths[0]
        body = paths[-1]
        require(set(paths).issubset(files), f"{name}: sequence inventory incomplete")
        indices = [position[path] for path in ["sequence/base.sv", *paths, KIT]]
        require(indices == sorted(indices), f"{name}: filelist must order base, sequence members, and kit")
        sequences_files.update(paths)
        endpoints[name] = body
        verify_sequence(files[body], prefix, name, record, layers)
    for name, record in sequences.items():
        require(all(position[endpoints[child]] < position[endpoints[name]] for child in record["children"]),
                f"{name}: child sequence must be compiled first")
    for request_type, names in profile["random_fields"].items():
        path = request_paths[request_type]
        code = without_comments(files[path])
        fields = re.findall(r"\brand\s+[^;]+?\b(\w+)(?:\[\])?\s*;", code)
        require(fields == names and (request_type in {"device_connect_req", "receive_test_req"} or "constraint cst_base" in code),
                f"{request_type}: constrained random fields differ from contract")
    for name, record in sequences.items():
        if request := record.get("request"):
            require(position[request_paths[request]] < position[endpoints[name]],
                    f"{name}: shared request must be compiled first")
    actual = {path for path in entries if re.match(r"sequence/(operation|flow|test)/", path)}
    require(actual == sequences_files, "sequence files must be registered in the contract")
    verify_kit(files[KIT], prefix, sequences)
    settings = without_comments(files[SETTINGS])
    require(re.search(r"\buvm_reg_block\s+regmodel\s*;", settings) is not None, "settings must expose the injected RAL model")
    reset_us, recovery_us = timing
    require(f"int unsigned reset_us = {reset_us};" in settings
            and f"int unsigned recovery_us = {recovery_us};" in settings,
            "settings must initialize timing from the template")
    require(all("allow_short_reset" not in without_comments(files[name]) for name in entries),
            "obsolete reset switch")
    port = without_comments(files["core/port.sv"])
    for name in ("reset_us", "recovery_us"):
        require(f"{name} = settings.{name};" in port and f"#({name} * 1us)" in port,
                "root-port delay must come from settings")
    access = without_comments(files["core/register_access.sv"])
    require("candidate.read(status, data, UVM_FRONTDOOR, settings.map);" in access
            and "candidate.write(status, uvm_reg_data_t'(value), UVM_FRONTDOOR, settings.map);" in access,
            "control registers require injected RAL frontdoor")
    for entry in filter(lambda value: value.startswith("sequence/"), entries):
        require(re.search(r"\b(?:uvm_reg|uvm_mem|UVM_FRONTDOOR|read_register|write_register)\b|#\s*\(?\s*\d",
                          without_comments(files[entry])) is None, f"{entry}: register access or literal delay in sequence")
    topology = [without_comments(files[path]) for path in (SETTINGS, SEQUENCER)]
    require(not any(path.startswith("top/") for path in files)
            and all(re.search(r"\b(?:virtual\s+\w*interface|vif|reset_n)\b", code) is None for code in topology),
            "RAL-only agent must not require DUT signal bindings")
    infrastructure = {"import.sv", SETTINGS, SEQUENCER, "sequence/base.sv", KIT, "component/agent.sv"}
    core = ["model/controller_types.sv", "core/registers.sv", "core/controller.sv", "core/register_access.sv",
            "core/configure.sv", "core/port.sv", "core/transfer.sv"]
    order = ["import.sv", core[0], SETTINGS, *core[1:], SEQUENCER, "sequence/base.sv", KIT, "component/agent.sv"]
    require([position[path] for path in order] == sorted(position[path] for path in order),
            "model, RAL driver and sequencers must follow dependency order")
    require(set(entries) == infrastructure | sequences_files | set(core), "filelist contains an unowned source")
    require(not any(re.search(r"\b\w*reg_bus\b|\bCORE_ID(?:_MASK)?\b", without_comments(code))
                    for path, code in files.items() if path.endswith(".sv")),
            "custom register bus or fixed core ID")


def negative_controls(files: dict[str, str], profile: dict, prefix: str, timing: tuple[int, int]) -> int:
    """Prove the generator gate rejects target assumptions and layer bypass."""
    core_id = "sequence/operation/check_core_id/op.sv"
    reset = "sequence/operation/reset_host_port/op.sv"
    dma = "sequence/operation/start_dma/op.sv"
    dma_req = "sequence/operation/start_dma/req.sv"
    flow = "sequence/flow/host_init/flow.sv"
    controls = (
        (SETTINGS, "uvm_reg_block regmodel;", "uvm_reg_block regmodel; // The register model.", "generated comment"),
        (SETTINGS, "uvm_reg_block regmodel;", "uvm_reg_block regmodel; bit allow_short_reset;", "obsolete reset switch"),
        (SETTINGS, f"reset_us = {timing[0]};", "reset_us = 9999;", "initialize timing"),
        (KIT, "seq.rsp.status != UVM_IS_OK", "seq.rsp.status == UVM_IS_OK", "report reset failure"),

        (SETTINGS, "uvm_reg_block regmodel;", "uvm_reg_block regmodel; bit reset_n;", "DUT signal bindings"),
        (SETTINGS, "uvm_reg_block regmodel;", "int regmodel;", "injected RAL model"),
        (core_id, "controller.check_core_id(", "controller.configure(", "owning controller action"),
        ("core/port.sv", "#(reset_us * 1us)", "#(50ms)", "root-port delay"),
        (dma, "req.dma()", "req.dma() + 0; #50ns; req.dma()", "sequence body cannot own delays"),
        (dma_req, "rand bit [7:0] endpoint_addr", "bit [7:0] endpoint_addr", "random fields differ"),
        (KIT, "seq.start(this);", "seq.start(this);\n    controller.reset();", "kit can only forward outputs"),
        (flow, "reset_port.start(p_sequencer, this);", "reset_port.start(p_sequencer);", "parented starts"),
        ("all.f", f"{reset}\n", "", "exactly once"),
    )
    for path, old, new, expected_error in controls:
        require(old in files[path], f"negative control cannot mutate {path}")
        try:
            verify(files | {path: files[path].replace(old, new, 1)}, profile, prefix, timing)
        except LayerError as exc:
            require(expected_error in str(exc), f"negative control triggered the wrong rule: {exc}")
        else:
            raise LayerError(f"negative control escaped: {expected_error}")
    orphan = "unused_helper.sv"
    try:
        verify(files | {orphan: "class unused_helper; endclass", "all.f": files["all.f"].rstrip() + "\n" + orphan + "\n"},
               profile, prefix, timing)
    except LayerError as exc:
        require("unowned source" in str(exc), f"unowned source triggered the wrong rule: {exc}")
    else:
        raise LayerError("unowned source escaped")
    return len(controls) + 1


def renderer() -> str:
    """Resolve the project's configured renderer or the installed CLI."""
    config = ROOT / ".codex/toolchain.local.json"
    entry = os.environ.get("JINJA_BUILD")
    if not entry and config.is_file():
        entry = json.loads(config.read_text(encoding="utf-8-sig")).get("jinja_build")
    if not entry:
        entry = shutil.which("jinja_build")
    if not entry:
        raise OSError("jinja_build is required (set JINJA_BUILD or .codex/toolchain.local.json)")
    return entry


def staged_family(destination: Path) -> Path:
    """Read the family sources from the index when the validator protects a commit."""
    listed = subprocess.check_output(["git", "ls-files", "-z", "--", FAMILY], cwd=ROOT)
    if not listed:
        raise LayerError("staged source is missing the DW USB family")
    subprocess.run(["git", "checkout-index", "--prefix=" + destination.as_posix() + "/", "-z", "--stdin"],
                   input=listed, cwd=ROOT, check=True)
    return destination / FAMILY


def run_gate(staged: bool) -> dict:
    """Render both prefix configurations through jinja_build and validate fresh output."""
    entry = renderer()
    with tempfile.TemporaryDirectory(prefix="dw-usb-sequences-") as tmp:
        root = Path(tmp)
        source = staged_family(root / "index") if staged else ROOT / FAMILY
        profile = json.loads((source / CONTRACT).read_text(encoding="utf-8"))
        require(profile["version"] == 8 and "check_core_id" in profile["sequences"], "unsupported sequence contract")
        documentation = (source / "agent_structure.md").read_text(encoding="utf-8")
        verify_naming_review(profile, documentation)
        naming_rejected = naming_negative_controls(profile, documentation)
        defaults = root / "defaults.yaml"
        defaults.write_text("{}\n", encoding="utf-8")
        custom = root / "custom.yaml"
        custom.write_text(f"class_prefix: {TEST_PREFIX}\nreset_us: 71\nrecovery_us: 0\n", encoding="utf-8")
        cases = (
            ("default", defaults, "dw_usb_", (50, 10)),
            ("example", source / "example.yaml", "dw_usb_", (50, 10)),
            ("custom", custom, TEST_PREFIX, (71, 0)),
        )
        profiles = {}
        for name, config, prefix, timing in cases:
            output = root / name
            output.mkdir()
            (output / "obsolete.sv").write_text("stale", encoding="utf-8")
            backup = generate(entry, source, config, output, quiet=True)
            require(backup is not None and (backup / "obsolete.sv").is_file()
                    and not (output / "obsolete.sv").exists(), "regeneration must isolate previous output")
            files = {p.relative_to(output).as_posix(): p.read_text(encoding="utf-8")
                     for p in output.rglob("*") if p.is_file()}
            verify(files, profile, prefix, timing)
            rejected = negative_controls(files, profile, prefix, timing)
            profiles[name] = {"sources": len(files) - 1, "prefix": prefix}
        invalid = (("reset_us", 0), ("recovery_us", -1), ("poll_limit", 0))
        for field, value in invalid:
            config = root / f"invalid-{field}.yaml"
            config.write_text(f"{field}: {value}\n", encoding="utf-8")
            result = subprocess.run([entry, str(source), str(config), str(root / f"invalid-{field}")],
                                    cwd=ROOT, capture_output=True, text=True, timeout=25)
            diagnostic = result.stdout + result.stderr
            require(result.returncode != 0 and field in diagnostic and "greater_than_equal" in diagnostic,
                    f"invalid setting {field}={value} must fail model validation")
        total = rejected + naming_rejected + len(invalid)
        return {"passed": True, "family": FAMILY, "profiles": profiles, "rejected_controls": total,
                "api_count": len(profile["sequences"]) + 1}


def main() -> None:
    """Select the candidate snapshot and run the architecture gate."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--human", action="store_true")
    args = parser.parse_args()
    report = run_gate(args.staged)
    if not args.human:
        print(json.dumps(report))
    else:
        print(f"DW USB sequence gate passed: {report['api_count']} APIs, "
              f"{len(report['profiles'])} renders, {report['rejected_controls']} rejected controls")


if __name__ == "__main__":
    main()
