"""Verify the generated PLL lock limit and public failure return."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from check_template_pruning import ROOT, renderer


FAMILY = "src/c/pll_mini"


def render(
    executable: str, family: Path, config: Path, output: Path, *, cwd: Path | None = None
) -> tuple[int, str]:
    result = subprocess.run([executable, "-t", str(family), "-i", str(config),
                             "-o", str(output), "--theme", "none"], capture_output=True, cwd=cwd,
                            timeout=20, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                            env=os.environ | {"COLUMNS": "240", "PYTHONIOENCODING": "utf-8"})
    return result.returncode, (result.stdout + result.stderr).decode(errors="replace")


def check_import(executable: str, family: Path, work: Path, data: dict) -> int:
    config = work / "import.yaml"
    root = work / "roots.json"
    bindings = work / "bindings.json"
    config.write_text(f"ralf: {json.dumps(data['ralf'])}\nnodes: !include roots.json bindings.json\n",
                      encoding="utf-8")
    nodes = data["nodes"]
    root.write_text(json.dumps({key: nodes[key] for key in ("xtal", "out")}), encoding="utf-8")
    pll = nodes["pll"]
    bindings.write_text(json.dumps({"pll": pll}), encoding="utf-8")
    output = work / "imported"
    status, log = render(executable, family, config, output)
    if status:
        raise ValueError(log)
    for name in ("pll_mini.c", "pll_mini.h"):
        if (output / name).read_bytes() != (work / "default" / name).read_bytes():
            raise ValueError(f"multi-file inputs changed generated {name}")

    regs = pll["regs"] | {"fbdiv": pll["regs"]["fbdiv"] + "[0]"}
    bindings.write_text(json.dumps({"pll": pll | {"regs": regs}}), encoding="utf-8")
    output = work / "narrow"
    status, log = render(executable, family, config, output)
    if not status or "fbdiv" not in log or "0..1" not in log or (output / "pll_mini.c").exists():
        raise ValueError(f"expected generation to reject a nonrepresentable fbdiv: {log}")

    bindings.unlink()
    status, log = render(executable, family, config, work / "missing")
    if not status or "bindings.json" not in log:
        raise ValueError(f"expected a missing input diagnostic: {log}")
    return 2


def check_kind_diagnostics(executable: str, family: Path, work: Path, data: dict) -> int:
    cases = (
        ({"kind": ["pll"]}, ".kind", "expected a nonempty string", "unknown kind"),
        ({"kind": "not_registered"}, ".kind", "unknown kind", "pll_kind"),
        ({"kind": "pll"}, ".pll_kind", "missing discriminator", "unknown kind"),
        ({"kind": "pll", "pll_kind": 7}, ".pll_kind", "expected a nonempty string", "unknown kind"),
        ({"kind": "pll", "pll_kind": "unsupported"}, ".pll_kind", "unsupported discriminator", "unknown kind"),
    )
    for index, (node, field, reason, unrelated) in enumerate(cases):
        config = work / f"invalid-kind-{index}.json"
        output = work / config.stem
        config.write_text(json.dumps(data | {"nodes": data["nodes"] | {"pll": node}}), encoding="utf-8")
        status, log = render(executable, family, config, output)
        expected = ("ValidationError", f"nodes.pll{field}", reason, config.name)
        if not status or output.exists() or any(token not in log for token in expected) or unrelated in log:
            raise ValueError(f"expected {field}: {reason}: {log}")
    first = work / "invalid-domain-a.json"
    second = work / "invalid-domain-b.json"
    first.write_text(json.dumps({
        "ref": data["nodes"]["xtal"],
        "passive": {"kind": "clk", "source": []},
        "out": {"kind": "clk", "source": "ref", "freq": 24_000_000},
    }), encoding="utf-8")
    second.write_text(json.dumps({
        "invalid": {"kind": "unregistered"},
        "excluded": {"kind": "unregistered", "exclude": True},
    }), encoding="utf-8")
    config = work / "invalid-domains.yaml"
    config.write_text(
        f"ralf: {json.dumps(data['ralf'])}\nnodes: !include_unique [{first.name}, {second.name}]\n",
        encoding="utf-8",
    )
    output = work / config.stem
    status, log = render(executable, family, config, output)
    expected = ("ValidationError", "nodes.passive.source", "value_error",
                "nodes.invalid.kind", "unknown_node_kind", config.name)
    if (not status or output.exists() or any(token not in log for token in expected)
            or "nodes.excluded" in log or "(root)" in log):
        raise ValueError(f"expected independent retained errors with paths: {log}")
    return len(cases) + 1


def check_logical_names(executable: str, family: Path, work: Path, data: dict) -> int:
    base = {
        "ref_main": {"kind": "source", "freq": 24_000_000},
        "ref_shadow": {"kind": "source", "freq": 30_000_000},
        "bus": {"kind": "clk_div_with_clken", "source": "ref_main", "ratio": 3,
                "reg": "blk_div0.ctrl.div[3:0]"},
        "bus_result": {"kind": "clk", "source": "bus[hclk]", "freq": 8_000_000},
        "ref_check": {"kind": "clk", "source": "ref_shadow", "freq": 30_000_000},
    }
    bus = "ddr_DW_3G\n_PLL_inst"
    external = {
        "ref/main": base["ref_main"], "ref_main": base["ref_shadow"],
        bus: base["bus"] | {"source": "ref/main"},
        "system/bus": base["bus_result"] | {"source": f"{bus}[hclk]"},
        "system/ref": base["ref_check"] | {"source": "ref_main"},
    }
    config = work / "logical-names.yaml"
    source = work / "logical-nodes.json"
    config.write_text(f"ralf: {json.dumps(data['ralf'])}\nnodes: !include logical-nodes.json\n",
                      encoding="utf-8")
    outputs = []
    for label, nodes in (("plain-names", base), ("logical-names", external)):
        source.write_text(json.dumps(nodes), encoding="utf-8")
        output = work / label
        status, log = render(executable, family, config, output)
        if status:
            raise ValueError(f"{label}: {log}")
        outputs.append(output)
    plain, logical = outputs
    baseline = (plain / "pll_mini.c").read_bytes()
    expected = b"// " + bus.replace("\n", r"\n").encode() + b" div=2"
    if (baseline.count(b"// bus div=2") != 1
            or (logical / "pll_mini.c").read_bytes() != baseline.replace(b"// bus div=2", expected)
            or (logical / "pll_mini.h").read_bytes() != (plain / "pll_mini.h").read_bytes()):
        raise ValueError("logical names changed the register write or escaped the C comment")
    for label, peer, marker in (
        ("unknown-output", f"{bus}[missing_output]", "missing_output"),
        ("invalid-endpoint", "ref//main", "ref//main"),
    ):
        nodes = external | {"system/bus": external["system/bus"] | {"source": peer}}
        source.write_text(json.dumps(nodes), encoding="utf-8")
        output = work / label
        status, log = render(executable, family, config, output)
        if not status or output.exists() or "system/bus" not in log or marker not in log:
            raise ValueError(f"expected invalid logical source to be rejected: {log}")
    return 2


def check_virtual_links(executable: str, family: Path, work: Path, data: dict) -> int:
    config = work / "virtual-links.yaml"
    source = work / "virtual-nodes.json"
    config.write_text(f"ralf: {json.dumps(data['ralf'])}\nnodes: !include virtual-nodes.json\n",
                      encoding="utf-8")
    base = data["nodes"] | {
        "bus/div": {"kind": "clk_div_with_clken", "source": "xtal", "ratio": 3,
                    "reg": "blk_div0.ctrl.div[3:0]"},
        "bus_clock": {"kind": "clk", "source": "bus/div[hclk]", "freq": 8_000_000},
        "drop_gate": {"kind": "gate", "source": "xtal", "reg": "blk_gate0.en.en"},
        "excluded": {"kind": "clk", "source": "drop_gate", "exclude": True},
    }
    bus_link = "system\n_bus"
    aliased = base | {
        bus_link: {"kind": "from", "outputs": ["clock"], "source": {"clock": "bus/div[hclk]"}},
        "bus_clock": base["bus_clock"] | {"source": f"{bus_link}[clock]"},
        "drop_link": {"kind": "from", "source": "drop_gate"},
        "excluded": base["excluded"] | {"source": "drop_link"},
        "keep_link": {"kind": "from", "source": "pll"},
        "out": base["out"] | {"source": "ref/link_1199"},
    }
    for index in range(1200):
        aliased[f"ref/link_{index}"] = {
            "kind": "from", "source": f"ref/link_{index - 1}" if index else "keep_link",
        }
    shared = aliased | {
        bus_link: {"kind": "from", "outputs": ["clock", "unused"],
                   "source": {"clock": "bus/div[hclk]", "unused": "drop_gate"}},
        "excluded": base["excluded"] | {"source": f"{bus_link}[unused]"},
    }
    del shared["drop_link"]
    shared["unused_mirror"] = {"kind": "from", "source": "drop_gate"}
    keep = {"kind": "clk", "source": "drop_gate", "freq": 24_000_000}
    outputs = {}
    for label, nodes in (("virtual-reference", base), ("virtual-links", aliased),
                         ("virtual-shared-link", shared),
                         ("used-reference", base | {"keep": keep}),
                         ("used-shared-link", shared | {"keep": keep | {
                             "source": f"{bus_link}[unused]",
                         }})):
        source.write_text(json.dumps(nodes), encoding="utf-8")
        status, log = render(executable, family, config, work / label)
        if status:
            raise ValueError(f"{label}: {log}")
        outputs[label] = tuple((work / label / name).read_bytes()
                               for name in ("pll_mini.c", "pll_mini.h"))
    for label, pair in outputs.items():
        retain_gate = label.startswith("used-")
        if (b"REG_BLK_GATE0_EN_ADDR" in pair[0]) != retain_gate:
            raise ValueError(f"{label}: wrong retention of the shared gate register")
        if pair != outputs["used-reference" if retain_gate else "virtual-reference"]:
            raise ValueError(f"{label}: virtual links changed generated C/H")

    cases = (
        ({"kind": "from", "source": "invalid_link"}, ".source", "cycle"),
        ({"kind": "from", "source": "missing_peer"}, ".source", "missing_peer"),
        ({"kind": "from", "source": "bus/div[missing_port]"}, ".source", "missing_port"),
        ({"kind": "from", "source": {"wrong": "pll"}, "outputs": ["right"]},
         ".source", "outputs"),
        ({"kind": "from", "source": "pll", "reg": "blk_gate0.en.en"}, ".reg", "virtual"),
    )
    for index, (node, field, reason) in enumerate(cases):
        source.write_text(json.dumps(base | {
            "invalid_link": node, "out": base["out"] | {"source": "invalid_link"},
        }), encoding="utf-8")
        output = work / f"invalid-link-{index}"
        status, log = render(executable, family, config, output)
        path = f"nodes.invalid_link{field}"
        if not status or output.exists() or any(
            token not in log for token in (path, reason, config.name)
        ):
            raise ValueError(f"expected virtual link diagnostic {field}: {reason}: {log}")

    edges = work / "virtual-edges.json"
    source.write_text(json.dumps(base | {
        "available": {"kind": "from", "outputs": ["core"], "source": {"core": "pll"}},
        "out": base["out"] | {"source": "broken"},
    }), encoding="utf-8")
    config.write_text(f"ralf: {json.dumps(data['ralf'])}\n"
                      f"nodes: !include {source.name} {edges.name}\n", encoding="utf-8")
    invalid_ref = "available[missing]"
    for i, (field, ref) in enumerate((("source", invalid_ref), ("source.only", {"only": invalid_ref}))):
        edges.write_text(json.dumps({"broken": {"kind": "from", "source": ref}}), encoding="utf-8")
        output = work / f"virtual-edge-{i}"
        status, log = render(executable, family, config, output)
        markers = (f"nodes.broken.{field}", "clock_topology", edges.name, invalid_ref)
        if (status != 1 or output.exists() or "nodes.out.source" in log
                or any(marker not in log for marker in markers)):
            raise ValueError(f"expected error at the invalid virtual edge: {log}")
    return len(cases) + 2


def check_located_graph_and_binding_errors(executable: str, family: Path, work: Path, data: dict) -> int:
    graph = work / "location-graph.json"
    graph.write_text(json.dumps({
        "ref": data["nodes"]["xtal"],
        "scope/core": {"kind": "gate", "source": "ref"},
        "out": {"kind": "clk", "source": "scope/core", "freq": 24_000_000},
    }), encoding="utf-8")
    cases = (
        ("source", "missing_peer", "clock_topology", "location-links.json"),
        ("reg", "blk_gate0.en.missing_field", "register_binding", "location-bindings.json"),
    )
    for field, value, code, filename in cases:
        overlay = work / filename
        overlay.write_text(json.dumps({"scope/core": {field: value}}), encoding="utf-8")
        config = work / f"location-{field}.yaml"
        config.write_text(
            f"ralf: {json.dumps(data['ralf'])}\nnodes: !include {graph.name} {filename}\n",
            encoding="utf-8",
        )
        output = work / config.stem
        status, log = render(executable, family, config, output)
        parts = (f"nodes['scope/core'].{field}", value, code, filename)
        if field == "reg":
            parts += (Path(data["ralf"]).name,)
        if (status != 1 or output.exists() or graph.name in log
                or any(part not in log for part in parts)):
            raise ValueError(f"expected {code} at {filename}: {log}")
    for label, tag in (("0", "integer"), ("'00'", "padded")):
        mux = work / "location-mux.yaml"
        mux.write_text(
            f"scope/mux: {{kind: mux, source: {{{label}: missing_peer}}, sel: 0}}\n"
            "out: {kind: clk, source: scope/mux, freq: 24000000}\n",
            encoding="utf-8",
        )
        config = work / "location-mux-entry.yaml"
        config.write_text(f"ralf: {json.dumps(data['ralf'])}\nnodes: !include {mux.name}\n", encoding="utf-8")
        output = work / f"location-mux-{tag}"
        status, log = render(executable, family, config, output)
        parts = (f"nodes['scope/mux'].source[{label}]", "clock_topology", mux.name)
        if status != 1 or output.exists() or any(part not in log for part in parts):
            raise ValueError(f"expected original mux input {label}: {log}")
    return len(cases) + 2


def check_mux_input_numbers(executable: str, family: Path, work: Path, data: dict) -> int:
    config = work / "mux-input.yaml"
    source = work / "mux-input-nodes.yaml"
    config.write_text(f"ralf: {json.dumps(data['ralf'])}\nnodes: !include {source.name}\n", encoding="utf-8")

    def generate(label: str, selection: str) -> tuple[Path, int, str]:
        source.write_text(
            "main: {kind: source, freq: 24000000}\n"
            "backup: {kind: source, freq: 24000000}\n"
            "selector:\n  kind: mux\n"
            f"{selection}"
            "out: {kind: clk, source: selector, freq: 24000000}\n",
            encoding="utf-8",
        )
        output = work / label
        status, log = render(executable, family, config, output)
        return output, status, log

    register = "  reg: blk_mux_clk.sel.sel\n"
    plain = "  source: {0: main, 1: backup}\n"
    valid, status, log = generate("mux-number", plain + "  init_sel: 1\n" + register)
    if status or step_word(valid, "REG_BLK_MUX_CLK_SEL_ADDR") != 1:
        raise ValueError(f"explicit mux selection did not reach the register: {log}")
    text_key = '  source: {"0": main, "01": backup}\n  init_sel: "01"\n'
    normalized, status, log = generate("mux-text-number", text_key + register)
    if status or any((normalized / name).read_bytes() != (valid / name).read_bytes()
                     for name in ("pll_mini.c", "pll_mini.h")):
        raise ValueError(f"integer strings changed mux configuration: {log}")

    invalid = (
        ("source", "mux_input_number", "0.7", "  source: {0.7: main, 1: backup}\n  init_sel: 0\n" + register),
        ("source", "mux_input_number", "True", "  source: {0: main, true: backup}\n  init_sel: 1\n" + register),
        ("source", "duplicate_mux_input", "'01'", '  source: {1: main, "01": backup}\n  init_sel: 1\n' + register),
        ("sel", "mux_input_number", "True", plain + "  sel: true\n"),
        ("init_sel", "mux_input_number", "1.0", plain + "  init_sel: 1.0\n" + register),
        ("source", "register_binding", "sel", plain + "  control_connections: {cksel: blk_mux_clk.sel.sel}\n"),
    )
    for i, (field, code, token, selection) in enumerate(invalid):
        output, status, log = generate(f"bad-mux-number-{i}", selection)
        markers = ("ValidationError", f"nodes.selector.{field}", code, token, source.name)
        if not status or output.exists() or any(marker not in log for marker in markers):
            raise ValueError(f"expected an invalid mux input to be rejected ({field}): {log}")
    return len(invalid)


def check_layered_example(executable: str, family: Path, work: Path) -> int:
    example = family / "example"
    layered = example / "layered"
    names = ("pll_mini.c", "pll_mini.h")
    cwd = work / "wrong-directory" / "child"
    cwd.mkdir(parents=True)
    (cwd.parent / "normal.ralf").write_text("not the input's register model\n", encoding="utf-8")

    def generate(config: Path, label: str) -> tuple[bytes, ...]:
        output = work / label
        status, log = render(executable, family, config, output, cwd=cwd)
        if status:
            raise ValueError(f"{label}: {log}")
        return tuple((output / name).read_bytes() for name in names)

    expected = generate(example / "exclusion.yaml", "inline-exclusion")
    if generate(layered / "input.yaml", "layered-exclusion") != expected:
        raise ValueError("layering changed the public exclusion example's C/H output")
    if (
        any(marker not in expected[0] for marker in (
            b"REG_BLK_DIV_N0_CTRL_ADDR", b"REG_BLK_MUX_IDLE_SEL_ADDR",
            b"REG_BLK_GATE_PAD_EN_ADDR", b"REG_BLK_UNUSED_DIV_CTRL_ADDR",
            b"REG_BLK_UNUSED_GATE_EN_ADDR",
        ))
        or any(marker in expected[0] for marker in (
            b"REG_BLK_DIV0_CTRL_ADDR", b"REG_BLK_MUX_CLK_SEL_ADDR",
        ))
    ):
        raise ValueError("the reference exclusion example did not retain its required register scope")

    copied = work / "layered-input"
    shutil.copytree(layered, copied)
    shutil.copyfile(example / "normal.ralf", work / "normal.ralf")
    bundle = copied / "bundle.yaml"
    bundle.write_text("#entry.yaml\n" + (copied / "input.yaml").read_text(encoding="utf-8"),
                      encoding="utf-8")
    if generate(bundle, "layered-bundle") != expected:
        raise ValueError("bundling changed the layered example's C/H output")

    standalone = copied / "standalone.json"
    original = standalone.read_bytes()
    config = copied / "input.yaml"
    missing = [copied / name for name in (
        "clock_tree.json", "exclude.yaml", "regs/nodes.yaml", "tsfs/nodes.yaml",
    )]
    for index, path in enumerate(missing):
        backup = path.read_bytes()
        path.unlink()
        output = work / f"layered-missing-{index}"
        status, log = render(executable, family, config, output)
        source = path.relative_to(copied).as_posix()
        diagnostic = log.replace("\\\\", "\\").replace("\\", "/")
        if not status or "FileNotFoundError" not in diagnostic or source not in diagnostic or output.exists():
            raise ValueError(f"expected missing layered source {source}: {log}")
        path.write_bytes(backup)

    duplicate = json.loads(original)
    duplicate["src"] = {"kind": "source", "freq": 25_000_000}
    standalone.write_text(json.dumps(duplicate), encoding="utf-8")
    for label, entry in (("layered-duplicate", config), ("bundle-duplicate", bundle)):
        output = work / label
        status, log = render(executable, family, entry, output)
        expected_diagnostic = ("conflicting key 'src'", "clock_tree.json", "standalone.json")
        if not status or any(token not in log for token in expected_diagnostic) or output.exists():
            raise ValueError(f"expected the conflict to fail before overlay: {log}")
    return len(missing) + 2


def check_node_metadata(executable: str, family: Path, work: Path, data: dict) -> int:
    base = data["nodes"] | {
        "bound_gate": {"kind": "gate", "source": "xtal", "reg": "blk_gate0.en.en"},
        "doc_gate": {"kind": "gate", "source": "xtal"},
        "doc_clock": {"kind": "clk", "source": "doc_gate", "freq": 24_000_000},
        "excluded_ref": {"kind": "source", "freq": 30_000_000, "exclude": True},
    }
    annotated = base | {
        "pll": base["pll"] | {
            "name": {"label": "DOC PLL"},
            "rtl_ports": {"out": ["core", "bus"]},
            "logical_node": "doc/pll",
            "output_groups": ["ignored"],
        },
        "bound_gate": base["bound_gate"] | {"name": "not_the_node_key", "notes": [False, None, 3]},
        "doc_gate": base["doc_gate"] | {"control_connections": {"enable": "blk_unused_gate.en.en"}},
        "excluded_ref": base["excluded_ref"] | {"source": "bound_gate"},
    }
    config = work / "node-metadata.yaml"
    source = work / "metadata-nodes.json"
    config.write_text(
        f"ralf: {json.dumps(data['ralf'])}\nnodes: !include metadata-nodes.json\n"
        "settings:\n  debug_consolver_smt_path: metadata.smt2\n",
        encoding="utf-8",
    )
    smt = work / "metadata.smt2"
    outputs = []
    for label, nodes in (("plain-metadata", base), ("node-metadata", annotated)):
        smt.unlink(missing_ok=True)
        source.write_text(json.dumps(nodes), encoding="utf-8")
        output = work / label
        status, log = render(executable, family, config, output)
        if status:
            raise ValueError(f"{label}: {log}")
        outputs.append(((output / "pll_mini.c").read_bytes(), (output / "pll_mini.h").read_bytes(),
                        smt.read_bytes()))
    plain, doc = outputs
    c_source = doc[0]
    if (b"REG_BLK_GATE0_EN_ADDR" not in c_source or b"REG_BLK_UNUSED_GATE_EN_ADDR" in c_source
            or plain != doc):
        raise ValueError("metadata changed bindings, topology, SMT, or generated C/H")
    for name, field in (("pll", "regs"), ("out", "source")):
        source.write_text(json.dumps(annotated | {name: annotated[name] | {field: []}}), encoding="utf-8")
        output = work / f"invalid-metadata-{field}"
        status, log = render(executable, family, config, output)
        if not status or output.exists() or f"nodes.{name}.{field}" not in log:
            raise ValueError(f"expected invalid declared field to be rejected: {log}")
    return 2


def check_register_word(executable: str, family: Path, work: Path, pll_input: dict) -> int:
    register_model = work / "word-boundary.ralf"
    register_model.write_text(
        "block bound {\n"
        "  bytes 16;\n"
        "  register pin @'h00 {\n"
        "    bytes 4;\n"
        "    field top @31 { bits 1; access rw; }\n"
        "  }\n"
        "  register wide @'h08 {\n"
        "    bytes 8;\n"
        "    field span @31 { bits 2; access rw; }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    config = work / "word-boundary.json"
    nodes = {
        "ref": {"kind": "source", "freq": 24_000_000},
        "boundary_gate": {"kind": "gate", "source": "ref", "reg": "bound.pin.top"},
        "out": {"kind": "clk", "source": "boundary_gate", "freq": 24_000_000},
    }
    data = {
        "ralf": register_model.name, "nodes": nodes,
        "settings": {"gate_reg_high_means_open": True},
    }
    config.write_text(json.dumps(data), encoding="utf-8")
    good = work / "top-bit"
    status, log = render(executable, family, config, good)
    if status:
        raise ValueError(f"legal 32-bit word: {log}")
    original = tuple((good / name).read_bytes() for name in ("pll_mini.c", "pll_mini.h"))
    failures = []
    if b"(unsigned int)0x1" not in original[0] or b"<< 31" not in original[0]:
        failures.append("top bit is not generated as an unsigned shift")

    for index, path in enumerate(("bound.wide.span[1]", "bound.wide.span")):
        config.write_text(json.dumps(data | {
            "nodes": nodes | {"boundary_gate": nodes["boundary_gate"] | {"reg": path}},
        }), encoding="utf-8")
        bad = work / f"bad-register-word-{index}"
        status, log = render(executable, family, config, bad)
        if not status or bad.exists() or any(
            marker not in log for marker in ("register_binding", "boundary_gate", path, register_model.name, "32-bit")
        ):
            failures.append(f"bad word binding {path!r}: exit={status}, C output={bad.exists()}\n{log}")

    config.write_text(json.dumps(data | {"nodes": nodes | {
        "excluded_bad_gate": {
            "kind": "gate", "source": "ref", "reg": "bound.wide.span[1]", "exclude": True,
        },
    }}), encoding="utf-8")
    excluded = work / "excluded-wide-field"
    status, log = render(executable, family, config, excluded)
    if status or tuple((excluded / name).read_bytes() for name in ("pll_mini.c", "pll_mini.h")) != original:
        failures.append(f"excluded field changed the legal register word: {log}")

    pll_model = work / "top-bit-pll.ralf"
    original_ralf = Path(pll_input["ralf"]).read_text(encoding="utf-8")
    prefix, block, remainder = original_ralf.partition("block blk_pll_sc {")
    sc, separator, suffix = remainder.partition("\nblock ")
    if not block or sc.count("field pd @3 { bits 1; access rw; }") != 1:
        raise ValueError("PLL register word test has an ambiguous input field")
    pll_model.write_text(prefix + block + sc.replace("field pd @3 {", "field pd @31 {")
                         + separator + suffix, encoding="utf-8")
    config.write_text(json.dumps(pll_input | {"ralf": pll_model.name}), encoding="utf-8")
    pll_output = work / "top-bit-pll"
    status, log = render(executable, family, config, pll_output)
    if status or b"((unsigned int)1 << 31)" not in (pll_output / "pll_mini.c").read_bytes():
        failures.append(f"PLL sequence did not retain the unsigned high-bit shift: {log}")
    if failures:
        raise ValueError("\n".join(failures))
    return 2


def check_pll_shared_write(executable: str, family: Path, work: Path, data: dict) -> int:
    regs = {role: f"blk_pll_dw.{role}.{role}" for role in (
        "lock", "fbdiv", "prediv", "reset", "pwron", "shift", "bypass", "divvcor",
        "r", "p", "divvcop", "enr", "enp",
    )}
    nodes = work / "pll-stage-nodes.json"
    nodes.write_text(json.dumps(data["nodes"] | {
        "pll": {"kind": "pll", "pll_kind": "dw", "source": "xtal", "freq": 96_000_000, "regs": regs},
        "out": data["nodes"]["out"] | {"freq": 96_000_000},
    }), encoding="utf-8")
    overlay = work / "pll-stage-binding.json"
    config = work / "pll-stage.yaml"
    config.write_text(f"ralf: {json.dumps(data['ralf'])}\n"
                      f"nodes: !include {nodes.name} {overlay.name}\n", encoding="utf-8")
    for role, binding, path in (
        ("enr", "enp", regs["enr"]),
        ("prediv", "enp", regs["prediv"] + "[0]"),
        ("fbdiv", "p", regs["fbdiv"] + "[2:0]"),
    ):
        overlay.write_text(json.dumps({"pll": {"regs": {binding: path}}}), encoding="utf-8")
        output = work / f"pll-stage-{role}"
        status, log = render(executable, family, config, output)
        if role == "prediv":
            markers = (overlay.name, "nodes.pll.regs.enp", "register_binding", "prediv=0", "enp=1", path)
            if status != 1 or output.exists() or any(marker not in log for marker in markers):
                raise ValueError(f"expected a located conflict in one PLL write: {log}")
        else:
            if status:
                raise ValueError(f"compatible shared PLL bit was rejected: {log}")
            source = (output / "pll_mini.c").read_text(encoding="utf-8")
            if role == "fbdiv":
                coefficients = {key: int(value) for key, value in re.findall(r"\b(fbdiv|p) = (\d+);", source)}
                fbdiv, p = (coefficients[name] for name in ("fbdiv", "p"))
                if fbdiv & 7 != p or 24_000_000 * fbdiv // (p + 1) != 96_000_000:
                    raise ValueError(f"unexpected constrained DW coefficients: {coefficients}")
            elif ("enr = 1;" not in source or "enp = 1;" not in source
                  or not re.search(r"\| enr // enr\s+\| enp; // enp", source)):
                raise ValueError("compatible assignments were not programmed together")
    return 1


def check_pll_address_aliases(executable: str, family: Path, work: Path, data: dict) -> int:
    control = ("vocpd", "postdivpd", "dsmpd", "pd", "bypass")
    div = (("refdiv", 5, 6), ("postdiv2", 11, 3), ("postdiv1", 14, 3), ("fbdiv", 17, 12))
    registers = {
        "control": tuple((key, bit, 1) for bit, key in enumerate(control)),
        "alias": (("postdivpd", 1, 1), ("pd", 3, 1)),
        "div": div,
        "aux": (("option", 29, 1),),
    }
    model = work / "pll-address-aliases.ralf"
    model.write_text(
        "block pll { bytes 4;\n"
        + "".join(
            f" register {name} @'h100 {{ bytes 4; "
            + " ".join(f"field {key} @{bit} {{ bits {width}; access rw; }}" for key, bit, width in fields)
            + " }\n"
            for name, fields in registers.items()
        )
        + " register stat @'h108 { bytes 4; field lock @0 { bits 1; access ro; } }\n"
        + "}\n",
        encoding="utf-8",
    )
    config = work / "pll-address-aliases.json"
    regs = {"lock": "pll.stat.lock"} | {key: f"pll.control.{key}" for key in control} | {
        key: f"pll.div.{key}" for key, _, _ in div
    }
    products = []
    for label, aliases in (
        ("cross-stage", {}),
        ("interleaved", {"postdivpd": "pll.alias.postdivpd", "pd": "pll.alias.pd"}),
    ):
        pll = data["nodes"]["pll"] | {"regs": regs | aliases}
        config.write_text(json.dumps(data | {
            "ralf": model.name, "nodes": data["nodes"] | {"pll": pll},
        }), encoding="utf-8")
        output = work / f"pll-address-{label}"
        status, log = render(executable, family, config, output)
        if status:
            raise ValueError(f"physical aliases in {label} rejected: {log}")
        products.append(tuple((output / name).read_bytes() for name in ("pll_mini.c", "pll_mini.h")))
    source = products[0][0]
    if (products[0] != products[1]
            or source.count(b"cpu_config_read(&sc_value, sc_addr);") != 1
            or source.count(b"cpu_config_write(sc_addr, sc_value);") != 3
            or b"pll_mini_config_pll_sc(REG_PLL_CONTROL_ADDR, 60000000);" not in source):
        raise ValueError("physical aliases did not share a snapshot across the three writes")

    for label, path, value in (
        ("preserve", "pll.aux.option", 1),
        ("duplicate", "pll.control.bypass", 0),
        ("conflict", "pll.control.bypass", 1),
    ):
        config.write_text(json.dumps(data | {
            "ralf": model.name,
            "nodes": data["nodes"] | {"pll": data["nodes"]["pll"] | {"regs": regs}},
            "extra_regs": [{"path": path, "value": value}],
        }), encoding="utf-8")
        output = work / f"pll-address-{label}"
        status, log = render(executable, family, config, output)
        if label == "conflict":
            markers = ("extra_regs[0].value", "register_binding", "nodes['pll'].regs['bypass']",
                       "pll.control.bypass", "0x100")
            if status != 1 or output.exists() or any(marker not in log for marker in markers):
                raise ValueError(f"an extra write overrode a programmed PLL bit: {log}")
            continue
        if status:
            raise ValueError(f"valid {label} write was rejected: {log}")
        pair = tuple((output / name).read_bytes() for name in ("pll_mini.c", "pll_mini.h"))
        if label == "duplicate" and pair != products[0]:
            raise ValueError("an already programmed PLL bit produced a duplicate configuration step")
        if label == "preserve" and (
            b"REG_PLL_AUX_ADDR" not in pair[0]
            or b"cpu_config_write(step->addr, (data & ~0x20000000) | step->value);" not in pair[0]
            or pair[0].index(b"cpu_config_read(&data, step->addr);") < pair[0].index(b"if (pll_mini_wait_lock(")
        ):
            raise ValueError("the post-lock update did not preserve the PLL register")
    return 1


def check_pll_narrow_coefficients(executable: str, family: Path, work: Path, data: dict) -> int:
    sc = data["nodes"]["pll"]
    inno_regs = {role: f"blk_pll_inno.{role}.{role}" for role in ("lock", "pd", "refdiv", "fbdiv")}
    for group in ("0", "1"):
        for role in ("postdiv1", "postdiv2"):
            inno_regs[f"{role}[{group}]"] = f"blk_pll_inno.{role}_{group}.{role}_{group}"
    inno = sc | {"pll_kind": "inno", "freq": {"0": 48_000_000, "1": 48_000_000}, "regs": inno_regs}
    for variant, pll, key, hz in (
        ("sc", sc, "postdiv2", 60_000_000),
        ("inno", inno, "postdiv2[0]", 48_000_000),
    ):
        regs = pll["regs"] | {key: pll["regs"][key] + "[0]"}
        output = work / f"pll-fit-{variant}"
        config = work / f"pll-fit-{variant}.json"
        config.write_text(json.dumps(data | {"nodes": data["nodes"] | {
            "pll": pll | {"regs": regs},
            "out": {"kind": "clk", "source": "pll" if variant == "sc" else "pll[0]", "freq": hz},
        }}), encoding="utf-8")
        status, log = render(executable, family, config, output)
        if status:
            raise ValueError(f"valid {variant} alternative rejected: {log}")
        source = (output / "pll_mini.c").read_text(encoding="utf-8")
        cfg = {key: int(value) for key, value in re.findall(r"\b(\w+) = (\d+);", source)}
        for suffix in ("",) if variant == "sc" else ("_0", "_1"):
            raw = tuple(cfg[f"{role}{suffix}"] for role in ("postdiv1", "postdiv2"))
            offsets = 0 if variant == "sc" else 1
            first, second = (item + offsets for item in raw)
            if ((suffix != "_1" and raw[1] != 1)
                    or 24_000_000 * cfg["fbdiv"] // (cfg["refdiv"] * first * second) != hz):
                raise ValueError(f"invalid {variant} frequencies after decoding generated fields: {cfg}")
    return 0


def check_ralf_access(executable: str, family: Path, work: Path, data: dict) -> int:
    tool_name = "ralfconv.exe" if os.name == "nt" else "ralfconv"
    solver_name = "consolver.exe" if os.name == "nt" else "consolver"
    local = ROOT / ".codex/toolchain.local.json"
    configured = json.loads(local.read_text(encoding="utf-8")) if local.is_file() else {}
    converter = Path(os.environ.get("RALFCONV_BINDING_EXECUTABLE") or configured.get(
        "ralfconv_binding", family / "bin" / tool_name,
    ))
    if not converter.is_file():
        raise ValueError("RALF access tests require ralfconv with flat-binding support")
    template = work / "access-template"
    shutil.copytree(family, template, ignore=shutil.ignore_patterns("bin", "__pycache__", ".cursor"))
    (template / "bin").mkdir()
    shutil.copy2(converter, template / "bin" / tool_name)
    shutil.copy2(family / "bin" / solver_name, template / "bin" / solver_name)

    config = work / "access.json"
    typed_ralf = work / "access-input.ralf"
    typed_nodes = {
        "ref": {"kind": "source", "freq": 24_000_000},
        "access_gate": {"kind": "gate", "source": "ref", "reg": "control.state.gate_en"},
        "dest": {"kind": "clk", "source": "access_gate", "freq": 24_000_000},
    }
    gate_data = {"ralf": typed_ralf.name, "nodes": typed_nodes}

    def gate_ralf(access: str, alias_bit: int | None = None) -> str:
        alias = ("" if alias_bit is None else
                 f"register status @0 {{ bytes 4; field flag @{alias_bit} {{ bits 1; access ro; }} }} ")
        return ("block control { bytes 4; register state { bytes 4; "
                f"field gate_en @0 {{ bits 1; {access} }} }} {alias}}}\n")

    def generate(label: str, values: dict, *, strict: bool = True, target: Path = template):
        output = work / label
        config.write_text(json.dumps(values | {
            "settings": values.get("settings", {}) | {"strict_ralf_access": strict},
        }), encoding="utf-8")
        status, log = render(executable, target, config, output)
        return output, status, log

    def reject(label: str, values: dict, *markers: str) -> None:
        output, status, log = generate(label, values)
        if not status or output.exists() or any(marker not in log for marker in markers):
            raise ValueError(f"{label}: expected access diagnostic without output: {log}")

    typed_ralf.write_text(gate_ralf("access rw;"), encoding="utf-8")
    legacy, status, log = generate("access-legacy", gate_data, strict=False, target=family)
    if status:
        raise ValueError(log)
    valid, status, log = generate("access-rw", gate_data)
    filenames = ("pll_mini.c", "pll_mini.h")
    if status or any((valid / f).read_bytes() != (legacy / f).read_bytes() for f in filenames):
        raise ValueError(f"strict access changed the valid gate configuration: {log}")

    typed_ralf.write_text(gate_ralf("access wo;"), encoding="utf-8")
    writable, status, log = generate("access-wo", gate_data)
    if status or any((writable / f).read_bytes() != (valid / f).read_bytes() for f in filenames):
        raise ValueError(f"a direct write to wo must not require a read: {log}")

    typed_ralf.write_text(gate_ralf("access rw;", 1), encoding="utf-8")
    disjoint, status, log = generate("access-alias-disjoint", gate_data)
    if status or any((disjoint / f).read_bytes() != (valid / f).read_bytes() for f in filenames):
        raise ValueError(f"a disjoint ro alias must not block a direct write: {log}")
    typed_ralf.write_text(gate_ralf("access rw;", 0), encoding="utf-8")
    reject("access-alias-overlap", gate_data, "register_binding", "nodes.access_gate.reg",
           "control.status.flag", "access 'ro'", "write")

    typed_ralf.write_text(gate_ralf("access ro;"), encoding="utf-8")
    reject("access-ro", gate_data | {"nodes": typed_nodes | {
        "access_gate": typed_nodes["access_gate"] | {"access": "rw"},
    }}, "register_binding", "access_gate", "control.state.gate_en", "access 'ro'", "write")
    reject("access-extra-ro", gate_data | {
        "nodes": {key: value for key, value in typed_nodes.items() if key != "access_gate"}
                 | {"dest": typed_nodes["dest"] | {"source": "ref"}},
        "extra_regs": [{"path": "control.state.gate_en", "value": 1}],
    }, "register_binding", "extra_regs[0].path", "access 'ro'", "write")
    typed_ralf.write_text(gate_ralf(""), encoding="utf-8")
    reject("access-absent", gate_data, "register_binding", "access_gate", "undeclared", "write")
    typed_ralf.write_text(gate_ralf("access w1c;"), encoding="utf-8")
    reject("access-unsupported", gate_data, "register_binding", "access_gate", "access 'w1c'", "write")

    normal = Path(data["ralf"]).read_text(encoding="utf-8")
    pll_data = data | {"ralf": typed_ralf.name}
    typed_ralf.write_text(normal, encoding="utf-8")
    output, status, log = generate("access-pll-normal", pll_data)
    if status or b"REG_BLK_PLL_SC_STAT_ADDR" not in (output / "pll_mini.c").read_bytes():
        raise ValueError(f"the declared ro lock must remain readable: {log}")
    typed_ralf.write_text(normal.replace("field lock @0 { bits 1; access ro; }",
                                         "field lock @0 { bits 1; access wo; }"), encoding="utf-8")
    reject("access-lock-wo", pll_data, "register_binding", "regs.lock", "access 'wo'", "read")
    typed_ralf.write_text(normal.replace("field fbdiv @16 { bits 12; access rw; }",
                                         "field fbdiv @16 { bits 12; access ro; }"), encoding="utf-8")
    reject("access-rmw-ro", pll_data, "register_binding", "regs.fbdiv", "access 'ro'", "read-modify-write")
    prefix, block, rest = normal.partition("block blk_pll_sc {")
    sc, separator, suffix = rest.partition("\nblock ")
    anchor = "field refdiv @0 { bits 6; access rw; }"
    if not block or not separator or sc.count(anchor) != 1:
        raise ValueError("PLL RMW test could not identify its register")
    typed_ralf.write_text(prefix + block + sc.replace(
        anchor, anchor + "\n    field write_only @6 { bits 1; access wo; }",
    ) + separator + suffix, encoding="utf-8")
    reject("access-rmw-unreadable-peer", pll_data, "register_binding", "blk_pll_sc.div.write_only",
           "access 'wo'", "read-modify-write")
    sc_body, close, sc_tail = sc.rpartition("}")
    if not close:
        raise ValueError("PLL RMW test could not identify the end of its block")
    alias = "  register write_alias @'h104 { bytes 4; field write_only @6 { bits 1; access wo; } }\n"
    typed_ralf.write_text(prefix + block + sc_body + alias + close + sc_tail + separator + suffix,
                          encoding="utf-8")
    reject("access-rmw-unreadable-alias", pll_data, "register_binding", "blk_pll_sc.write_alias.write_only",
           "access 'wo'", "read-modify-write")
    return 9


def step_terms(source: str) -> list[tuple[str, list[tuple[str, str]]]]:
    _, start, tail = source.partition("pll_mini_config_steps[] = {")
    steps, end, _ = tail.partition("};")
    if not start or not end:
        raise ValueError("missing step array")
    steps = "\n".join(line.partition("//")[0] for line in steps.splitlines())
    return [(name, re.findall(r"\((0x[0-9A-F]+)\s*<<\s*(\d+)\s*\)", expr))
            for name, expr in re.findall(r"\{\s*(REG_\w+_ADDR)\s*,([^}]+)\}", steps)]


def step_word(output: Path, address: str) -> int:
    source = (output / "pll_mini.c").read_text(encoding="utf-8")
    words = [terms for name, terms in step_terms(source) if name == address]
    if len(words) != 1:
        raise ValueError(f"{address}: expected one write, got {words}")
    word = 0
    for value, shift in words[0]:
        word |= int(value, 16) << int(shift)
    return word


def check_step_overlaps(executable: str, family: Path, work: Path) -> None:
    model = work / "step-overlaps.ralf"
    model.write_text(
        "block demo { bytes 16;\n"
        + "".join(f" register {name} @'h{index * 4:X} {{ bytes 4; field value @0 {{ bits 8; }} }}\n"
                  for index, name in enumerate(("split", "repeat", "gate")))
        + "}\n",
        encoding="utf-8",
    )
    config = work / "step-overlaps.json"
    config.write_text(json.dumps({
        "ralf": model.name,
        "settings": {"gate_reg_high_means_open": True},
        "nodes": {
            "ref": {"kind": "source", "freq": 24_000_000},
            "gate": {"kind": "gate", "source": "ref", "reg": "demo.gate.value[0]"},
            "out": {"kind": "clk", "source": "gate", "freq": 24_000_000},
        },
        "extra_regs": [
            {"path": "demo.split.value", "value": 255},
            {"path": "demo.repeat.value", "value": 255},
            {"path": "demo.gate.value[3:0]", "value": 9},
            {"path": "demo.split.value[5:2]", "value": 0},
            {"path": "demo.repeat.value[7:0]", "value": 0},
        ],
    }), encoding="utf-8")
    output = work / "step-overlaps"
    status, log = render(executable, family, config, output)
    if status:
        raise ValueError(log)
    actual = step_terms((output / "pll_mini.c").read_text(encoding="utf-8"))
    expected = [
        ("REG_DEMO_SPLIT_ADDR", [("0x3", "0"), ("0x0", "2"), ("0x3", "6")]),
        ("REG_DEMO_REPEAT_ADDR", [("0x0", "0")]),
        ("REG_DEMO_GATE_ADDR", [("0x9", "0")]),
    ]
    if actual != expected:
        raise ValueError(f"wrong step merge: {actual}")


def check_shared_control_slices(executable: str, family: Path, work: Path, data: dict) -> int:
    register = "blk_div0.ctrl"
    cases = (
        ("conflict", "5:2", 12_000_000, False, None),
        ("compatible", "5:2", 4_000_000, False, 5),
        ("disjoint", "7:4", 12_000_000, False, 17),
        ("same", "3:0", 12_000_000, False, 1),
        ("excluded", "5:2", 12_000_000, True, 1),
    )
    for label, right_slice, left_freq, exclude_right, expected in cases:
        config = work / f"shared-slice-{label}.json"
        smt = config.with_suffix(".smt2")
        config.write_text(json.dumps({
            "ralf": data["ralf"],
            "settings": {"debug_consolver_smt_path": smt.name},
            "nodes": {
                "ref": data["nodes"]["xtal"],
                "left": {"kind": "div", "source": "ref", "regs": {
                    "rst": f"{register}.rst", "div": f"{register}.div[3:0]",
                }},
                "right": {"kind": "div", "source": "ref", "regs": {
                    "rst": f"{register}.rst", "div": f"{register}.div[{right_slice}]",
                }},
                "left_out": {"kind": "clk", "source": "left", "freq": left_freq},
                "right_out": {"kind": "clk", "source": "right", "freq": 12_000_000, "exclude": exclude_right},
            },
        }), encoding="utf-8")
        output = work / config.stem
        status, log = render(executable, family, config, output)
        if expected is None:
            debug = json.loads(smt.with_suffix(".json").read_text(encoding="utf-8"))
            shared = debug["result"]["shared_fields"]
            if (status != 1 or output.exists() or debug["result"]["status"] != "unsat"
                    or {item["path"] for item in shared} != {
                        f"{register}.div[3:0]", f"{register}.div[5:2]",
                    } or any(not item["storage_expr"].startswith("(mod ") for item in shared)):
                raise ValueError(f"conflicting slices were not diagnosed: {log}")
            continue
        if status:
            raise ValueError(f"{label}: {log}")
        word = step_word(output, "REG_BLK_DIV0_CTRL_ADDR")
        if word >> 8 != expected:
            raise ValueError(f"{label}: expected field {expected}, got {word >> 8}")
        has_projection = "register_slice__" in smt.read_text(encoding="utf-8")
        if has_projection != (label == "compatible"):
            raise ValueError(f"{label}: the solver must only project distinct overlapping slices")
    return 1


def check_solved_extra_regs(executable: str, family: Path, work: Path, data: dict) -> int:
    div_field = "blk_div0.ctrl.div"
    divider = {
        "kind": "div", "source": "ref",
        "regs": {"rst": "blk_div0.ctrl.rst", "div": f"{div_field}[3:0]"},
    }
    selector = {
        "kind": "mux", "source": {"0": "ref", "1": "backup"},
        "reg": "blk_mux_clk.sel.sel", "init_sel": 0,
    }
    cases = (
        ("freq_conflict", divider, 12_000_000, [(f"{div_field}[1:0]", 2)], None),
        ("source_conflict", selector, 24_000_000, [(selector["reg"], 1)], None),
        ("ordered_bits", divider, 12_000_000,
         [(f"{div_field}[3:0]", 3), (f"{div_field}[1:0]", 1)], 1),
        ("compatible_bits", divider, 8_000_000, [(f"{div_field}[1:0]", 2)], 2),
    )
    rejected = 0
    for label, control, frequency, extras, expected in cases:
        config = work / f"solved-extra-{label}.json"
        smt = config.with_suffix(".smt2")
        config.write_text(json.dumps({
            "ralf": data["ralf"],
            "nodes": {
                "ref": data["nodes"]["xtal"],
                "backup": data["nodes"]["xtal"],
                "control": control,
                "out": {"kind": "clk", "source": "control", "freq": frequency},
            },
            "extra_regs": [{"path": path, "value": value} for path, value in extras],
            "settings": {"debug_consolver_smt_path": smt.name},
        }), encoding="utf-8")
        output = work / config.stem
        status, log = render(executable, family, config, output)
        if expected is None:
            if status != 1 or output.exists() or "solve/unsat" not in log:
                raise ValueError(f"{label}: expected an unsatisfiable override: {log}")
            payload = json.loads(smt.with_suffix(".json").read_text(encoding="utf-8"))
            result = payload["result"]
            required = {"extra_regs[0].path", "extra_regs[0].value",
                        "nodes['control'].reg" if label == "source_conflict" else "nodes['control'].regs.div"}
            conflicts = [row for row in result["conflicts"] if "__extra_register__" in row["rule"]]
            if result["status"] != "unsat" or not any(required <= set(row["paths"]) for row in conflicts):
                raise ValueError(f"{label}: missing winning override or node binding from diagnostic core")
            rejected += 1
            continue
        if status:
            raise ValueError(f"{label}: {log}")
        word = step_word(output, "REG_BLK_DIV0_CTRL_ADDR")
        if word >> 8 != expected:
            raise ValueError(f"{label}: expected final control bits {expected}, got {word >> 8}")
    return rejected


def check_fixed_controls(executable: str, family: Path, work: Path, data: dict) -> int:
    gate_field = "blk_gate0.en.en"
    gate = {"kind": "gate", "source": "ref", "reg": gate_field}
    div = {"kind": "div", "source": "ref", "regs": {
        "rst": "blk_div0.ctrl.rst", "div": "blk_div0.ctrl.div",
    }}
    dto = {"kind": "dto", "source": "ref", "regs": {
        key: f"blk_dto0.ctrl.{key}" for key in ("rst", "step", "bypass")
    }}
    cases = (
        ("gate", gate, 24_000_000, {"gate_reg_high_means_open": True}, "reg", gate_field, 0),
        ("reset", div, 12_000_000, {}, "regs.rst", div["regs"]["rst"], 0),
        ("bypass", dto, 12_000_000, {}, "regs.bypass", dto["regs"]["bypass"], 1),
    )
    for label, node, frequency, settings, role, path, value in cases:
        config = work / f"fixed-{label}.json"
        smt = config.with_suffix(".smt2")
        config.write_text(json.dumps({
            "ralf": data["ralf"],
            "nodes": {
                "ref": data["nodes"]["xtal"],
                "device": node,
                "out": {"kind": "clk", "source": "device", "freq": frequency},
            },
            "extra_regs": [{"path": path, "value": value}],
            "settings": settings | {"debug_consolver_smt_path": smt.name},
        }), encoding="utf-8")
        output = work / config.stem
        status, log = render(executable, family, config, output)
        if status != 1 or output.exists() or "solve/unsat" not in log:
            raise ValueError(f"{label}: conflicting fixed control was allowed: {log}")
        result = json.loads(smt.with_suffix(".json").read_text(encoding="utf-8"))["result"]
        expected = {f"nodes['device'].{role}", "extra_regs[0].value"}
        if not any(expected <= set(row["paths"]) for row in result["conflicts"]):
            raise ValueError(f"{label}: the solver did not report the fixed-control conflict")

    config = work / "fixed-shared.json"
    config.write_text(json.dumps({
        "ralf": data["ralf"],
        "nodes": {
            "ref": data["nodes"]["xtal"],
            "device": div,
            "gate": gate | {"source": "device", "reg": "blk_div0.ctrl.div[0]"},
            "out": {"kind": "clk", "source": "gate", "freq": 8_000_000},
        },
    }), encoding="utf-8")
    output = work / config.stem
    status, log = render(executable, family, config, output)
    if status or step_word(output, "REG_BLK_DIV0_CTRL_ADDR") != 0x201:
        raise ValueError(f"compatible active-low gate and divider did not share the field: {log}")
    return len(cases)


def check_physical_address_aliases(executable: str, family: Path, work: Path, data: dict) -> int:
    model = work / "step-address-aliases.ralf"
    model.write_text(
        "block controls { bytes 4;\n"
        " register functional @'h10 { bytes 4; field enable @0 { bits 1; } }\n"
        " register startup @'h10 { bytes 4; field enable_alias @0 { bits 1; }"
        " field option @4 { bits 1; } }\n"
        " register pre @'h04 { bytes 4; field option @0 { bits 1; } }\n"
        "}\n",
        encoding="utf-8",
    )
    nodes = {
        "ref": data["nodes"]["xtal"],
        "gate": {"kind": "gate", "source": "ref", "reg": "controls.functional.enable"},
        "out": {"kind": "clk", "source": "gate", "freq": 24_000_000},
    }
    config = work / "step-address-aliases.json"
    debug = config.with_suffix(".smt2")

    def generate(label, node_map, extras):
        output = work / f"alias-{label}"
        config.write_text(json.dumps({
            "ralf": model.name, "nodes": node_map,
            "extra_regs": [{"path": path, "value": value} for path, value in extras],
            "settings": {"gate_reg_high_means_open": True, "debug_consolver_smt_path": debug.name},
        }), encoding="utf-8")
        status, log = render(executable, family, config, output)
        return output, status, log

    output, status, log = generate("disjoint", nodes, [
        ("controls.startup.option", 1), ("controls.pre.option", 1),
    ])
    if status:
        raise ValueError(log)
    terms = step_terms((output / "pll_mini.c").read_text(encoding="utf-8"))
    if terms != [
        ("REG_CONTROLS_PRE_ADDR", [("0x1", "0")]),
        ("REG_CONTROLS_FUNCTIONAL_ADDR", [("0x1", "0"), ("0x1", "4")]),
    ]:
        raise ValueError(f"alias fields did not merge into the first device's step: {terms}")

    output, status, log = generate("conflict-extra", nodes, [("controls.startup.enable_alias", 0)])
    if status != 1 or output.exists() or "solve/unsat" not in log:
        raise ValueError(f"an alias overrode an enabled gate: {log}")
    result = json.loads(debug.with_suffix(".json").read_text(encoding="utf-8"))["result"]
    if not any({"nodes['gate'].reg", "extra_regs[0].path", "extra_regs[0].value"} <= set(row["paths"])
               for row in result["conflicts"]):
        raise ValueError("the conflict did not identify both bindings")

    with_divider = nodes | {
        "divider": {"kind": "div", "source": "gate", "regs": {
            "rst": "controls.startup.option", "div": "controls.startup.enable_alias",
        }},
        "out": nodes["out"] | {"source": "divider"},
    }
    output, status, log = generate("conflict-device", with_divider, [])
    if status != 1 or output.exists() or "solve/unsat" not in log:
        raise ValueError(f"two controls solved to different values for one physical bit: {log}")
    result = json.loads(debug.with_suffix(".json").read_text(encoding="utf-8"))["result"]
    shared = {(row["address"], row["path"]) for row in result["shared_fields"]}
    if not {(0x10, "controls.startup.enable_alias"), (0x10, "controls.functional.enable")} <= shared:
        raise ValueError(f"address sharing lost the original RALF bindings: {shared}")
    return 2


def check_divider_load(executable: str, family: Path, work: Path, data: dict) -> None:
    config = work / "divider-load.json"
    outputs = {}
    for load in ((), ("load",)):
        nodes = data["nodes"] | {
            name: {
                "kind": "div", "div_kind": name, "source": "xtal", "init_ratio": 3,
                "regs": {role: f"blk_{name}0.ctrl.{role}" for role in ("rst", *roles, *load)},
            }
            for name, roles in (("div", ("div",)), ("dto", ("bypass", "step")))
        }
        config.write_text(json.dumps(data | {"nodes": nodes}), encoding="utf-8")
        output = work / ("with-load" if load else "without-load")
        status, log = render(executable, family, config, output)
        if status:
            raise ValueError(log)
        outputs[bool(load)] = (output / "pll_mini.c").read_text(encoding="utf-8")
    for name in ("DIV", "DTO"):
        address = f"REG_BLK_{name}0_CTRL_ADDR"
        if any(address not in source for source in outputs.values()):
            raise ValueError(f"divider programming missing for {name}")
    if "load=1" not in outputs[True] or "load=1" in outputs[False]:
        raise ValueError("incorrect DTO load control")


def check_divider_max_ratio(executable: str, family: Path, work: Path, data: dict) -> int:
    model = work / "divider-envelope.ralf"
    model.write_text(
        "block divider { bytes 4; register control @'h0 { bytes 4;"
        " field rst @0 { bits 1; access rw; } field div @1 { bits 15; access rw; } } }\n",
        encoding="utf-8",
    )
    divider = {"kind": "div_n", "source": "ref", "regs": {
        "rst": "divider.control.rst", "div": "divider.control.div",
    }}
    config = work / "divider-envelope.json"
    cases = (
        ("identity", 128, {"init_ratio": 1}, 1, ()),
        ("seven-bit", 128, {}, 128, ()),
        ("fifteen-bit", 32_768, {"init_ratio": 32_768}, 32_768, ()),
        ("limit", 128, {"init_ratio": 129}, 128, ("nodes.div.init_ratio", "ratio_range")),
        ("width", 32_768, {"init_ratio": 32_768,
          "regs": divider["regs"] | {"div": "divider.control.div[13:0]"}},
         32_768, ("solve/unsat", "div")),
    )
    for label, maximum, overrides, ratio, markers in cases:
        output = work / f"divider-envelope-{label}"
        config.write_text(json.dumps({
            "ralf": model.name,
            "nodes": {
                "ref": data["nodes"]["xtal"] | {"freq": 32_768_000},
                "div": divider | {"max_ratio": maximum} | overrides,
                "out": {"kind": "clk", "source": "div", "freq": 32_768_000 // ratio},
            },
            "settings": {"period_tolerance": 0},
        }), encoding="utf-8")
        status, log = render(executable, family, config, output)
        if markers:
            if status != 1 or output.exists() or any(marker not in log for marker in markers):
                raise ValueError(f"expected divider range rejection ({label}): {log}")
        elif status or step_word(output, "REG_DIVIDER_CONTROL_ADDR") != 1 | ((ratio - 1) << 1):
            raise ValueError(f"divider did not encode ratio {ratio} as N-1: {log}")
    return sum(bool(case[-1]) for case in cases)


def check_ratio_binding(executable: str, family: Path, work: Path, data: dict) -> int:
    config = work / "ratio-binding.yaml"
    source = work / "ratio-binding-nodes.json"
    config.write_text(f"ralf: {json.dumps(data['ralf'])}\nnodes: !include {source.name}\n", encoding="utf-8")
    for kind in ("div_n", "dto_n"):
        nodes = {
            "ref": {"kind": "source", "freq": 24_000_000},
            "divider": {"kind": kind, "source": "ref", "control_connections": {"div_cfg": "metadata"}},
            "out": {"kind": "clk", "source": "divider", "freq": 12_000_000},
        }
        source.write_text(json.dumps(nodes), encoding="utf-8")
        output = work / f"{kind}-without-ratio-binding"
        status, log = render(executable, family, config, output)
        markers = ("ValidationError", "nodes.divider.source", "register_binding", source.name)
        if status != 1 or output.exists() or any(marker not in log for marker in markers):
            raise ValueError(f"expected a missing {kind} ratio binding to be rejected: {log}")
    return 2


def check_bus_ratio_binding(executable: str, family: Path, work: Path, data: dict) -> int:
    nodes = {
        "ref": {"kind": "source", "freq": 24_000_000},
        "backup": {"kind": "source", "freq": 8_000_000},
        "device": {"kind": "clk_div_with_clken", "source": "ref"},
        "out": {"kind": "clk", "source": "device[hclk]", "freq": 8_000_000},
    }
    config = work / "bus-ratio.json"

    def generate(label, graph):
        config.write_text(json.dumps({"ralf": data["ralf"], "nodes": graph}), encoding="utf-8")
        output = work / label
        status, log = render(executable, family, config, output)
        return output, status, log

    output, status, log = generate("bus-unbound", nodes)
    markers = ("solve/unsat", "device", "missing_ratio_binding__hclk", "regs.div")
    if status != 1 or output.exists() or any(marker not in log for marker in markers):
        raise ValueError(f"expected missing bus ratio binding: {log}")

    graph = nodes | {
        "core_out": {"kind": "clk", "source": "device[clk_arm_core]", "freq": 24_000_000},
        "out": nodes["out"] | {"source": "selector"},
        "selector": {"kind": "mux", "source": {"0": "device[hclken]", "1": "backup"},
                     "reg": "blk_mux_clk.sel.sel"},
    }
    output, status, log = generate("bus-with-valid-alternate", graph)
    if status or step_word(output, "REG_BLK_MUX_CLK_SEL_ADDR") != 1:
        raise ValueError(f"an unbound bus was selected, or core passthrough was lost: {log}")
    return 1


def check_dto_quantization(executable: str, family: Path, work: Path, data: dict, *,
                           init_ratio: int | None) -> int:
    dto = {"kind": "dto_n", "source": "dto_ref", "regs": {
        "rst": "blk_dto_n0.ctrl.rst",
        "bypass": "blk_dto_n0.ctrl.bypass",
        "step": "blk_dto_n0.ctrl.step",
    }}
    label = "solved-ratio" if init_ratio is None else "fixed-ratio"
    if init_ratio is not None:
        dto["init_ratio"] = init_ratio
    config = work / f"dto-{label}.json"
    for target in (30, 50):
        nodes = {
            "dto_ref": {"kind": "source", "freq": 1_000_000_000},
            "quantized_dto": dto,
            "dto_out": {"kind": "clk", "source": "quantized_dto", "freq": target},
        }
        config.write_text(json.dumps({"ralf": data["ralf"], "nodes": nodes}), encoding="utf-8")
        output = work / f"dto-{label}-{target}"
        status, log = render(executable, family, config, output)
        if target == 50:
            if (not status or output.exists() or "solve/unsat" not in log
                    or "quantized_dto" not in log or "dto_out" not in log):
                raise ValueError(f"expected DTO quantization rejection ({label}): {log}")
            continue
        if status:
            raise ValueError(f"valid quantized frequency was rejected ({label}): {log}")
        word = step_word(output, "REG_BLK_DTO_N0_CTRL_ADDR")
        step = word >> 7
        if ((word & 0x7F) != 1 or step != 1
                or not 30 * 99 * (1 << 25) <= 1_000_000_000 * step * 100 <= 30 * 101 * (1 << 25)):
            raise ValueError(f"emitted fields do not realize the quantized frequency: {word:#x}")
    return 1


def main() -> None:
    family = ROOT / FAMILY
    executable = renderer()
    workspace = ROOT / ".agent-tmp"
    workspace.mkdir(exist_ok=True)
    data = {
        "ralf": str(family / "example/normal.ralf"),
        "nodes": {
            "xtal": {"kind": "source", "freq": 24000000},
            "pll": {
                "kind": "pll", "pll_kind": "sc", "source": "xtal", "freq": 60000000,
                "regs": {
                    "lock": "blk_pll_sc.stat.lock",
                    **{field: f"blk_pll_sc.pd.{field}" for field in
                       ("vocpd", "postdivpd", "dsmpd", "pd", "bypass")},
                    **{field: f"blk_pll_sc.div.{field}" for field in
                       ("refdiv", "postdiv2", "postdiv1", "fbdiv")},
                },
            },
            "out": {"kind": "clk", "source": "pll", "freq": 60000000},
        },
        "settings": {},
    }
    profiles = {}
    rejected = 0
    with (tempfile.TemporaryDirectory(prefix="pll-mini-generation-", dir=workspace) as directory,
          ThreadPoolExecutor(max_workers=7) as independent):
        work = Path(directory)
        virtual_links = independent.submit(check_virtual_links, executable, family, work, data)
        dto = [independent.submit(check_dto_quantization, executable, family, work, data,
                                  init_ratio=ratio) for ratio in (20_000_000, None)]
        bus = independent.submit(check_bus_ratio_binding, executable, family, work, data)
        address_aliases = independent.submit(check_physical_address_aliases, executable, family, work, data)
        fixed_controls = independent.submit(check_fixed_controls, executable, family, work, data)
        solved_extras = independent.submit(check_solved_extra_regs, executable, family, work, data)
        shared_slices = independent.submit(check_shared_control_slices, executable, family, work, data)
        layered = independent.submit(check_layered_example, executable, family, work)
        access = independent.submit(check_ralf_access, executable, family, work, data)
        word = independent.submit(check_register_word, executable, family, work, data)
        diagnostics = [independent.submit(check, executable, family, work, data) for check in
                       (check_kind_diagnostics, check_logical_names,
                        check_located_graph_and_binding_errors, check_mux_input_numbers,
                        check_node_metadata, check_ratio_binding, check_pll_shared_write,
                        check_pll_narrow_coefficients, check_pll_address_aliases,
                        check_divider_max_ratio)]
        load_protocol = independent.submit(check_divider_load, executable, family, work, data)
        overlaps = independent.submit(check_step_overlaps, executable, family, work)
        config = work / "input.json"
        for label, limit in (("default", None), ("explicit", 3), ("zero", 0), ("larger_than_int", 2**31)):
            settings = {} if limit is None else {"lock_poll_attempts": limit}
            config.write_text(json.dumps(data | {"settings": settings}), encoding="utf-8")
            output = work / label
            status, log = render(executable, family, config, output)
            if label in {"zero", "larger_than_int"}:
                if not status or "ValidationError" not in log or "lock_poll_attempts" not in log:
                    raise ValueError(f"expected bound error: {log}")
                rejected += 1
                continue
            if status:
                raise ValueError(log)
            source = (output / "pll_mini.c").read_text(encoding="utf-8")
            header = (output / "pll_mini.h").read_text(encoding="utf-8")
            if (f"#define PLL_MINI_LOCK_POLL_ATTEMPTS {limit or 10000}U" not in source
                    or "attempt < PLL_MINI_LOCK_POLL_ATTEMPTS" not in source
                    or 'if (pll_mini_wait_lock(REG_BLK_PLL_SC_STAT_ADDR) != 0)\n        return -1;' not in source
                    or 'extern int pll_mini_config(void);' not in header):
                raise ValueError("missing lock budget or public failure path")
            profiles[label] = {"attempts": limit or 10000}
        rejected += check_import(executable, family, work, data)
        rejected += sum(result.result() for result in (virtual_links, *diagnostics, *dto))
        rejected += bus.result()
        load_protocol.result()
        overlaps.result()
        rejected += layered.result()
        rejected += word.result()
        rejected += access.result()
        rejected += shared_slices.result()
        rejected += solved_extras.result()
        rejected += fixed_controls.result()
        rejected += address_aliases.result()
    print(json.dumps({"passed": True, "family": FAMILY, "profiles": profiles, "rejected_controls": rejected}))


if __name__ == "__main__":
    main()
