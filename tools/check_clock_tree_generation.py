"""Verify that the optional config entry leaves the full clock tree unchanged."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import tempfile

from check_template_pruning import ROOT, renderer


FAMILY = "src/sv/agent/clock_tree"
CONFIG_OUTPUTS = {"config.f", "config.md"}
CONFIG_EXCLUSIONS = {"node/base/test_api.sv", "node/base/reg_snapshot.sv"}


def read_output(output: Path) -> dict[str, str]:
    return {file.relative_to(output).as_posix(): file.read_text(encoding="utf-8")
            for file in output.rglob("*") if file.is_file()}


def filelist(products: dict[str, str], name: str) -> list[str]:
    entries = products.get(name, "").splitlines()
    if not entries or len(entries) != len(set(entries)):
        raise ValueError(f"{name}: empty filelist or repeated entry")
    for entry in entries:
        path = PurePosixPath(entry)
        if (not entry.endswith(".sv") or path.is_absolute() or ".." in path.parts
                or entry != path.as_posix() or entry not in products):
            raise ValueError(f"{name}: invalid entry {entry!r}")
    return entries


def compare(disabled: dict[str, str], enabled: dict[str, str]) -> None:
    if (set(disabled) & CONFIG_OUTPUTS or set(enabled) - set(disabled) != CONFIG_OUTPUTS
            or disabled != {name: text for name, text in enabled.items() if name not in CONFIG_OUTPUTS}):
        raise ValueError("direct_config must add only config.f and config.md")
    all_files = filelist(disabled, "all.f")
    config_files = filelist(enabled, "config.f")
    expected = [name for name in all_files
                if name.startswith("node/") and name not in CONFIG_EXCLUSIONS]
    if config_files != expected or "node/base/config_reg.sv" not in config_files:
        raise ValueError("config.f must load the configuration dependencies in all.f order")
    if "tree.configure();" not in enabled["config.md"]:
        raise ValueError("config.md must show the configuration call")


def check_controls(disabled: dict[str, str], enabled: dict[str, str]) -> int:
    cases = ((disabled | {"config.f": enabled["config.f"]}, enabled),
             (disabled, {name: text for name, text in enabled.items() if name != "config.md"}))
    for off, on in cases:
        try:
            compare(off, on)
        except ValueError:
            continue
        raise ValueError("generation contract accepted an incorrect feature file set")
    return len(cases)


def render(executable: str, work: Path, name: str, data: dict | Path) -> subprocess.CompletedProcess:
    if isinstance(data, Path):
        config = data
    else:
        config = work / f"{name}.json"
        config.write_text(json.dumps(data), encoding="utf-8")
    output = work / name
    return subprocess.run([executable, str(ROOT / FAMILY), str(config), str(output)],
                          capture_output=True, timeout=25,
                          env=os.environ | {"PYTHONIOENCODING": "utf-8"})


def check_node_fields(executable: str, work: Path, data: dict, expected: dict[str, str]) -> int:
    nodes = data["nodes"]
    sink = nodes["sink"]
    metadata = {"owner": "rtl", "notes": [{"stage": "bringup"}, None], "disable": False,
                "name": {"label": "not the node name"}, "_plugin_config": [False, {"a": 1}],
                "non-SV field": None, "model_dump": {"ignored": True}, "control_connections": [{"raw": 1}]}
    annotated = data | {"nodes": nodes | {"sink": sink | metadata}}
    result = render(executable, work, "node-metadata", annotated)
    if result.returncode or read_output(work / "node-metadata") != expected:
        raise ValueError("custom node fields changed generation: "
                         + (result.stdout + result.stderr).decode(errors="replace"))

    invalid = (
        ((".freq",), {"freq": "invalid"}),
        (("'frequence'", "已停用", "'freq'"), {"frequence": 12_000_000}),
        (("'frequence'", "已停用", "'freq'"), {"freq": 12_000_000, "frequence": 12_000_000}),
        (("'unfix_frequence'", "已停用", "'unfix_freq'"), {"unfix_frequence": True}),
        (("'output_config'", "'frequence'", "已停用", "'freq'"),
         {"output_config": {"leaf": {"frequence": 12_000_000}}}),
        ((".path",), {"path": ["dut", "clk"]}),
        (("'notes'",), {"output_config": {"leaf": {"notes": ["bringup"]}}}),
    )
    for i, (tokens, overrides) in enumerate(invalid):
        candidate = data | {"nodes": nodes | {"sink": sink | metadata | overrides}}
        name = f"invalid-node-{i}"
        result = render(executable, work, name, candidate)
        output = (result.stdout + result.stderr).decode(errors="replace")
        if (not result.returncode or not all(token in output for token in (*tokens, "ValidationError"))
                or (work / name / "node/base/tree.sv").exists()):
            raise ValueError(f"expected pre-generation validation error for {tokens}: {output}")
    return len(invalid)


def check_graph(executable: str, work: Path) -> int:
    settings = {"strict_kinds": True, "direct_config": True, "class_regmodel": "regmodel_t"}
    root = {"kind": "source", "freq": 24_000_000, "outputs": ["core", "bus"]}
    mux = {"kind": "mux", "sel": 2, "source": {"2": "root[core]", "5": "root[bus]"}}
    leaf = {"kind": "clk", "source": "root[core]", "path": "dut.clk"}
    nodes = {"root": root, "sel_node": mux, "leaf": leaf}
    cyclic = (
        {"leaf": leaf | {"source": "leaf"}},
        {"leaf": leaf | {"source": "sel_node"}, "sel_node": mux | {"source": {"2": "leaf"}}},
    )
    for i, edits in enumerate(cyclic):
        result = render(executable, work, f"physical-cycle-{i}", {"settings": settings, "nodes": nodes | edits})
        output = (result.stdout + result.stderr).decode(errors="replace")
        if not result.returncode or not all(token in output for token in ("'source'", "成环:", "ValidationError")):
            raise ValueError(f"expected final graph cycle: {output}")

    external = nodes | {"external": {"kind": "my_sv_plugin", "source": "root[bus]"}}
    for name, graph in (("opaque-plain", external),
                        ("opaque-metadata", external | {"external": external["external"] |
                            {"notes": [{"k": None}], "stray-field": 123, "name": "ignored"}})):
        result = render(executable, work, name, {"nodes": graph})
        if result.returncode:
            raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
    plain = read_output(work / "opaque-plain")
    if plain != read_output(work / "opaque-metadata") or "clk_tree_my_sv_plugin external;" not in plain["node/base/tree.sv"]:
        raise ValueError("SV-only nodes must ignore metadata and keep their declared class reference")
    return len(cyclic)


def check_external_graph(executable: str, work: Path) -> int:
    settings = {"class_regmodel": "regmodel_t", "strict_kinds": True, "kind_aliases": {"clock_leaf": "clk"}}
    root = {"kind": "source", "freq": 24000000, "outputs": ["out"]}
    sink = {"kind": "clock_leaf", "source": "ref/axi[out]", "path": "dut.leaf"}
    select = {"kind": "mux", "source": {"1": "ref/axi[out]"}, "sel": 1}
    nodes = {"ref/axi": root, "cpu/leaf": sink, "selector": select}
    config = work / "external.yaml"
    (work / "external-source.json").write_text(json.dumps({"ref/axi": root}), encoding="utf-8")
    (work / "external-sink.json").write_text(json.dumps({"cpu/leaf": sink, "selector": select}), encoding="utf-8")
    config.write_text(f"settings: {json.dumps(settings)}\nnodes: !include external-source.json external-sink.json\n",
                      encoding="utf-8")
    result = render(executable, work, "external", config)
    if result.returncode:
        raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
    products = read_output(work / "external")
    tree = products["node/base/tree.sv"]
    if ('clk_tree_clk cpu_leaf;' not in tree or '"cpu/leaf"' not in tree
            or 'cpu_leaf.set_source("", ref_axi["out"]);' not in tree
            or 'selector.set_source("1", ref_axi["out"]);' not in tree
            or 'selector.set_source("0",' in tree or "selector.sel = 1;" not in tree
            or "cpu_leaf_tap_default" not in products["connect.sv"]):
        raise ValueError("external graph lost a source, logical name, plugin, or interface")
    invalid = (
        ("'from'", nodes | {"cpu/leaf": sink | {"kind": "from", "notes": {"key": 1}}}),
        ("ref_axi", nodes | {"ref_axi": root}),
        ("source", nodes | {"cpu/leaf": sink | {"source": "ref/axi[missing]"}}),
        ("必须指定输出组", nodes | {"cpu/leaf": sink | {"source": "ref/axi"}}),
        ("'gate'", nodes | {"gate": {"kind": "gate", "control_connections": {"enable": "reg.x"}}}),
        ("'sel'，且不能解除固定", nodes | {"selector": {"kind": "mux", "source": {"1": "ref/axi[out]"}}}),
    )
    for i, (field, candidate) in enumerate(invalid):
        result = render(executable, work, f"invalid-external-{i}", {"settings": settings, "nodes": candidate})
        output = (result.stdout + result.stderr).decode(errors="replace")
        if result.returncode == 0 or field not in output or "ValidationError" not in output:
            raise ValueError(f"expected validation error for {field}: {output}")
    return len(invalid)


def check_optional_load(executable: str, work: Path) -> None:
    nodes = {"xtal": {"kind": "source", "freq": 24_000_000}}
    for name, roles in (("div", ("div",)), ("dto", ("step", "bypass"))):
        for mode, extra_roles in (("direct", ()), ("latched", ("load",))):
            node = f"{mode}_{name}"
            nodes[node] = {
                "kind": f"div_{name}", "source": "xtal",
                "regs": {role: f"{node}_ctrl.{role}" for role in ("rst", *roles, *extra_roles)},
            }
    result = render(executable, work, "divider-load", {
        "settings": {"class_regmodel": "regmodel_t", "direct_config": True}, "nodes": nodes,
    })
    if result.returncode:
        raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
    tree = read_output(work / "divider-load")["node/base/tree.sv"]
    for name in ("div", "dto"):
        if (f"direct_{name}.f_rst" not in tree or f"direct_{name}.f_load" in tree
                or f"latched_{name}.f_load" not in tree):
            raise ValueError(f"incorrect optional load bindings for {name}")


def check_divider_width(executable: str, work: Path) -> None:
    nodes = {"root": {"kind": "source", "freq": 240_000_000}}
    for name, role, ratio in (("wide", "div[15:2]", 128), ("narrow", "div[2:0]", 8)):
        nodes[name] = {"kind": "div_div", "source": "root", "ratio": ratio,
                       "regs": {"div": f"{name}_ctrl.{role}", "rst": f"{name}_ctrl.rst"}}
    nodes["fixed_div"] = {"kind": "div_div", "source": "root", "ratio": 100}
    result = render(executable, work, "divider-width", {
        "settings": {"class_regmodel": "regmodel_t", "direct_config": True}, "nodes": nodes,
    })
    if result.returncode:
        raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
    products = read_output(work / "divider-width")
    tree = products["node/base/tree.sv"]
    for assignment in ("wide.f_div.width = 14;", "wide.f_div.offset = 2;", "narrow.f_div.width = 3;",
                       "wide.ratio = 128;", "narrow.ratio = 8;", "fixed_div._hardwired = 1'b1;"):
        if assignment not in tree:
            raise ValueError(f"divider fixture lost {assignment}")
    divider = products["node/plugin/div_div.sv"]
    bind_hook = divider.partition("function void post_register_bind();")[2].partition("endfunction")[0]
    if ("if (!_hardwired)" not in bind_hook
            or "max_ratio = clk_tree_div_max_ratio_for_width(clk_tree_reg_field_width(f_div));" not in bind_hook
            or "!_hardwired -> max_ratio > 0 && _resolved_ratio <= max_ratio;" not in divider
            or "max_ratio = 64;" in divider):
        raise ValueError("divider solver ceiling must come from the bound field, not a fixed default")
    build = tree.partition("tree::build(")[2].partition("endfunction")[0]
    if not 0 <= build.find("narrow.f_div.width = 3;") < build.find(".post_register_bind();") < build.find("randomize()"):
        raise ValueError("divider bind hook must run between register binding and solving")


def main() -> None:
    executable = renderer()
    workspace = ROOT / ".agent-tmp"
    workspace.mkdir(exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix="clock-tree-generation-", dir=workspace) as directory:
        work = Path(directory)
        for name, enabled in (("normal", False), ("direct_config", True)):
            data = {
                "settings": {"class_regmodel": "regmodel_t", "direct_config": enabled},
                "nodes": {"root": {"kind": "source", "freq": 24000000},
                          "sink": {"kind": "clk", "source": "root", "path": "dut.clk",
                                   "freq": 12_000_000, "outputs": ["leaf"],
                                   "output_config": {"leaf": {"freq": 6_000_000}}}},
            }
            run = render(executable, work, name, data)
            if run.returncode:
                raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
            results[name] = read_output(work / name)
            tree = results[name]["node/base/tree.sv"]
            for assignment in ("root.freq = 24000000;", 'sink["leaf"].freq = 6000000;',
                               'sink["leaf"].enabled = 1;'):
                if assignment not in tree:
                    raise ValueError(f"{name} did not generate {assignment}")
            if any("frequence" in content for file, content in results[name].items()
                   if file.endswith(".sv")):
                raise ValueError(f"{name} generated a retired SV frequency identifier")
        rejected_node_fields = check_node_fields(executable, work, data, results["direct_config"])
        rejected_external = check_external_graph(executable, work)
        check_optional_load(executable, work)
        check_divider_width(executable, work)
        rejected_graph = check_graph(executable, work)
    disabled, enabled = results["normal"], results["direct_config"]
    compare(disabled, enabled)
    print(json.dumps({"passed": True, "family": FAMILY,
                      "profiles": {name: len(products) for name, products in results.items()},
                      "rejected_controls": check_controls(disabled, enabled) + rejected_node_fields + rejected_external + rejected_graph}))


if __name__ == "__main__":
    main()
