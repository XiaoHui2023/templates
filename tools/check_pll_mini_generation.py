"""Verify pll_mini generation, register programming and diagnostics."""
from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from itertools import product
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from check_template_pruning import ROOT, renderer


FAMILY = "src/c/pll_mini"


def render(executable: str, family: Path, config: Path, output: Path) -> tuple[int, str]:
    result = subprocess.run([executable, str(family), str(config), str(output)], capture_output=True,
                            timeout=20, env=os.environ | {"PYTHONIOENCODING": "utf-8"})
    return result.returncode, (result.stdout + result.stderr).decode(errors="replace")


def check_render_context(family: Path) -> None:
    import yaml
    from jinja2 import Environment, FileSystemLoader, StrictUndefined
    from models import Models

    config = yaml.safe_load((family / "example/normal.yaml").read_text(encoding="utf-8"))
    config["ralf"] = str(family / config["ralf"])
    model = Models.model_validate(config)
    attributes = {"settings": model.settings, "config_plan": model.config_plan,
                  "header_address_plan": model.header_address_plan}
    env = Environment(loader=FileSystemLoader(family), undefined=StrictUndefined)
    for mode in ("python", "json"):
        mapping = model.model_dump(by_alias=True, mode=mode)
        if set(mapping) - set(Models.model_fields) != {"config_plan", "header_address_plan"}:
            raise ValueError("render context exposes an unexpected derived field")
        for name in ("pll_mini.c.j2", "pll_mini.h.j2"):
            template = env.get_template(name)
            if template.render(mapping) != template.render(attributes):
                raise ValueError(f"serialized context changes {name}")
    if (model.config_plan is not attributes["config_plan"]
            or model.header_address_plan is not attributes["header_address_plan"]):
        raise ValueError("serialization did not retain the existing plans")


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
    if not status or "FileNotFoundError" not in log or bindings.name not in re.sub(r"[\s\u2502]+", "", log):
        raise ValueError(f"expected a missing input diagnostic: {log}")
    return 2


def check_divider_load(executable: str, family: Path, work: Path, data: dict) -> None:
    config = work / "divider-load.json"
    outputs = {}
    for load in ((), ("load",)):
        nodes = data["nodes"] | {
            name: {
                "kind": "div_div" if name == "div" else "div_dto",
                "source": "xtal", "init_ratio": 3,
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


def check_source_endpoints(executable: str, family: Path, work: Path, data: dict) -> int:
    from pydantic import ValidationError
    from models import Models

    nodes = {
        "xtal": data["nodes"]["xtal"],
        "divider": {
            "kind": "div_div", "source": "xtal", "init_ratio": 2,
            "regs": {role: f"blk_div0.ctrl.{role}" for role in ("rst", "div")},
        },
        "out": {"kind": "clock", "source": "divider", "freq": 12000000},
    }

    def generate(label, graph, expected=()):
        output = work / f"endpoint-{label}"
        config = output.with_suffix(".json")
        config.write_text(json.dumps(data | {"nodes": graph}), encoding="utf-8")
        status, log = render(executable, family, config, output)
        files = tuple(output / name for name in ("pll_mini.c", "pll_mini.h"))
        if expected:
            if not status or not all(text in log for text in expected) or any(p.exists() for p in files):
                raise ValueError(f"{label}: expected rejection {expected}: {log}")
            return None
        if status:
            raise ValueError(f"{label}: {log}")
        return tuple(path.read_bytes() for path in files)

    def reject(label, graph, expected):
        try:
            Models.model_validate(data | {"nodes": graph})
        except ValidationError as error:
            if all(text in str(error) for text in expected):
                return
            raise ValueError(f"{label}: expected {expected}: {error}") from error
        raise ValueError(f"{label}: invalid source accepted")

    baseline = generate("direct", nodes)
    if b"ratio=2" not in baseline[0]:
        raise ValueError("direct path did not emit the divider setting")
    linked = nodes | {"divider": nodes["divider"] | {"source": "mid"}}
    cases = (
        ("implicit", {"source": "xtal"}, ()),
        ("target", {"source": "xtal", "freq": 24000000}, ()),
        ("conflict", {"source": "xtal", "freq": 23000000}, ("[solve/unsat]", "mid")),
        ("excluded", {"source": "xtal", "exclude": True}, ("divider", "引用器件 'mid'")),
    )
    for label, properties, expected in cases:
        generated = generate(label, linked | {"mid": {"kind": "clock"} | properties}, expected)
        if not expected and generated != baseline:
            raise ValueError(f"{label}: an unnamed intermediate endpoint changed generated C/H")
    reject("cycle", linked | {"mid": {"kind": "clock", "source": "out"}},
           ("循环引用", "mid", "divider", "out"))
    reject("missing", linked, ("divider", "引用器件 'mid'"))
    reject("unexpected-name", nodes | {
        "mid": {"kind": "clock", "source": "xtal"},
        "divider": nodes["divider"] | {"source": "mid[0]"},
    }, ("divider", "mid[0]", "无命名输出"))
    named = nodes | {"pair": {"kind": "pll2", "pll_kind": "DW", "freq": 24000000}}
    generate("named", named | {"divider": nodes["divider"] | {"source": "pair[0]"}})
    reject("missing-name", named | {"divider": nodes["divider"] | {"source": "pair"}},
           ("divider", "pair[0]"))
    reject("unknown-name", named | {"divider": nodes["divider"] | {"source": "pair[9]"}},
           ("divider", "pair[9]", "输出名 '9'"))
    return 1 + len(cases) + 6


def check_divider_width(executable: str, family: Path, work: Path, lane: int) -> int:
    cases = (
        ("wide_initial", 14, "", 128, "init", True),
        ("wide_solved", 14, "", 16384, "search", True),
        ("wide_overflow", 14, "", 16385, "init", False),
        ("slice_edge", 14, "[4:2]", 8, "init", True),
        ("slice_overflow", 14, "[4:2]", 9, "init", False),
        ("idle_slice_overflow", 14, "[4:2]", 9, "idle_init", False),
        ("wide_fixed", 14, "", 128, "fixed", True),
        ("maximum_width", 30, "", 1 << 30, "init", True),
        ("unsupported_width", 31, "", 2, "init", False),
        ("div_n16_8bit", 8, "", 256, "configured", True),
        ("div_n16_17bit", 20, "[18:2]", 131072, "configured", True),
        ("div_n16_17bit_overflow", 20, "[18:2]", 131073, "configured", False),
    )[lane::2]
    for label, width, suffix, ratio, mode, expected in cases:
        ralf = work / f"{label}.ralf"
        ralf.write_text(
            "block blk_div { bytes 4; register ctrl @'h0 { bytes 4; "
            f"field div @0 {{ bits {width}; access rw; }} "
            "field rst @31 { bits 1; access rw; } } }\n",
            encoding="ascii",
        )
        divider = {"kind": "div_n16" if mode == "configured" else "div_div", "source": "xtal"}
        if mode == "fixed":
            divider["ratio"] = ratio
        else:
            divider["regs"] = {"rst": "blk_div.ctrl.rst", "div": f"blk_div.ctrl.div{suffix}"}
        if mode in {"init", "idle_init"}:
            divider["init_ratio"] = ratio
        if mode == "configured":
            divider["ratio"] = ratio
        upstream_hz = ratio * 1_000_000
        target = ({"kind": "clk", "source": "xtal", "freq": upstream_hz}
                  if mode == "idle_init" else {"kind": "clk", "source": "divider", "freq": 1_000_000})
        config = work / f"{label}.json"
        config.write_text(json.dumps({
            "ralf": str(ralf),
            "nodes": {
                "xtal": {"kind": "source", "freq": upstream_hz},
                "divider": divider,
                "out": target,
            },
            "settings": {"period_tolerance": 0.000001, "solve_timeout_ms": 3000},
        }), encoding="utf-8")
        output = work / label
        status, log = render(executable, family, config, output)
        if not expected:
            reason = "1..30" if width == 31 else "[solve/unsat]"
            if not status or "divider" not in log or reason not in log or (output / "pll_mini.c").exists():
                raise ValueError(f"{label}: expected a field-width error: {log}")
            continue
        if status:
            raise ValueError(f"{label}: {log}")
        source = (output / "pll_mini.c").read_text(encoding="utf-8")
        if mode == "fixed":
            if "REG_BLK_DIV_CTRL_ADDR" in source:
                raise ValueError(f"{label}: a fixed ratio emitted a register write")
        else:
            encoded = re.search(r"\(0x([0-9A-F]+)\s*<<\s*(\d+)\s*\)[^\n]*ratio=", source)
            if not encoded or (int(encoded[1], 16), int(encoded[2])) != (ratio - 1, 2 if suffix else 0):
                raise ValueError(f"{label}: incorrect generated N-1 encoding or bit offset")
    return len(cases)


def check_node_input(executable: str, family: Path, work: Path, data: dict) -> int:
    config = work / "node-input.json"
    nodes = data["nodes"]
    sink = nodes["out"]
    annotated = nodes | {
        "xtal": nodes["xtal"] | {"source": "annotation_only"},
        "out": sink | {"description": "output", "description_anchor": ["out"]},
    }
    config.write_text(json.dumps(data | {"nodes": annotated, "description": "layout notes",
        "settings": {"class_regmodel": "sv_only", "strict_kinds": False,
                     "kind_aliases": {"unregistered": "clk"},
                     "plugin": {"unowned": ["notes"], "pll_dw": {"description": "PLL"}}}}), encoding="utf-8")
    output = work / "node-metadata"
    status, log = render(executable, family, config, output)
    if status:
        raise ValueError(log)
    for name in ("pll_mini.c", "pll_mini.h"):
        if (output / name).read_bytes() != (work / "default" / name).read_bytes():
            raise ValueError(f"node metadata changed {name}")

    legacy = {key: val for key, val in sink.items() if key != "freq"} | {"frequence": sink["freq"]}
    missing_source = {key: val for key, val in nodes["pll"].items() if key != "source"}
    cases = (
        ("legacy-only", nodes | {"out": legacy}, "nodes['out'].frequence"),
        ("both-keys", nodes | {"out": sink | legacy}, "nodes['out'].frequence"),
        ("missing-reference", nodes | {"pll": missing_source}, "nodes['pll'].source"),
        ("wrong-type", nodes | {"out": sink | {"freq": "not a number"}}, "nodes['out'].freq"),
    )
    for case, candidate, field in cases:
        config.write_text(json.dumps(data | {"nodes": candidate}), encoding="utf-8")
        output = work / case
        status, log = render(executable, family, config, output)
        if not status or field not in log or (output / "pll_mini.c").exists():
            raise ValueError(f"expected {field} rejection for {case}: {log}")
    return len(cases)


def check_clock_plugins(executable: str, family: Path, work: Path, data: dict) -> int:
    nodes = {
        "root": {"kind": "source", "freq": 32_000_000},
        "divider": {"kind": "div32", "source": "root"},
        "eth": {"kind": "eth_div", "source": "root", "ratio": 8},
        "scan": {"kind": "eth_div", "source": "root", "scan_mode": True},
        "pair": {"kind": "pll2", "pll_kind": "DW", "freq": 12_000_000,
                 "output_config": {"r": {"freq": 24_000_000}}},
        "route": {"kind": "clk_mux_3to3", "sel": 52,
                  "source": {"0": "divider", "1": "eth", "2": "pair[p]"}},
        "single": {"kind": "pll", "pll_kind": "TCI", "freq": 24_000_000},
    }
    outputs = {"route[a]": 1_000_000, "route[b]": 4_000_000, "route[c]": 12_000_000,
               "pair[r]": 24_000_000, "scan": 32_000_000, "single": 24_000_000}
    for i, (source, freq) in enumerate(outputs.items()):
        nodes[f"out{i}"] = {"kind": "clk", "source": source, "freq": freq}
    settings = {"period_tolerance": 0,
                "plugin": {"pll_dw": {"outputs": ["p", "r"]},
                           "clk_mux_3to3": {"outputs": ["a", "b", "c"]}}}

    def produce(label, nodes, settings):
        config = work / f"{label}.json"
        config.write_text(json.dumps({"ralf": data["ralf"], "nodes": nodes, "settings": settings}), encoding="utf-8")
        output = work / label
        status, log = render(executable, family, config, output)
        return status, log, output / "pll_mini.c"

    status, log, source = produce("clock_plugin_routes", nodes, settings)
    if status or "REG_BLK_" in source.read_text(encoding="utf-8"):
        raise ValueError(f"static clock plugins emitted writes or failed: {log}")
    failures = (
        ("divider", {"kind": "unregistered", "exclude": True}, "unknown_kind"),
        ("divider", {"kind": "unregistered"}, "unknown_kind"),
        ("divider", {"outputs": None}, "plugin_owned_outputs"),
        ("divider", {"ratio": 32}, "FIXED_DIVIDER_RATIO"),
        ("divider", {"ratio": None}, "FIXED_DIVIDER_RATIO"),
        ("divider", {"regs": {"div": "blk_div0.ctrl.div"}}, "FIXED_DIVIDER_BINDING"),
        ("route", {"reg": "blk_div0.ctrl.div"}, "six-bit"),
        ("eth", {"external_ratio": "mode"}, "unsupported_startup"),
        ("pair", {"regs": {"p": "blk_div0.ctrl.div"}}, ".source"),
        ("single", {"pll_kind": "INNO"}, "use pll2"),
        ("out0", {"source": "route[0]"}, "unknown output"),
        ("out0", {"freq": 1_100_000}, "[solve/unsat]"),
    )
    for i, (node, patch, reason) in enumerate(failures):
        trial = nodes | {node: nodes[node] | patch}
        status, log, source = produce(f"bad_clock_plugin_{i}", trial, settings)
        if not status or reason not in log or source.exists():
            raise ValueError(f"expected {node} to fail with {reason}: {log}")
    status, log, source = produce("no_clock_kind", nodes | {"unused": {"exclude": True}}, settings)
    if not status or "missing_kind" not in log or source.exists():
        raise ValueError(f"missing kind in excluded node was accepted: {log}")

    original = data["nodes"]["xtal"]
    shared = {role: path for role, path in (
        ("lock", "blk_pll_inno.lock.lock"), ("pd", "blk_pll_inno.pd.pd"),
        ("refdiv", "blk_pll_inno.refdiv.refdiv"), ("fbdiv", "blk_pll_inno.fbdiv.fbdiv"),
    )}
    inno = {
        "kind": "pll2", "pll_kind": "INNO", "source": "root", "regs": shared,
        "output_config": {"0": {"freq": 48_000_000, "group_id": "p"},
                          "1": {"freq": 24_000_000, "group_id": "r"}},
        "output_regs": {str(i): {role: f"blk_pll_inno.{role}_{i}.{role}_{i}"
                                 for role in ("postdiv1", "postdiv2")} for i in range(2)},
    }
    inno_nodes = {"root": original, "pair": inno,
                  "out": {"kind": "clk", "source": "pair[1]", "freq": 24_000_000}}
    status, log, source = produce("pll2_inno", inno_nodes, {})
    if status or not all(f"REG_BLK_PLL_INNO_POSTDIV1_{i}_ADDR" in source.read_text(encoding="utf-8")
                         for i in range(2)):
        raise ValueError(f"INNO output configuration did not program both field groups: {log}")
    annotated = inno_nodes | {"pair": inno | {"output_config": {
        key: cfg | {"description": "port notes"} for key, cfg in inno["output_config"].items()
    }}}
    status, log, candidate = produce("pll2_metadata", annotated, {})
    if status or any((candidate.parent / f"pll_mini.{suffix}").read_bytes() !=
                     (source.parent / f"pll_mini.{suffix}").read_bytes() for suffix in ("c", "h")):
        raise ValueError(f"per-output metadata changed generated artifacts: {log}")
    return len(failures) + 4


def check_extended_kinds(executable: str, family: Path, work: Path, data: dict) -> int:
    root_hz = 824_000_000
    nodes = {"pad": {"kind": "pad_source", "freq": root_hz}}
    controlled = {
        "divider": {"kind": "div", "source": "pad", "ratio": 4},
        "divider_n": {"kind": "div_n", "source": "pad", "ratio": 8},
        "divider_n16": {"kind": "div_n16", "source": "pad", "ratio": 16},
        "dto": {"kind": "dto_n", "source": "pad", "ratio": 1, "regs": {
            role: f"blk_dto_n0.ctrl.{role}" for role in ("rst", "bypass", "step")}},
        "clk_mux": {"kind": "clockmux", "source": {"0": "pad", "1": "divider"}, "sel": 1,
                    "regs": {"reg": "blk_mux_ref_src.sel.sel"}},
        "single": {"kind": "mux2", "source": "pad", "sel": 0},
        "sparse": {"kind": "mux4", "source": {"0": "pad", "2": "divider_n", "3": "divider_n16"}, "sel": 3},
        "cell": {"kind": "occ_clk_cell", "source": "sparse"},
    }
    nodes.update(controlled)
    for divisor in (2, 3, 32, 824):
        kind = f"div{divisor}"
        nodes[kind] = {"kind": kind, "source": "pad"}
        nodes[f"out_{kind}"] = {"kind": "clock", "source": kind, "freq": root_hz // divisor}
    for name, freq in {"clk_mux": root_hz // 4, "single": root_hz,
                       "cell": root_hz // 16, "dto": root_hz}.items():
        nodes[f"out_{name}"] = {"kind": "clock", "source": name, "freq": freq}

    def produce(label, candidate):
        config = work / f"{label}.json"
        output = work / label
        config.write_text(json.dumps({"ralf": data["ralf"], "nodes": candidate,
                                      "settings": {"period_tolerance": 0}}), encoding="utf-8")
        status, log = render(executable, family, config, output)
        return status, log, output / "pll_mini.c"

    status, log, source = produce("extended_kinds", nodes)
    if status:
        raise ValueError(log)
    c = source.read_text(encoding="utf-8")
    if not all(mark in c for mark in ("REG_BLK_MUX_REF_SRC_SEL_ADDR", "clk_mux mux sel=1",
                                      "REG_BLK_DTO_N0_CTRL_ADDR", "bypass=1 step=0")):
        raise ValueError("missing selector or DTO bypass startup programming")
    for index, (node, patch, reason) in enumerate((
        ("pad", {"source": "single"}, "PAD_SOURCE_BINDING"),
        ("div824", {"unfix_ratio": False}, "FIXED_DIVIDER_RATIO"),
        ("div2", {"reg": "blk_mux_ref_src.sel.sel"}, "FIXED_DIVIDER_BINDING"),
        ("single", {"sel": 1}, "sel"),
        ("single", {"source": {"1": "pad"}, "sel": 1}, "MUX_SOURCE_KEYS"),
        ("sparse", {"max_sel": 2}, "MUX_SEL_MISSING"),
        ("clk_mux", {"unfix_sel": True}, "unsupported_startup"),
        ("clk_mux", {"external_sel": "mode"}, "unsupported_startup"),
    )):
        status, log, source = produce(f"invalid_extended_kind_{index}", nodes | {node: nodes[node] | patch})
        if not status or node not in log or reason not in log or source.exists():
            raise ValueError(f"{node}: expected {reason}: {log}")
    return 9


def check_startup_array(executable: str, family: Path, work: Path, data: dict) -> tuple[int, bool]:
    ralf = work / "startup-array.ralf"
    ralf.write_text(Path(data["ralf"]).read_text(encoding="utf-8") + """
block startup {
    bytes 4;
    register route @'h1000 { bytes 4; field drive @5 { bits 6; access rw; } }
    register eth @'h1004 {
        bytes 4; field drive @8 { bits 6; access rw; } field gate @4 { bits 1; access rw; }
    }
    register selector @'h1008 { bytes 4; field drive @3 { bits 2; access rw; } }
}
""", encoding="utf-8")
    nodes = {
        "root": {"kind": "source", "freq": 24_000_000},
        "route": {"kind": "clk_mux_3to3", "source": {"0": "root", "1": "gate", "2": "dw[1]"},
                  "sel": 52, "regs": {"reg": "startup.route.drive"}},
        "gate": {"kind": "gate", "source": "eth", "reg": "startup.eth.gate", "open": False},
        "eth": {"kind": "eth_div", "source": "dw[0]", "ratio": 8, "regs": {"div": "startup.eth.drive"}},
        "dw": {"kind": "pll2", "pll_kind": "DW", "source": "root", "freq": {"0": 48_000_000, "1": 72_000_000}},
        "selector": {"kind": "inv_mux", "source": {"0": "root", "1": "route[1]"}, "sel": 1,
                     "regs": {"reg": "startup.selector.drive"}},
        "out0": {"kind": "clk", "source": "route[0]", "freq": 24_000_000},
        "out1": {"kind": "clk", "source": "selector", "freq": 6_000_000},
        "out2": {"kind": "clk", "source": "route[2]", "freq": 72_000_000},
    }
    settings = {"period_tolerance": 0, "gate_reg_high_means_open": True}

    def produce(label, spec):
        config = work / f"{label}.json"
        output = work / label
        config.write_text(json.dumps({"ralf": str(ralf), "nodes": spec, "settings": settings}),
                          encoding="utf-8")
        status, log = render(executable, family, config, output)
        return status, log, output / "pll_mini.c"

    status, log, source = produce("startup_array", nodes)
    if status:
        raise ValueError(log)
    text = source.read_text(encoding="utf-8")
    if (not all(part in text for part in ("route mux sel=52", "eth ratio=8", "gate gate open", "selector mux sel=1"))
            or text.count("REG_STARTUP_ETH_ADDR") != 1
            or re.findall(r"^(?:static )?(?:int|void) (\w+)\(", text, re.M) != ["pll_mini_config"]
            or text.count("cpu_config_write(") != 1 or "cpu_config_read(" in text
            or "cpu_config_delay" in source.with_suffix(".h").read_text(encoding="utf-8")):
        raise ValueError("ordinary nodes must use the existing merged array and no separate phases")
    cc = os.environ.get("CC") or shutil.which("cc")
    if cc:
        probe = work / ("array_probe.exe" if os.name == "nt" else "array_probe")
        subprocess.run([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(source.parent),
                        str(source), str(ROOT / "tools/pll_mini_array_probe.c"), "-o", str(probe)],
                       check=True, timeout=20)
        subprocess.run([str(probe)], check=True, timeout=5)
    free_route = {key: value for key, value in nodes["route"].items() if key != "sel"}
    status, log, solved = produce("array_solved_route", nodes | {"route": free_route})
    if status or not re.search(r"route mux sel=(36|52)\b", solved.read_text(encoding="utf-8")):
        raise ValueError(f"solver did not preserve the requested three routes: {log}")
    for label, name, patch, reason in (
        ("narrow_eth", "eth", {"regs": {"div": "startup.eth.drive[4:0]"}}, "six-bit"),
        ("narrow_route", "route", {"regs": {"reg": "startup.route.drive[4:0]"}}, "six-bit"),
    ):
        status, log, bad = produce(label, nodes | {name: nodes[name] | patch})
        if not status or reason not in log or bad.exists():
            raise ValueError(f"{label}: expected {reason}: {log}")
    return 4, bool(cc)


def check_pll_field_bounds(executable: str, family: Path, work: Path, data: dict) -> tuple[int, bool]:
    import yaml
    from models import Models

    defaults = yaml.safe_load((family / "example/normal.yaml").read_text(encoding="utf-8"))["nodes"]

    def node(kind, target, slices):
        source = defaults[f"pll_{kind}"]
        regs = {role: path + slices.get(role, "") for role, path in source["regs"].items()}
        public_kind = "pll2" if kind == "inno" else "pll"
        return source | {"kind": public_kind, "freq": target, "regs": regs}

    dw = node("dw", 1_300_000_000, {"fbdiv": "[8:2]"})
    sc = node("sc", 201_600_000, {"fbdiv": "[4:0]"})
    inno = node("inno", {"0": 72_000_000, "1": 48_000_000},
                {"refdiv": "[0]", "fbdiv": "[3:0]", "postdiv2[0]": "[0]", "postdiv2[1]": "[0]"})
    tci = node("tci", 72_000_000, {"clkf": "[1:0]", "bwadj": "[1:0]"})
    fixtures = {"dw": dw, "sc": sc, "inno": inno, "tci": tci}
    nodes = {"xtal": defaults["xtal"], **fixtures,
             "div": {"kind": "div_div", "source": "dw", "init_ratio": 2,
                     "regs": {"div": "blk_div0.ctrl.div", "rst": "blk_div0.ctrl.rst"}},
             "out": {"kind": "clk", "source": "div", "freq": 650_000_000}}
    config = work / "pll-field-bounds.json"
    config.write_text(json.dumps(data | {"nodes": nodes}), encoding="utf-8")
    output = work / "pll-field-bounds"
    status, log = render(executable, family, config, output)
    if status:
        raise ValueError(log)
    code = (output / "pll_mini.c").read_text(encoding="utf-8")

    def words(kind, target):
        fn = code.index(f"static void pll_mini_config_pll_{kind}(")
        branch = code.index(f"case {target}:", fn)
        return {key: int(value) for key, value in
                re.findall(r"\b(\w+) = (\d+);", code[branch:code.index("break;", branch)])}

    dw_values = words("dw", dw["freq"])
    sc_values = words("sc", sc["freq"])
    inno_values = words("inno", inno["freq"]["0"])
    tci_values = words("tci", tci["freq"])
    ref = defaults["xtal"]["freq"]
    dw_actual = ref * dw_values["fbdiv"] // (dw_values["p"] + 1)
    sc_actual = ref * sc_values["fbdiv"] // (sc_values["refdiv"] * sc_values["postdiv1"] * sc_values["postdiv2"])
    inno_actuals = {
        group: ref * inno_values["fbdiv"] // (
            inno_values["refdiv"] * (inno_values[f"postdiv1_{group}"] + 1) * (inno_values[f"postdiv2_{group}"] + 1)
        ) for group in ("0", "1")
    }
    if not (dw_actual == 1_296_000_000 and dw_values["fbdiv"] <= 127
            and "(fbdiv << 2)" in code and "ratio=2" in code and dw_actual // 2 == 648_000_000
            and sc_actual == 200_000_000 and sc_values["fbdiv"] <= 31
            and inno_actuals == inno["freq"] and inno_values["refdiv"] == 1 and inno_values["fbdiv"] <= 15
            and all(inno_values[f"postdiv2_{g}"] <= 1 for g in ("0", "1"))
            and ref * tci_values["clkf"] == tci["freq"] and tci_values["bwadj"] == tci_values["clkf"] <= 3):
        raise ValueError("generated PLL coefficients do not replay the expected legal clocks")
    cc = os.environ.get("CC") or shutil.which("cc")
    if cc:
        probe = work / "pll_field_probe.exe"
        subprocess.run([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(output),
                        str(output / "pll_mini.c"), str(ROOT / "tools/pll_mini_field_probe.c"),
                        "-o", str(probe)], check=True, timeout=20)
        subprocess.run([str(probe)], check=True, timeout=5)

    def model(candidate, source="pll", tolerance=0):
        hz = candidate["freq"]
        if isinstance(hz, dict):
            hz = hz["0"]
        return Models.model_validate(data | {
            "nodes": {"xtal": defaults["xtal"], "pll": candidate,
                      "out": {"kind": "clk", "source": source, "freq": hz}},
            "settings": {"period_tolerance": tolerance},
        })

    wide = model(node("dw", dw["freq"], {}))
    if wide.tree_resolve.by_name["pll"].pll_cfg["fbdiv"] != 325:
        raise ValueError("wide DW field lost its legacy exact coefficient")
    bad = (
        (dw, "pll", "fbdiv=0..127"),
        (sc, "pll", "fbdiv=0..31"),
        (node("inno", inno["freq"], {"fbdiv": "[2:0]"}), "pll[0]", "fbdiv=0..7"),
        (node("tci", 120_000_000, {"bwadj": "[1:0]"}), "pll", "bwadj=0..3"),
        (node("dw", 96_000_000, {"r": "[1:0]"}), "pll", ".regs.r"),
        (sc | {"regs": sc["regs"] | {"postdiv2": sc["regs"]["postdiv1"]}}, "pll", "overlaps"),
    )
    for candidate, source, reason in bad:
        try:
            model(candidate, source).config_plan
        except RuntimeError as err:
            if "[fit]" in str(err) and "nodes['pll']" in str(err) and reason in str(err):
                continue
            raise ValueError(f"expected a node-specific fit error: {reason}: {err}") from err
        raise ValueError(f"accepted unwritable PLL configuration: {reason}")
    return len(fixtures) + 1 + len(bad), bool(cc)


def check_dw_pairs(executable: str, family: Path, work: Path, data: dict) -> tuple[int, bool]:
    roles = {
        "lock": 1, "fbdiv": 10, "prediv": 5, "reset": 1, "pwron": 1, "shift": 8,
        "bypass": 1, "divvcor": 4, "r": 3, "p": 3, "divvcop": 4, "enr": 1, "enp": 1,
    }
    ralf = work / "dw_pairs.ralf"
    blocks = []
    for block, base in (("first", 0x100), ("second", 0x200)):
        declarations = " ".join(
            f"register {role} @'h{base + 4 * slot:X} {{ bytes 4; "
            f"field {role} @0 {{ bits {bits}; access rw; }} }}"
            for slot, (role, bits) in enumerate(roles.items())
        )
        blocks.append(f"block {block} {{ bytes 4; {declarations} }}")
    ralf.write_text("\n".join(blocks), encoding="ascii")
    nodes = {"source": {"kind": "source", "freq": 24_000_000}}
    for block, second_hz in (("first", 72_000_000), ("second", 96_000_000)):
        nodes[block] = {"kind": "pll2", "pll_kind": "DW", "source": "source",
                        "freq": {"0": 48_000_000, "1": second_hz},
                        "regs": {role: f"{block}.{role}.{role}" for role in roles}}
    nodes["out"] = {"kind": "clk", "source": "second[1]", "freq": 96_000_000}

    def produce(label, spec):
        config = work / f"{label}.json"
        config.write_text(json.dumps({"ralf": str(ralf), "nodes": spec,
                                      "settings": {"period_tolerance": 0}}), encoding="utf-8")
        output = work / label
        status, log = render(executable, family, config, output)
        return status, log, output / "pll_mini.c"

    status, log, source = produce("dw_pairs", nodes)
    if status:
        raise ValueError(log)
    text = source.read_text(encoding="utf-8")
    if ("pll_mini_config_pll_dw_2(" not in text
            or "wait_lock" in text or "delay_ns" in text or "LOCK_POLL" in text):
        raise ValueError("different R targets have to retain their own coefficients without wait code")
    cc = os.environ.get("CC") or shutil.which("cc")
    if cc:
        probe = work / ("dw_pairs_probe.exe" if os.name == "nt" else "dw_pairs_probe")
        subprocess.run([cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(source.parent),
                        str(source), str(ROOT / "tools/pll_mini_dw_probe.c"), "-o", str(probe)],
                       check=True, timeout=20)
        subprocess.run([str(probe)], check=True, timeout=5)
    bindings = nodes["first"]["regs"]
    for label, patch, expected in (
        ("dw_r_too_narrow", {"freq": {"0": 72_000_000, "1": 48_000_000},
                            "regs": bindings | {"r": "first.r.r[0]"}}, "[fit]"),
        ("dw_fb_too_narrow", {"regs": bindings | {"fbdiv": "first.fbdiv.fbdiv[1:0]"}}, "[fit]"),
        ("dw_zero_tolerance", {"freq": {"0": 3_428_571, "1": 24_000_000},
                               "regs": bindings | {"fbdiv": "first.fbdiv.fbdiv[0]"}}, "[fit]"),
        ("dw_overlapping_roles", {"regs": bindings | {"r": bindings["p"]}}, "overlaps"),
        ("dw_output_regs", {"output_regs": {"0": {"p": bindings["p"]}}}, "DW_PLL2_BINDING"),
    ):
        status, log, rejected = produce(label, nodes | {"first": nodes["first"] | patch})
        if not status or expected not in log or rejected.exists():
            raise ValueError(f"{label}: expected {expected}: {log}")
    return 6, bool(cc)


def check_unsat(executable: str, family: Path, work: Path, data: dict) -> None:
    config = work / "diagnostic.json"
    smt = work / "problem.smt2"
    output = work / "unsat"
    nodes = {
        "xtal": data["nodes"]["xtal"],
        "div": {"kind": "div_div", "source": "xtal",
                "regs": {role: f"blk_div0.ctrl.{role}" for role in ("rst", "load", "div")}},
        "out": {"kind": "clk", "source": "div", "freq": 25000000},
    }
    nodes.update({f"unrelated_{i:03}": {"kind": "clk", "source": "xtal", "freq": 24000000}
                  for i in range(128)})
    settings = {"debug_consolver_smt_path": str(smt), "solve_timeout_ms": 10000}
    config.write_text(json.dumps(data | {"nodes": nodes, "settings": settings}), encoding="utf-8")
    status, log = render(executable, family, config, output)
    if (not status or "[solve/unsat]" not in log or "nodes['out'].freq" not in log
            or (output / "pll_mini.c").exists()):
        raise ValueError(f"expected a localized unsat diagnostic: {log}")
    bundle = json.loads(smt.with_suffix(".json").read_text(encoding="utf-8"))
    result = bundle["result"]
    if bundle["smt_sha256"] != hashlib.sha256(smt.read_bytes()).hexdigest():
        raise ValueError("diagnostic replay SHA differs from the saved SMT")
    if len(bundle["constraints"]) < 1000 or not result["conflicts"]:
        raise ValueError("expected a large unsat problem with retained conflicts")
    summary = result["message"]
    if ("strategy=" not in summary or "stop=" not in summary
            or summary.count("kind=") > 8 or "nodes['out'].freq" not in log):
        raise ValueError(f"expected a bounded diagnostic with source and reason: {summary}")
    raw = bundle["solver"].get("diagnostic", {})
    if raw.get("strategy") == "z3_core" and all(entry.get("name") for entry in raw["core"]):
        if (result["strategy"] != "z3_core" or result["checks"] != raw["checks"]
                or [item["name"] for item in result["conflicts"]] != [entry["name"] for entry in raw["core"]]):
            raise ValueError("expected native core mapping without template reduction")
    elif result["strategy"] != "template_reduction" or not result["conflicts"]:
        raise ValueError("expected a nonempty fallback conflict set")


def check_coefficient_oracle() -> int:
    from model.coefficient_search import Coefficient, CoefficientProblem, ScaledRate

    cases = 0
    for wide, exact, integer, relative, pair in product((False, True), repeat=5):
        domains = {
            "factor": Coefficient(1, 8, (("first", 0), ("alias", -1)), frozenset({3})),
            "a": Coefficient(1, 4, (("a", -1),)),
        }
        rates = {"a": ScaledRate("factor", (("a", 0),), integer)}
        if pair:
            domains["b"] = Coefficient(0, 3, (("b", 0),))
            rates["b"] = ScaledRate("factor", (("b", 1),), integer)
        limit = {"first": 6, "alias": 7 if wide else 2, "a": 2, "b": 2}
        problem = CoefficientProblem(domains, rates, shared=("factor",) if pair else (),
                                     relative_error=relative, exact=exact)
        for base, target in product((1, 5, 11), (1, 3, 7, 13, 17, 29)):
            targets = {"a": target, **({"b": target + 2} if pair else {})}
            options = []
            for n, a, b in product(range(1, 9), range(1, 5), range(4) if pair else (0,)):
                if n == 3 or n > limit["first"] or n - 1 > limit["alias"] or a - 1 > limit["a"] or b > limit["b"]:
                    continue
                actual = [Fraction(base * n, divisor) for divisor in ((a, b + 1) if pair else (a,))]
                if integer:
                    actual = [int(value) for value in actual]
                errors = [abs(hz - wanted) for hz, wanted in zip(actual, targets.values())]
                if any(not hz or error * 5 > wanted * (0 if exact else 1)
                       for hz, error, wanted in zip(actual, errors, targets.values())):
                    continue
                rank = ((max(Fraction(error, wanted) for error, wanted in zip(errors, targets.values())),)
                        if relative else (sum(errors), max(errors)))
                # Shared coefficients rank first on a joint tie, then each port keeps its lowest-error option.
                tie = (n, *errors, a, b) if pair else (a, n)
                options.append((rank, tie, {"factor": n, "a": a} | ({"b": b} if pair else {})))
            expected = min(options, key=lambda item: item[:2])[2] if options else None
            try:
                actual = problem.select(base, targets, limit, (4, 6, 5))
            except ValueError as error:
                if options or not str(error).startswith("no "):
                    raise
                actual = None
            if actual != expected:
                raise ValueError(f"coefficient oracle: expected {expected}, got {actual}; {base=}, {targets=}")
            cases += 1

    coupled = CoefficientProblem({"n": Coefficient(1, 2, (("n", 0),)),
                                 "d": Coefficient(1, 2, (("d", 0),))},
                                 {"a": ScaledRate("n", (("d", 0),)),
                                  "b": ScaledRate("n", (("d", 0),)),
                                  "c": ScaledRate("n")},
                                 shared=("n",))
    if coupled.select(12, {"a": 6, "b": 6, "c": 12}, {"n": 2, "d": 2}, (1, 1, 1)) != {"n": 1, "d": 2}:
        raise ValueError("partial sharing did not fall back to complete enumeration")
    alias = CoefficientProblem({"n": Coefficient(1, 2, (("n", 0), ("alias", -1)))},
                               {"": ScaledRate("n")}, {"enable": 1})
    encoded = alias.encode({"n": 2})
    alias.check_encoding(encoded, 12, {"": 24}, (1, 1, 1))
    for invalid in (encoded | {"alias": 0}, encoded | {"enable": 0},
                    {"n": 1, "alias": 0, "enable": 1}):
        try:
            alias.check_encoding(invalid, 12, {"": 24}, (1, 1, 1))
        except ValueError:
            continue
        raise ValueError("encoding replay accepted a changed write")

    def stopped(_ref, _values):
        raise TimeoutError("candidate evaluation interrupted")

    incomplete = CoefficientProblem({"factor": Coefficient(1, 1, (("factor", 0),))}, {"": stopped})
    try:
        incomplete.select(1, {"": 1}, {"factor": 1}, (1, 1, 1))
    except TimeoutError:
        return cases + 6
    raise ValueError("an interrupted candidate evaluation did not propagate")


def check_unknown_pll(executable: str, family: Path, work: Path) -> int:
    shadow = work / "pll-plugin-fixture"
    shutil.copytree(family, shadow, ignore=shutil.ignore_patterns("__pycache__", ".cursor"))
    shutil.copyfile(ROOT / "tools/pll_mini_search_probe_plugin.py", shadow / "node/plugins/probe_synth.py")
    ralf = work / "probe.ralf"
    ralf.write_text(
        "block synth { bytes 4; "
        "register cfg @'h00 { bytes 4; field gain @0 { bits 2; access rw; } "
        "field left @4 { bits 3; access rw; } field right @8 { bits 3; access rw; } } "
        "register stat @'h04 { bytes 4; field status @0 { bits 1; access ro; } } }\n",
        encoding="ascii",
    )
    config = work / "probe.json"
    graph = {
        "xin": {"kind": "source", "freq": 10},
        "new_pll": {"kind": "probe_synth", "source": "xin", "freq": {"a": 22, "b": 24},
                    "regs": {"status": "synth.stat.status", **{
                        role: f"synth.cfg.{role}" for role in ("gain", "left", "right")}}},
        "out": {"kind": "clk", "source": "new_pll[a]", "freq": 22},
    }
    for label, tol in (("fit", 0.10), ("no-fit", 0)):
        output = work / f"probe-{label}"
        config.write_text(json.dumps({"ralf": str(ralf), "nodes": graph,
                                      "settings": {"period_tolerance": tol}}), encoding="utf-8")
        status, log = render(executable, shadow, config, output)
        generated = output / "pll_mini.c"
        if tol == 0:
            if not status or generated.exists() or "[fit]" not in log or "new_pll" not in log:
                raise ValueError(f"expected the joint condition to reject exact targets: {log}")
            continue
        if status:
            raise ValueError(log)
        code = generated.read_text(encoding="utf-8")
        if not all(text in code for text in ("gain = 2;", "left = 1;", "right = 4;",
                                              "pll_mini_config_probe(REG_SYNTH_CFG_ADDR, 22)")):
            raise ValueError("unknown PLL did not use the shared fit and register pipeline")
    return 2


def check_diagnostic_branches() -> None:
    from model.consolver import NamedConstraint
    from report import constraints

    checks = [NamedConstraint(f"c{i:06}", str(i), f"n{i:03}", "target",
                              (f"nodes['n{i:03}'].freq",)) for i in range(40)]
    tree = SimpleNamespace(nodes={item.node: SimpleNamespace(kind="target", freq=1)
                                  for item in checks})
    builder = SimpleNamespace(constraints=checks, tree=tree, controls=[],
                              render=lambda subset: ",".join(item.expr for item in subset))
    diagnostic = {"strategy": "z3_core", "assertion_count": len(checks),
                  "checks": 1, "minimal": False, "reason": "solver proof budget",
                  "core": [{"assertion": 1, "name": checks[1].name}]}
    with patch.object(constraints, "run_consolver_solve") as run, \
            patch.object(constraints.time, "monotonic", side_effect=(0.0, 8.1)):
        report = constraints.diagnose_constraints(builder, {"status": "unsat", "diagnostic": diagnostic})
        run.assert_not_called()
    if (report["fallback_reason"], report["stop_reason"], len(report["conflicts"]),
            report["message"].count("kind=")) != ("native_core_unusable", "time_budget", 40, 8):
        raise ValueError(f"invalid core or exhausted budget was misreported: {report}")

    diagnostic["core"][0]["name"] = checks[0].name
    with patch.object(constraints, "run_consolver_solve") as run:
        result = constraints.diagnose_constraints(builder, {"status": "unsat", "diagnostic": diagnostic})
        run.assert_not_called()
    if (result["strategy"], result["stop_reason"], result["stop_detail"], result["minimal"]) != (
            "z3_core", "solver_stopped", "solver proof budget", False):
        raise ValueError(f"non-minimal native core was misreported: {result}")
    for response, stop in (("not JSON", "check_failed"), ('{"status":"sat"}', "check_budget")):
        with patch.object(constraints, "run_consolver_solve", return_value=response), \
                patch.object(constraints.time, "monotonic", return_value=0.0):
            result = constraints.diagnose_constraints(builder, {"status": "unsat"})
        if (result["fallback_reason"], result["stop_reason"], result["minimal"]) != (
                "native_core_missing", stop, False):
            raise ValueError(f"inconclusive reduction was misreported: {result}")
    builder.constraints = checks[:2]
    with patch.object(constraints, "run_consolver_solve", return_value='{"status":"unknown","reason":"timeout"}'):
        result = constraints.diagnose_constraints(builder, {"status": "unsat"})
    if result["stop_reason"] != "check_inconclusive" or result["status"] != "unsat":
        raise ValueError("a diagnostic timeout must not replace a proven UNSAT result")


def main() -> None:
    family = ROOT / FAMILY
    executable = renderer()
    sys.path.insert(0, str(family))
    check_render_context(family)
    check_diagnostic_branches()
    coefficient_oracle_cases = check_coefficient_oracle()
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
    with tempfile.TemporaryDirectory(prefix="pll-mini-generation-", dir=workspace) as directory:
        work = Path(directory)
        config = work / "input.json"
        for label, limit in (("default", None), ("legacy_lock_setting", 3)):
            settings = {} if limit is None else {"lock_poll_attempts": limit}
            config.write_text(json.dumps(data | {"settings": settings}), encoding="utf-8")
            output = work / label
            status, log = render(executable, family, config, output)
            if status:
                raise ValueError(log)
            source = (output / "pll_mini.c").read_text(encoding="utf-8")
            header = (output / "pll_mini.h").read_text(encoding="utf-8")
            if (any(token in source for token in ("wait_lock", "LOCK_POLL", "delay_ns", "return -1;"))
                    or "pll_mini_config_pll_sc(" not in source
                    or "extern int pll_mini_config(void);" not in header):
                raise ValueError("expected the existing PLL writer and no timing code")
            if limit is not None and source != (work / "default" / "pll_mini.c").read_text(encoding="utf-8"):
                raise ValueError("old lock budget changed register-only C output")
            profiles[label] = {"register_only": True}
        # The suites use distinct inputs and output directories. Node metadata
        # compares against the default profile above, which is already complete.
        args = executable, family, work, data
        with ThreadPoolExecutor(max_workers=5) as executor:
            widths = [executor.submit(check_divider_width, *args[:3], lane) for lane in range(2)]
            clocks = executor.submit(check_clock_plugins, *args)
            endpoints = executor.submit(check_source_endpoints, *args)
            extended = executor.submit(check_extended_kinds, *args)
            array = executor.submit(check_startup_array, *args)
            dw_pairs = executor.submit(check_dw_pairs, *args)
            pll_bounds = executor.submit(check_pll_field_bounds, *args)
            unknown_pll = executor.submit(check_unknown_pll, *args[:3])
            imports = executor.submit(check_import, *args)
            metadata = executor.submit(check_node_input, *args)
            load = executor.submit(check_divider_load, *args)
            unsat = executor.submit(check_unsat, *args)
            divider_width_cases = sum(batch.result() for batch in widths)
            clock_plugin_cases = clocks.result()
            source_endpoint_cases = endpoints.result()
            extended_kind_cases = extended.result()
            startup_array_cases, startup_array_runtime = array.result()
            dw_pair_cases, dw_pair_runtime = dw_pairs.result()
            pll_field_cases, pll_field_runtime = pll_bounds.result()
            unknown_pll_cases = unknown_pll.result()
            rejected += imports.result() + metadata.result()
            load.result()
            unsat.result()
        rejected += 1
    print(json.dumps({"passed": True, "family": FAMILY, "profiles": profiles,
                      "rejected_controls": rejected, "divider_width_cases": divider_width_cases,
                      "clock_plugin_cases": clock_plugin_cases, "extended_kind_cases": extended_kind_cases,
                      "source_endpoint_cases": source_endpoint_cases,
                      "startup_array_cases": startup_array_cases, "startup_array_runtime": startup_array_runtime,
                      "dw_pair_cases": dw_pair_cases, "dw_pair_runtime": dw_pair_runtime,
                      "coefficient_oracle_cases": coefficient_oracle_cases,
                      "unknown_pll_cases": unknown_pll_cases,
                      "pll_field_cases": pll_field_cases, "pll_field_runtime": pll_field_runtime}))


if __name__ == "__main__":
    main()
