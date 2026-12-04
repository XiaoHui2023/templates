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


ROOT = Path(__file__).resolve().parents[1]
FAMILY = "src/sv/agent/dw_usb"
CONTRACT = "sequence.contract.json"
KIT = "component/kit_sequencer.sv"
CONTROLLER_TYPES = "model/controller_types.sv"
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
    expected = set(sequences)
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
            f'{var}.req = {prefix}{name}_req::type_id::create("req")',
        ]
        launch = f"{var}.start(this)"
        require(parts[:3] == initial and parts.count(launch) == 1, f"{name}: use one factory-created sequence")
        launch_at = parts.index(launch)
        inputs = re.findall(r"\binput\s+[^,]*?\b(\w+)\s*(?=[,)]|$)", params)
        outputs = re.findall(r"\boutput\s+[^,]*?\b(\w+)\s*(?=[,)]|$)", params)
        require(len(parts[3:launch_at]) == len(inputs)
                and set(parts[3:launch_at]) == {f"{var}.req.{key} = {key}" for key in inputs},
                f"{name}: kit can only copy inputs to req")
        copies = {f"{key} = {var}.rsp.{key}" for key in outputs}
        if name == "check_status":
            copies = {f"status = {var}.rsp"}
        require(len(parts[launch_at + 1:]) == len(outputs) and set(parts[launch_at + 1:]) == copies,
                f"{name}: kit can only forward outputs from rsp")


def verify_sequence(source: str, prefix: str, name: str, record: dict, layers: dict[str, str],
                    request: str, response: str) -> None:
    """Constrain a sequence to its own behavior or to declared lower-level sequences."""
    code = without_comments(source)
    require(not re.search(r"\bkit_sequencer\b|\w+_kit_sequencer\b|\$cast\s*\(", code),
            f"{name}: sequence cannot depend on kit")
    stage = record["layer"]
    base = "operation_base_seq" if stage == "operation" and name != "check_status" else "base_seq"
    require(re.search(rf"\bclass\s+{prefix}{name}_seq\s+extends\s+{prefix}{base}\s*#\(", code) is not None,
            f"{name}: unexpected sequence base")
    require(re.search(r"\buvm_config_db\b", code) is None, f"{name}: sequence cannot acquire its own core")
    member_calls = re.findall(r"\b(\w+)\s*\.\s*(\w+)\s*\(", code)
    require(member_calls.count(("super", "new")) == 1, f"{name}: expected one base constructor call")
    member_calls.remove(("super", "new"))
    scope_calls = set(re.findall(r"\b(\w+)::(\w+)\s*\(", code))
    require(scope_calls <= {("type_id", "create"), (f"{prefix}{name}_seq", "body")},
            f"{name}: disallowed scope-qualified call")
    if stage == "operation":
        want = [] if name == "check_status" else [("controller", name)]
        require(member_calls == want, f"{name}: operation can only call its registered core action")
        if name not in {"check_status", "after_reset"}:
            fields = re.compile(r"^[ \t]+[A-Za-z_]\w*(?:::\w+)?(?: +unsigned)?(?: *\[[0-9:]+\])* +(\w+);$", re.M)
            args = [f"req.{field}" for field in fields.findall(without_comments(request))]
            args += [f"rsp.{field}" for field in fields.findall(without_comments(response)) if field != "status"]
            args.append("rsp.status")
            call = re.search(rf"controller\.{name}\(([^()]*)\)", code)
            require(call is not None and [arg.strip() for arg in call.group(1).split(",")] == args,
                    f"{name}: core arguments must come from req and rsp")
        return
    require(not re.search(r"\b(controller|reg_bus|read32|write32)\b|\bp_sequencer\s*\.", code),
            f"{name}: flow/test crossed the core boundary")
    child_types = dict((var, child) for child, var in re.findall(rf"\b{prefix}(\w+)_seq\s+(\w+)\s*;", code))
    launches = list(re.finditer(r"\b(\w+)\s*\.\s*start\s*\(\s*p_sequencer\s*,\s*this\s*\)", code))
    launch_vars = [match.group(1) for match in launches]
    require(member_calls == [(var, "start") for var in launch_vars], f"{name}: children require parented starts")
    children = [child_types.get(var) for var in launch_vars]
    require(children == record["children"] and all(layers.get(child) in CHILD_LAYERS[stage] for child in children),
            f"{name}: child sequence order or layer differs from contract")
    for index, launch in enumerate(launches):
        stop = launches[index + 1].start() if index + 1 < len(launches) else len(code)
        tail = code[launch.end():stop]
        reply = rf"\brsp\.status\s*=\s*{launch.group(1)}\.rsp\.status;"
        require(re.search(reply, tail) is not None, f"{name}: preserve each child status")
        if index + 1 < len(launches):
            require(re.search(reply + r"\s*if\s*\(rsp\.status != UVM_IS_OK\)\s*return;", tail) is not None,
                    f"{name}: stop before the next child on failure")



def verify_controller_types(source: str, contract: dict) -> None:
    """Require the normative field order, widths, and enum encodings."""
    source = without_comments(source)
    records = re.findall(r"typedef struct packed\s*\{([^{}]*)\}\s*(\w+)\s*;", source, re.S)
    structs = {}
    for body, name in records:
        fields = []
        for declaration in statements(body):
            field_type, field_name = declaration.rsplit(" ", 1)
            fields.append([field_name, field_type])
        structs[name] = fields
    require(structs == contract["structs"] and len(records) == len(structs),
            "controller config or transfer field names, order, or types differ from contract")
    declarations = re.findall(r"typedef enum\s+([^{}]+)\{([^{}]+)\}\s*(\w+)\s*;", source)
    enums = {name: [" ".join(base.split()), re.sub(r"\s+", "", values)]
             for base, values, name in declarations}
    require(enums == contract["enums"] and len(declarations) == len(enums),
            "controller enum names or encodings differ from contract")


def verify_naming_review(profile: dict, documentation: str) -> None:
    """Require a usage review for every documented field, type, and named argument."""
    types = profile["controller_types"]
    signatures = profile["sequences"]
    names = set(types["structs"]) | set(types["enums"]) | {"class_prefix", "vif", "reg_bus"}
    for type_name, fields in types["structs"].items():
        section = re.search(rf"(?ms)^### [^\n]*\b{type_name}\b[^\n]*\n(.*?)(?=^##|\Z)", documentation)
        documented = re.findall(r"(?m)^\| `(\w+)` \| `([^`]+)` \|", section[1]) if section else []
        require(documented == [tuple(field) for field in fields], f"{type_name}: documented field names or types drifted")
        names.update(field for field, _ in fields)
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
    del missing_review["naming_review"]["poll_limit"]
    shorter_name = deepcopy(profile)
    shorter_name["naming_review"]["poll_limit"]["alternatives"]["polls"] = None
    stale_documentation = documentation.replace("poll_limit", "timeout_us")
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


def verify(files: dict[str, str], profile: dict, prefix: str) -> None:
    """Check the generated set, filelist order, shortcut routing, and allowed dependencies."""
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
    for name, record in sequences.items():
        stage = record["layer"]
        directory = f"sequence/{stage}/{name}"
        req, rsp, body = (f"{directory}/{file}.sv" for file in ("req", "rsp", LAYER_FILES[stage]))
        require({req, rsp, body}.issubset(files), f"{name}: req/rsp/body inventory incomplete")
        require(position["sequence/base.sv"] < position[req] < position[rsp] < position[body] < position[KIT],
                f"{name}: filelist must order base, req, rsp, body, and kit")
        if stage == "operation" and name != "check_status":
            require(position["sequence/operation_base.sv"] < position[body], f"{name}: operation base must precede body")
        sequences_files.update((req, rsp, body))
        endpoints[name] = body
        verify_sequence(files[body], prefix, name, record, layers, files[req], files[rsp])
    for name, record in sequences.items():
        require(all(position[endpoints[child]] < position[endpoints[name]] for child in record["children"]),
                f"{name}: child sequence must be compiled first")
    actual = {path for path in entries if re.match(r"sequence/(operation|flow|test)/", path)}
    require(actual == sequences_files, "sequence files must be registered in the contract")
    verify_controller_types(files[CONTROLLER_TYPES], profile["controller_types"])
    verify_kit(files[KIT], prefix, sequences)
    seq = without_comments(files[SEQUENCER])
    class_code = seq.split("endclass", 1)[0]
    require(not re.search(rf"\b{prefix}controller\b", class_code), "base sequencer exposes a bypass handle")
    bindings = re.findall(r'uvm_config_db\s*#\s*\(\s*'+prefix+r'controller\s*\)::set\(this, "", "controller", \w+\);', seq)
    require(len(bindings) == 1, "base sequencer must bind one operation controller")


def negative_controls(files: dict[str, str], profile: dict, prefix: str) -> int:
    """Prove the guard rejects bypass, wrong layer, wrong behavior route, and omitted sources."""
    flow = "sequence/flow/dma_transfer/flow.sv"
    op = "sequence/operation/start_dma/op.sv"
    body = files[KIT]
    type_source = files[CONTROLLER_TYPES]
    controls = (
        ({CONTROLLER_TYPES: type_source.replace("rx_fifo_words", "rx_fifo_bytes", 1)}, "field names"),
        ({CONTROLLER_TYPES: type_source.replace("OUT = 0, IN = 1", "OUT = 1, IN = 0", 1)}, "enum names"),
        ({KIT: body.replace("poll_limit", "timeout_us")}, "named task parameters"),
        ({KIT: body.replace("seq.start(this);", "seq.start(this);\n    controller.after_reset();", 1)}, "only forward"),
        ({flow: files[flow].replace("arm_seq.start(p_sequencer, this);",
                                    "controller.after_reset();", 1)}, "crossed the core boundary"),
        ({op: files[op].replace("controller.start_dma(", "controller.finish_dma(", 1)}, "registered core action"),
        ({op: files[op].replace("req.transfer", "'0", 1)}, "core arguments"),
        ({flow: files[flow].replace("if (rsp.status != UVM_IS_OK)\n        return;", "", 1)}, "stop before"),
        ({SEQUENCER: files[SEQUENCER].replace("endclass", f"    {prefix}controller exposed;\nendclass", 1)}, "bypass handle"),
        ({"all.f": files["all.f"].replace(f"{op}\n", "", 1)}, "exactly once"),
    )
    for replacements, expected_error in controls:
        try:
            verify(files | replacements, profile, prefix)
        except LayerError as exc:
            require(expected_error in str(exc), f"negative control triggered the wrong rule: {exc}")
        else:
            raise LayerError(f"negative control escaped: {expected_error}")
    return len(controls)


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


def run_gate(staged: bool) -> None:
    """Render both prefix configurations through jinja_build and validate fresh output."""
    entry = renderer()
    with tempfile.TemporaryDirectory(prefix="dw-usb-sequences-") as tmp:
        root = Path(tmp)
        source = staged_family(root / "index") if staged else ROOT / FAMILY
        profile = json.loads((source / CONTRACT).read_text(encoding="utf-8"))
        require(profile["version"] == 3 and "check_status" in profile["sequences"], "unsupported sequence contract")
        documentation = (source / "agent_structure.md").read_text(encoding="utf-8")
        verify_naming_review(profile, documentation)
        naming_rejected = naming_negative_controls(profile, documentation)
        custom = root / "custom.yaml"
        custom.write_text(f"class_prefix: {TEST_PREFIX}\n", encoding="utf-8")
        for name, config, prefix in (("default", source / "example.yaml", "dw_usb_"), ("custom", custom, TEST_PREFIX)):
            output = root / name
            result = subprocess.run([entry, str(source), str(config), str(output)], cwd=ROOT,
                                    check=False, capture_output=True, text=True, timeout=25)
            if result.returncode:
                raise LayerError(f"jinja_build failed: {result.stderr or result.stdout}")
            files = {p.relative_to(output).as_posix(): p.read_text(encoding="utf-8")
                     for p in output.rglob("*") if p.is_file()}
            verify(files, profile, prefix)
            rejected = negative_controls(files, profile, prefix)
        print(f"DW USB sequence gate passed: {len(profile['sequences'])} APIs, 2 renders, {rejected + naming_rejected} rejected controls")


def main() -> None:
    """Select the candidate snapshot and run the architecture gate."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    run_gate(parser.parse_args().staged)


if __name__ == "__main__":
    main()
