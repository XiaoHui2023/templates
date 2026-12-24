"""Verify the generated PLL lock limit and public failure return."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from check_template_pruning import ROOT, renderer


FAMILY = "src/c/pll_mini"


def render(executable: str, family: Path, config: Path, output: Path) -> tuple[int, str]:
    result = subprocess.run([executable, str(family), str(config), str(output)], capture_output=True,
                            timeout=20, env=os.environ | {"PYTHONIOENCODING": "utf-8"})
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


def check_unsat(executable: str, family: Path, work: Path, data: dict) -> None:
    config = work / "diagnostic.json"
    smt = work / "problem.smt2"
    output = work / "unsat"
    nodes = {
        "xtal": data["nodes"]["xtal"],
        "div": {"kind": "div", "div_kind": "div", "source": "xtal",
                "regs": {role: f"blk_div0.ctrl.{role}" for role in ("rst", "load", "div")}},
        "out": {"kind": "clk", "source": "div", "freq": 25000000},
    }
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
    raw = bundle["solver"].get("diagnostic", {})
    if raw.get("strategy") == "z3_core" and all(entry.get("name") for entry in raw["core"]):
        if (result["strategy"] != "z3_core" or result["checks"] != raw["checks"]
                or [item["name"] for item in result["conflicts"]] != [entry["name"] for entry in raw["core"]]):
            raise ValueError("expected native core mapping without template reduction")
    elif result["strategy"] != "template_reduction" or not result["conflicts"]:
        raise ValueError("expected a nonempty fallback conflict set")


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
        check_unsat(executable, family, work, data)
        rejected += 1
    print(json.dumps({"passed": True, "family": FAMILY, "profiles": profiles, "rejected_controls": rejected}))


if __name__ == "__main__":
    main()
