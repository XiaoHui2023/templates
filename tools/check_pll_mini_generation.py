"""Verify the generated PLL lock limit and public failure return."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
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
    if not status or "bindings.json" not in log:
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


def check_divider_width(executable: str, family: Path, work: Path) -> int:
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
    )
    for label, width, suffix, ratio, mode, expected in cases:
        ralf = work / f"{label}.ralf"
        ralf.write_text(
            "block blk_div { bytes 4; register ctrl @'h0 { bytes 4; "
            f"field div @0 {{ bits {width}; access rw; }} "
            "field rst @31 { bits 1; access rw; } } }\n",
            encoding="ascii",
        )
        divider = {"kind": "div_div", "source": "xtal"}
        if mode == "fixed":
            divider["ratio"] = ratio
        else:
            divider["regs"] = {"rst": "blk_div.ctrl.rst", "div": f"blk_div.ctrl.div{suffix}"}
        if mode in {"init", "idle_init"}:
            divider["init_ratio"] = ratio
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
    config.write_text(json.dumps(data | {"nodes": annotated}), encoding="utf-8")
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
        ("divider", {"kind": "clock", "exclude": True}, "unknown_kind"),
        ("divider", {"kind": "div"}, "unknown_kind"),
        ("divider", {"outputs": None}, "plugin_owned_outputs"),
        ("divider", {"ratio": 32}, "DIV32_FIXED_RATIO"),
        ("divider", {"ratio": None}, "DIV32_FIXED_RATIO"),
        ("divider", {"regs": {"div": "blk_div0.ctrl.div"}}, "DIV32_BINDING"),
        ("route", {"reg": "blk_div0.ctrl.div"}, "unsupported_startup"),
        ("eth", {"external_ratio": "mode"}, "unsupported_startup"),
        ("pair", {"regs": {"p": "blk_div0.ctrl.div"}}, "unsupported_startup"),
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
    return len(failures) + 3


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
        rejected += check_node_input(executable, family, work, data)
        check_divider_load(executable, family, work, data)
        divider_width_cases = check_divider_width(executable, family, work)
        clock_plugin_cases = check_clock_plugins(executable, family, work, data)
        check_unsat(executable, family, work, data)
        rejected += 1
    print(json.dumps({"passed": True, "family": FAMILY, "profiles": profiles,
                      "rejected_controls": rejected, "divider_width_cases": divider_width_cases,
                      "clock_plugin_cases": clock_plugin_cases}))


if __name__ == "__main__":
    main()
