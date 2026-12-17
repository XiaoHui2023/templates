"""Verify that the optional config entry leaves the full clock tree unchanged."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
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


def render(executable: str, work: Path, name: str, data: dict | Path, *,
           template: Path = ROOT / FAMILY) -> subprocess.CompletedProcess:
    if isinstance(data, Path):
        config = data
    else:
        config = work / f"{name}.json"
        config.write_text(json.dumps(data), encoding="utf-8")
    output = work / name
    return subprocess.run([executable, "-t", str(template), "-i", str(config),
                           "-o", str(output), "--theme", "none"],
                          capture_output=True, timeout=25,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                          env=os.environ | {"COLUMNS": "240", "PYTHONIOENCODING": "utf-8"})


def diagnostics(result: subprocess.CompletedProcess) -> str:
    blob = result.stdout + result.stderr
    try:
        return blob.decode("utf-8")
    except UnicodeDecodeError:
        return blob.decode("mbcs" if os.name == "nt" else "utf-8", errors="replace")


def check_node_fields(executable: str, work: Path, data: dict, expected: dict[str, str]) -> int:
    nodes = data["nodes"]
    sink = nodes["sink"]
    metadata = {"owner": "rtl", "notes": [{"stage": "bringup"}, None], "disable": False,
                "name": {"label": "not the node name"}, "_plugin_config": [False, {"a": 1}],
                "non-SV field": None, "model_dump": {"ignored": True}, "control_connections": [{"raw": 1}]}
    annotated = data | {"nodes": nodes | {"sink": sink | metadata}}
    result = render(executable, work, "node-metadata", annotated)
    if result.returncode or read_output(work / "node-metadata") != expected:
        raise ValueError("custom node fields changed generation: " + diagnostics(result))

    invalid = (
        (".frequence", {"frequence": "invalid"}),
        (".path", {"path": ["dut", "clk"]}),
        ("'notes'", {"output_config": {"leaf": {"notes": ["bringup"]}}}),
    )
    for i, (field, overrides) in enumerate(invalid):
        candidate = data | {"nodes": nodes | {"sink": sink | metadata | overrides}}
        result = render(executable, work, f"invalid-node-{i}", candidate)
        output = diagnostics(result)
        if not result.returncode or field not in output or "ValidationError" not in output:
            raise ValueError(f"expected validation error for {field}: {output}")
    return len(invalid)


def check_graph_rewrite(executable: str, work: Path) -> int:
    settings = {"strict_kinds": True, "direct_config": True, "class_regmodel": "regmodel_t"}
    root = {"kind": "source", "frequence": 24_000_000, "outputs": ["core", "bus"]}
    mux = {"kind": "mux", "sel": 2, "source": {"2": "root[core]", "5": "root[bus]"}}
    leaf = {"kind": "clk", "source": "root[core]", "path": "dut.clk"}
    nodes = {"root": root, "sel_node": mux, "leaf": leaf}
    root_alias = "root/core\nlink"
    aliases = {
        root_alias: {"kind": "from", "source": "root[core]", "path": "unused.path",
                     "control_connections": {"enable": "not_a_binding"}},
        "routes": {"kind": "from", "outputs": ["cpu", "bus"],
                   "source": {"cpu": root_alias, "bus": "root[bus]"}},
        "unused": {"kind": "from", "source": "root[bus]"},
    }
    source = dict(aliases, root=root, sel_node=mux | {"source": {"2": "routes[cpu]", "5": "routes[bus]"}},
                  leaf=leaf | {"source": "link_0"})
    source.update({f"link_{i}": {"kind": "from", "source": f"link_{i + 1}" if i < 1199 else "routes[cpu]"}
                   for i in range(1200)})
    excluded = {"root": root | {"exclude": True}, "leaf": leaf}
    through_excluded = excluded | {"leaf": leaf | {"source": "alias"},
                                    "alias": {"kind": "from", "source": "root[core]"}}
    for i, (direct, rewritten) in enumerate(((nodes, source), (excluded, through_excluded))):
        expected, actual = f"graph-direct-{i}", f"graph-rewritten-{i}"
        for name, graph in ((expected, direct), (actual, rewritten)):
            result = render(executable, work, name, {"settings": settings, "nodes": graph})
            if result.returncode:
                raise ValueError(diagnostics(result))
        if read_output(work / expected) != read_output(work / actual):
            raise ValueError("virtual connections changed the generated physical tree")

    template = work / "retained-graph-plugin-template"
    shutil.copytree(ROOT / FAMILY, template, ignore=shutil.ignore_patterns("__pycache__"))
    plugin = template / "node/python/plugins/from_node.py"
    source_code = plugin.read_text(encoding="utf-8")
    anchor = "graph.redirect(node.name, outputs)"
    if source_code.count(anchor) != 1:
        raise ValueError("retained-graph-plugin mutant did not identify the production graph hook")
    plugin.write_text(source_code.replace(anchor, "return"), encoding="utf-8")
    name = "retained-graph-plugin"
    data = {"settings": settings, "nodes": nodes | {"must_disappear": aliases[root_alias]}}
    result = render(executable, work, name, data, template=template)
    output = diagnostics(result)
    if (not result.returncode or (work / name).exists()
            or any(marker not in output for marker in ("ValidationError", "must_disappear", "图插件未移除自身"))):
        raise ValueError(f"expected retained graph plugin to be rejected: {output}")

    invalid = (
        ("重定向成环", {"alias": {"source": "next_link"}, "next_link": {"source": "alias"}}),
        ("'nonexistent'", {"alias": {"source": "nonexistent"}}),
        ("'missing'", {"alias": {"source": "root[missing]"}}),
        ("'root'", {"alias": {"source": "root"}}),
        ("'missing'", {"alias": {"source": "routes[missing]"},
                               "routes": {"outputs": ["cpu"], "source": {"cpu": "root[core]"}}}),
        ("'outputs'", {"alias": {"outputs": ["cpu"], "source": {"bus": "root[core]"}}}),
        ("需要一个", {"alias": {}}),
    )
    for i, (message, edits) in enumerate(invalid):
        data = {"settings": settings, "nodes": nodes | {key: {"kind": "from"} | change
                                                        for key, change in edits.items()}}
        result = render(executable, work, f"bad-rewrite-{i}", data)
        output = diagnostics(result)
        if (not result.returncode or (work / f"bad-rewrite-{i}").exists()
                or message not in output or "ValidationError" not in output):
            raise ValueError(f"expected graph error {message}: {output}")

    authority = work / "virtual-authority.json"
    named_link = {"kind": "from", "outputs": ["cpu"], "source": {"cpu": "root[core]"}}
    authority.write_text(
        json.dumps(nodes | {"link_0": {"kind": "from", "source": "root[core]"}, "routes": named_link}),
        encoding="utf-8",
    )
    binding_cases = (
        ("link_0", "reg", {"reg": "control.field"}),
        ("link_0", "regs.sel", {"regs": {"sel": "control.field"}}),
        ("routes", "output_regs.cpu.sel", {"output_regs": {"cpu": {"sel": "control.field"}}}),
    )
    for i, (node, field, binding) in enumerate(binding_cases):
        name = f"virtual-binding-{i}"
        overlay = work / f"{name}-overlay.json"
        overlay.write_text(json.dumps({node: binding}), encoding="utf-8")
        config = work / f"{name}.yaml"
        config.write_text(f"settings: {json.dumps(settings)}\n"
                          f"nodes: !include {authority.name} {overlay.name}\n", encoding="utf-8")
        result = render(executable, work, name, config)
        output = diagnostics(result)
        markers = (f"nodes.{node}.{field}", "register_binding", overlay.name, "control.field")
        if (result.returncode != 1 or (work / name).exists()
                or any(marker not in output for marker in markers)):
            raise ValueError(f"expected a located virtual register binding error: {output}")

    edges = work / "virtual-edges.json"
    roots = work / "virtual-roots.json"
    roots.write_text(json.dumps(nodes | {
        "routes": named_link, "leaf": leaf | {"source": "broken"},
    }), encoding="utf-8")
    config = work / "virtual-edges.yaml"
    config.write_text(f"settings: {json.dumps(settings)}\n"
                      f"nodes: !include {roots.name} {edges.name}\n", encoding="utf-8")
    invalid_ref = "routes[missing]"
    for i, (field, ref) in enumerate((("source", invalid_ref), ("source.only", {"only": invalid_ref}))):
        name = f"virtual-edge-{i}"
        edges.write_text(json.dumps({"broken": {"kind": "from", "source": ref}}), encoding="utf-8")
        result = render(executable, work, name, config)
        output = diagnostics(result)
        markers = (f"nodes.broken.{field}", "clock_topology", edges.name, invalid_ref)
        if (result.returncode != 1 or (work / name).exists() or "nodes.leaf.source" in output
                or any(marker not in output for marker in markers)):
            raise ValueError(f"expected error at the invalid virtual edge: {output}")

    external = nodes | {"external": {"kind": "my_sv_plugin", "source": "root[bus]"}}
    for name, graph in (("opaque-plain", external),
                        ("opaque-metadata", external | {"external": external["external"] |
                            {"notes": [{"k": None}], "stray-field": 123, "name": "ignored"}})):
        result = render(executable, work, name, {"settings": {"strict_kinds": False}, "nodes": graph})
        if result.returncode:
            raise ValueError(diagnostics(result))
    plain = read_output(work / "opaque-plain")
    if plain != read_output(work / "opaque-metadata") or "clk_tree_my_sv_plugin external;" not in plain["node/base/tree.sv"]:
        raise ValueError("SV-only nodes must ignore metadata and keep their declared class reference")
    return len(invalid) + len(binding_cases) + 3


def check_external_graph(executable: str, work: Path) -> int:
    settings = {"class_regmodel": "regmodel_t", "kind_aliases": {"clock_sink": "clk"}}
    root = {"kind": "source", "frequence": 24000000, "outputs": ["out"]}
    root_name = "ref/axi\nroot"
    sink = {"kind": "clock_sink", "source": f"{root_name}[out]", "path": "dut.leaf"}
    nodes = {root_name: root, "cpu/leaf": sink}
    config = work / "external.yaml"
    (work / "external-source.json").write_text(json.dumps({root_name: root}), encoding="utf-8")
    (work / "external-sink.json").write_text(json.dumps({"cpu/leaf": sink}), encoding="utf-8")
    config.write_text(f"settings: {json.dumps(settings)}\nnodes: !include external-source.json external-sink.json\n",
                      encoding="utf-8")
    result = render(executable, work, "external", config)
    if result.returncode:
        raise ValueError(diagnostics(result))
    products = read_output(work / "external")
    tree = products["node/base/tree.sv"]
    if ('clk_tree_clk cpu_leaf;' not in tree or '"cpu/leaf"' not in tree
            or json.dumps(f"{root_name}[out]") not in tree
            or 'cpu_leaf.set_source("", ref_axi_root["out"]);' not in tree
            or "cpu_leaf_tap_default" not in products["connect.sv"]):
        raise ValueError("external graph lost a source, logical name, plugin, or interface")
    bad_endpoints = (
        ("bare-array", {"cpu/leaf": sink | {"source": root_name}},
         "nodes['cpu/leaf'].source", "须指定输出"),
        ("bad-input-port", {"cpu/leaf": sink | {"source": {"test": f"{root_name}[missing]"}}},
         "nodes['cpu/leaf'].source.test", "missing"),
        ("bare-array-redirect", {"cpu/leaf": sink | {"source": "ref/link"},
                                "ref/link": {"kind": "from", "source": root_name}},
         "nodes['ref/link'].source", "须指定输出"),
        ("indexed-scalar", {"cpu/leaf": sink | {"source": "xtal[core]"},
                            "xtal": {"kind": "source", "frequence": 24_000_000}},
         "nodes['cpu/leaf'].source", "没有具名输出"),
    )
    for label, consumers, field, reason in bad_endpoints:
        (work / "external-sink.json").write_text(json.dumps(consumers), encoding="utf-8")
        result = render(executable, work, label, config)
        output = diagnostics(result)
        markers = ("ValidationError", "clock_topology", field, reason, "external-sink.json")
        if (not result.returncode or (work / label).exists()
                or any(marker not in output for marker in markers)):
            raise ValueError(f"expected a located topology error before generation ({label}): {output}")
    cycles = (
        ("self-cycle", {"cpu/leaf": sink | {"source": "cpu/leaf"}},
         ("nodes['cpu/leaf'].source",), ("cpu/leaf -> cpu/leaf",)),
        ("rewritten-cycle", {"cpu/leaf": sink | {"source": "return_link"},
                             "return_link": {"kind": "from", "source": "cpu/leaf"}},
         ("nodes['cpu/leaf'].source",), ("cpu/leaf -> cpu/leaf",)),
        ("array-cycle", {"cpu/leaf": sink | {"source": {"feedback": "hub[slot]"}},
                         "hub": {"kind": "cell", "outputs": ["slot"], "source": "cpu/leaf"}},
         ("nodes['cpu/leaf'].source.feedback", "nodes.hub.source"),
         ("cpu/leaf -> hub -> cpu/leaf", "hub -> cpu/leaf -> hub")),
    )
    for label, consumers, locations, paths in cycles:
        (work / "external-sink.json").write_text(json.dumps(consumers), encoding="utf-8")
        result = render(executable, work, label, config)
        output = diagnostics(result)
        if (result.returncode != 1 or (work / label).exists()
                or not all(marker in output for marker in ("clock_topology", "external-sink.json"))
                or not any(location in output for location in locations)
                or not any(path in output for path in paths)):
            raise ValueError(f"expected a source cycle with its exact input location ({label}): {output}")
    (work / "external-sink.json").write_text(json.dumps({"cpu/leaf": sink,
        "excluded_loop": {"kind": "clk", "source": "excluded_loop", "exclude": True},
    }), encoding="utf-8")
    excluded = render(executable, work, "excluded-cycle", config)
    if excluded.returncode or read_output(work / "excluded-cycle") != products:
        raise ValueError("excluded loop must not change the generated graph: " + diagnostics(excluded))
    invalid = (
        ("ref_axi_root", nodes | {"ref_axi_root": root}),
        ("source", nodes | {"cpu/leaf": sink | {"source": f"{root_name}[missing]"}}),
        ("'gate'", nodes | {"gate": {"kind": "gate", "control_connections": {"enable": "reg.x"}}}),
    )
    for i, (field, candidate) in enumerate(invalid):
        result = render(executable, work, f"invalid-external-{i}", {"settings": settings, "nodes": candidate})
        output = diagnostics(result)
        if result.returncode == 0 or field not in output or "ValidationError" not in output:
            raise ValueError(f"expected validation error for {field}: {output}")
    for i, options in enumerate(({}, {"settings": {}}, {"settings": settings})):
        case = f"unknown-kind-{i}"
        result = render(executable, work, case, options | {
            "nodes": {"cpu/leaf": {"kind": "unmapped_kind", "notes": {"key": 1}}},
        })
        output = diagnostics(result)
        if not result.returncode or any(token not in output for token in (
            "ValidationError", "nodes['cpu/leaf'].kind", "unknown_node_kind",
            "unmapped_kind", "kind_aliases", f"{case}.json",
        )) or (work / case).exists():
            raise ValueError(f"expected unknown kind before generation ({case}): {output}")
    result = render(executable, work, "invalid-kind-type", {
        "nodes": {"cpu/leaf": {"kind": ["clk"]}},
    })
    output = diagnostics(result)
    if not result.returncode or any(token not in output for token in (
        "ValidationError", "cpu/leaf", ".kind", "valid string", "invalid-kind-type.json",
    )) or "kind_aliases" in output:
        raise ValueError(f"expected kind field type error: {output}")
    domain = work / "invalid-domain.json"
    other = work / "unknown-domain.json"
    domain.write_text(json.dumps({"sys/typed": root | {"frequence": "bad"}}), encoding="utf-8")
    other.write_text(json.dumps({"sys/unknown": {"kind": "unregistered"}}), encoding="utf-8")
    config = work / "mixed-errors.yaml"
    config.write_text(f"nodes: !include {domain.name} {other.name}\n", encoding="utf-8")
    result = render(executable, work, config.stem, config)
    output = diagnostics(result)
    markers = ("nodes['sys/typed'].frequence", "int_parsing", domain.name,
               "nodes['sys/unknown'].kind", "unknown_node_kind", other.name)
    if (not result.returncode or (work / config.stem).exists()
            or any(marker not in output for marker in markers)
            or sorted(markers, key=output.index) != list(markers)):
        raise ValueError(f"expected independent errors with field and import locations: {output}")
    return len(bad_endpoints) + len(cycles) + len(invalid) + 5


def check_binding_locations(executable: str, work: Path) -> int:
    settings = {"class_regmodel": "regmodel_t"}
    root = {"xtal": {"kind": "source", "frequence": 24_000_000}}
    gate = {"kind": "gate", "source": "xtal", "outputs": ["out"]}
    node = "sys/gate"
    base = work / "binding-base.json"
    overlay = work / "binding-overlay.json"
    config = work / "binding-layered.yaml"
    config.write_text(f"settings: {json.dumps(settings)}\nnodes: !include {base.name} {overlay.name}\n",
                      encoding="utf-8")
    layered = gate | {"reg": "blk.ctrl.legacy", "regs": {"reg": "blk.ctrl.base"}}
    base.write_text(json.dumps(root | {node: layered}), encoding="utf-8")
    overlay.write_text(json.dumps({node: {"output_regs": {"out": {"reg": "blk.ctrl.selected"}}}}),
                       encoding="utf-8")
    original = render(executable, work, "binding-original", {
        "settings": settings, "nodes": root | {node: gate | {"reg": "blk.ctrl.selected"}},
    })
    composed = render(executable, work, "binding-composed", config)
    products = read_output(work / "binding-composed")
    if (original.returncode or composed.returncode or products != read_output(work / "binding-original")
            or 'sys_gate["out"].f_reg.field = regmodel.blk.ctrl.selected;' not in products["node/base/tree.sv"]):
        raise ValueError("layered bindings changed the winning register: "
                         + diagnostics(original) + diagnostics(composed))
    invalid = (
        (gate | {"reg": "blk..en"}, {}, "reg", base.name, "blk..en"),
        (gate | {"regs": {"reg": "blk.en[0:1]"}}, {}, "regs.reg", base.name, "0:1"),
        (layered, {"output_regs": {"out": {"reg": "blk\n.ctrl.en"}}},
         "output_regs.out.reg", overlay.name, r"blk\n.ctrl.en"),
    )
    for i, (binding, overrides, field, origin, value) in enumerate(invalid):
        base.write_text(json.dumps(root | {node: binding}), encoding="utf-8")
        overlay.write_text(json.dumps({node: overrides}), encoding="utf-8")
        label = f"bad-binding-{i}"
        result = render(executable, work, label, config)
        output = diagnostics(result)
        markers = ("ValidationError", "register_binding", "nodes['sys/gate']." + field, origin, value)
        if (not result.returncode or (work / label).exists()
                or any(marker not in output for marker in markers)):
            raise ValueError(f"expected the winning binding field and source ({label}): {output}")
    return len(invalid)


def check_optional_load(executable: str, work: Path) -> int:
    nodes = {"xtal": {"kind": "source", "frequence": 24_000_000}}
    for name, roles in (("div", ("div",)), ("dto", ("step", "bypass"))):
        for mode, extra_roles in (("direct", ()), ("latched", ("load",))):
            node = f"{mode}_{name}"
            nodes[node] = {
                "kind": f"div_{name}", "source": "xtal",
                "regs": {role: f"{node}_ctrl.{role}" for role in ("rst", *roles, *extra_roles)},
            }
    for limit in (128, 32_768):
        nodes[f"wide_{limit}"] = nodes["direct_div"] | {"max_ratio": limit, "ratio": limit}
    data = {
        "settings": {"class_regmodel": "regmodel_t", "direct_config": True}, "nodes": nodes,
    }
    result = render(executable, work, "divider-load", data)
    if result.returncode:
        raise ValueError(diagnostics(result))
    generated = read_output(work / "divider-load")
    tree = generated["node/base/tree.sv"]
    for name in ("div", "dto"):
        if (f"direct_{name}.f_rst" not in tree or f"direct_{name}.f_load" in tree
                or f"latched_{name}.f_load" not in tree):
            raise ValueError(f"incorrect optional load bindings for {name}")
    for limit in (128, 32_768):
        if f"wide_{limit}.max_ratio = {limit};" not in tree:
            raise ValueError(f"divider limit {limit} was not emitted")
    if ("nodes[i].post_register_bind();" not in tree
            or "_resolved_ratio <= bound_max_ratio;" not in generated["node/plugin/div_div.sv"]
            or "_resolved_ratio != 1 -> _resolved_ratio >= bound_min_ratio;"
            not in generated["node/plugin/div_dto.sv"]):
        raise ValueError("divider solving did not account for the bound register width")
    _, _, probe = generated["node/plugin/div_dto.sv"].partition("task exercise_functional_contract(")
    probe = probe.partition("endtask")[0]
    if ("step_limit_for_width(" not in probe or "width = $clog2(step_limit);" not in probe
            or "mask = int'(step_limit) - 1;" not in probe):
        raise ValueError("DTO functional probe must use the same effective step width as programming")
    invalid = (
        ({"max_ratio": "128"}, "nodes.wide_128.max_ratio", "int_type"),
        ({"max_ratio": 0}, "nodes.wide_128.max_ratio", "greater_than_equal"),
        ({"ratio": 129}, "nodes.wide_128.ratio", "ratio_range"),
    )
    for i, (updates, loc, error) in enumerate(invalid):
        name = f"divider-envelope-invalid-{i}"
        result = render(executable, work, name, data | {
            "nodes": nodes | {"wide_128": nodes["wide_128"] | updates},
        })
        log = diagnostics(result)
        if result.returncode != 1 or (work / name).exists() or loc not in log or error not in log:
            raise ValueError(f"expected a located divider range error: {log}")
    return len(invalid)


def main() -> None:
    checker = ROOT / FAMILY / "tools/check_plugin_ownership.py"
    for args in ([], ["--self-test"]):
        result = subprocess.run([sys.executable, str(checker), *args], capture_output=True, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode:
            raise ValueError(diagnostics(result))
    executable = renderer()
    workspace = ROOT / ".agent-tmp"
    workspace.mkdir(exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix="clock-tree-generation-", dir=workspace) as directory:
        work = Path(directory)
        for name, enabled in (("normal", False), ("direct_config", True)):
            data = {
                "settings": {"class_regmodel": "regmodel_t", "direct_config": enabled},
                "nodes": {"root": {"kind": "source", "frequence": 24000000},
                          "sink": {"kind": "clk", "source": "root", "path": "dut.clk",
                                   "outputs": ["leaf"], "output_config": {"leaf": {"enabled": 1}}}},
            }
            run = render(executable, work, name, data)
            if run.returncode:
                raise ValueError(diagnostics(run))
            results[name] = read_output(work / name)
        rejected_node_fields = check_node_fields(executable, work, data, results["direct_config"])
        rejected_external = check_external_graph(executable, work)
        rejected_bindings = check_binding_locations(executable, work)
        rejected_dividers = check_optional_load(executable, work)
        rejected_rewrites = check_graph_rewrite(executable, work)
    disabled, enabled = results["normal"], results["direct_config"]
    compare(disabled, enabled)
    print(json.dumps({"passed": True, "family": FAMILY,
                      "profiles": {name: len(products) for name, products in results.items()},
                      "rejected_controls": check_controls(disabled, enabled) + rejected_node_fields
                      + rejected_external + rejected_bindings + rejected_rewrites + rejected_dividers}))


if __name__ == "__main__":
    main()
