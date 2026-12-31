"""Check clock-tree generation, with a small compile check for routine changes."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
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

PROBE_RAL = """import uvm_pkg::*;

class fixture_reg extends uvm_reg;
    function new(string name);
        super.new(name, 32, UVM_NO_COVERAGE);
    endfunction
endclass

class fixture_control;
    fixture_reg div_register = new("div_register");
    fixture_reg select_register = new("select_register");
    uvm_reg_field div = new("div");
    uvm_reg_field select = new("select");

    function new(int div_width = 6);
        div.configure(div_register, div_width, 0, "RW", 0, 0, 1, 1, 0);
        select.configure(select_register, 6, 0, "RW", 0, 0, 1, 1, 0);
    endfunction
endclass
class fixture_ral extends uvm_reg_block;
    fixture_control ctrl;
    function new(int div_width = 6);
        super.new("fixture_ral");
        ctrl = new(div_width);
    endfunction
endclass
"""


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
                if (name.startswith("node/") and name not in CONFIG_EXCLUSIONS) or name == "configurations.sv"]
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


def input_with_configuration(data: dict) -> dict:
    """Convert compact single-case fixtures to the same public input as real projects."""
    if "configurations" in data or "nodes" not in data:
        return data
    runtime = {"freq", "enabled", "stable", "ratio", "open", "sel",
               "external_sel", "external_scan", "scan_sel", "scan_mode", "external_ratio", "inverted",
               "frequence", "unfix_frequence"}
    topology, configuration = {}, {}
    for name, node in data["nodes"].items():
        topology[name] = {key: value for key, value in node.items() if key not in runtime | {"output_config"}}
        fields = {key: value for key, value in node.items() if key in runtime}
        for output, override in node.get("output_config", {}).items():
            values = {key: value for key, value in override.items() if key in runtime}
            if values:
                fields.setdefault("output_config", {})[output] = values
            if "group_id" in override:
                topology[name].setdefault("output_config", {})[output] = {"group_id": override["group_id"]}
        if fields and not node.get("exclude"):
            configuration[name] = fields
    return data | {"nodes": topology, "configurations": {"": configuration}}


def render(executable: str, work: Path, name: str, data: dict | Path, *,
           template_root: Path = ROOT / FAMILY) -> subprocess.CompletedProcess:
    if isinstance(data, Path):
        config = data
    else:
        config = work / f"{name}.json"
        config.write_text(json.dumps(input_with_configuration(data)), encoding="utf-8")
    output = work / name
    return subprocess.run([executable, str(template_root), str(config), str(output)],
                          capture_output=True, timeout=25,
                          env=os.environ | {"PYTHONIOENCODING": "utf-8"})


def elaborate_routing(work: Path, uvm: Path) -> None:
    ral = work / "fixture_ral.sv"
    ral.write_text(PROBE_RAL, encoding="ascii")
    elaborate(work / "pll-routing", uvm, "clock_tree_plugins_probe",
              ("clock_tree_plugins_probe", "clock_tree_register_probe"), ral)


def elaborate(output: Path, uvm: Path, probe: str | Path, tops: tuple[str, ...], *sources: Path,
              filelist_name: str = "config.f") -> None:
    from pyslang import DiagnosticEngine
    try:
        from pyslang import Driver
    except ImportError:
        from pyslang.driver import Driver

    probe_path = ROOT / f"tools/{probe}.sv" if isinstance(probe, str) else probe
    command = ["slang", "--single-unit", "--allow-use-before-declare",
               *(arg for top in tops for arg in ("--top", top)),
               "--timescale", "1ns/1ps", "-DUVM_NO_DPI", f'-I"{uvm.as_posix()}"',
               f'"{(uvm / "uvm_pkg.sv").as_posix()}"',
               *(f'"{source.as_posix()}"' for source in sources),
               "-F", f'"{(output / filelist_name).as_posix()}"', f'"{probe_path.as_posix()}"']
    driver = Driver()
    driver.addStandardArgs()
    if not driver.parseCommandLine(" ".join(command)) or not driver.processOptions() or not driver.parseAllSources():
        raise ValueError("pyslang could not parse the clock-tree fixture")
    compilation = driver.createCompilation()
    errors = [diag for diag in compilation.getAllDiagnostics() if diag.isError()]
    if errors:
        raise ValueError(DiagnosticEngine.reportAll(compilation.sourceManager, errors[:20]))
    if {item.name for item in compilation.getRoot().topInstances} != set(tops):
        raise ValueError(f"clock-tree fixtures not elaborated: {tops}")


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
        (("freq", "integer"), {"freq": "invalid"}),
        (("'frequence'", "已停用", "'freq'"), {"frequence": 12_000_000}),
        (("'frequence'", "已停用", "'freq'"), {"freq": 12_000_000, "frequence": 12_000_000}),
        (("'unfix_frequence'", "已停用", "'freq'"), {"unfix_frequence": True}),
        (("'frequence'", "已停用", "'freq'"),
         {"output_config": {"1": {"frequence": 12_000_000}}}),
        ((".path",), {"path": ["dut", "clk"]}),
    )
    for i, (tokens, overrides) in enumerate(invalid):
        target = "outputs_probe" if "output_config" in overrides else "sink"
        candidate = data | {"nodes": nodes | {target: nodes[target] | metadata | overrides}}
        name = f"invalid-node-{i}"
        result = render(executable, work, name, candidate)
        output = (result.stdout + result.stderr).decode(errors="replace")
        if (not result.returncode or not all(token in output for token in (*tokens, "ValidationError"))
                or (work / name / "node/base/tree.sv").exists()):
            raise ValueError(f"expected pre-generation validation error for {tokens}: {output}")
    return len(invalid)


def check_graph(executable: str, work: Path) -> int:
    settings = {"direct_config": True, "class_regmodel": "regmodel_t"}
    root = {"freq": 24_000_000, "kind": "pll2", "pll_kind": "INNO"}
    mux = {"kind": "mux", "sel": 2, "source": {"2": "root[0]", "5": "root[1]"}}
    leaf = {"kind": "clk", "source": "root[0]", "path": "dut.clk"}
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

    return len(cyclic)


def check_external_graph(executable: str, work: Path) -> int:
    settings = {"class_regmodel": "regmodel_t"}
    root = {"kind": "pll2", "pll_kind": "INNO", "freq": 24000000}
    sink = {"kind": "clk", "source": "ref/axi[0]", "path": "dut.leaf"}
    select = {"kind": "mux", "source": {"1": "ref/axi[0]"}, "sel": 1}
    nodes = {"ref/axi": root, "cpu/leaf": sink, "selector": select}
    config = work / "external.yaml"
    fixture = input_with_configuration({"nodes": nodes})
    topology = fixture["nodes"]
    (work / "external-source.json").write_text(json.dumps({"ref/axi": topology["ref/axi"]}), encoding="utf-8")
    (work / "external-sink.json").write_text(json.dumps({name: topology[name] for name in ("cpu/leaf", "selector")}),
                                            encoding="utf-8")
    config.write_text(f"settings: {json.dumps(settings)}\nnodes: !include external-source.json external-sink.json\n"
                      f"configurations: {json.dumps(fixture['configurations'])}\n", encoding="utf-8")
    result = render(executable, work, "external", config)
    if result.returncode:
        raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
    products = read_output(work / "external")
    tree = products["node/base/tree.sv"]
    if ('clk_tree_clk cpu_leaf;' not in tree or '"cpu/leaf"' not in tree
            or 'cpu_leaf.set_source("", ref_axi["0"]);' not in tree
            or 'selector.set_source("1", ref_axi["0"]);' not in tree
            or 'selector.set_source("0",' in tree or "tree.selector.sel = 1;" not in products["configurations.sv"]
            or "cpu_leaf_tap_default" not in products["connect.sv"]):
        raise ValueError("external graph lost a source, logical name, plugin, or interface")
    invalid = (
        ("'from'", nodes | {"cpu/leaf": sink | {"kind": "from", "notes": {"key": 1}}}),
        ("ref_axi", nodes | {"ref_axi": root}),
        ("source", nodes | {"cpu/leaf": sink | {"source": "ref/axi[missing]"}}),
        ("必须指定输出组", nodes | {"cpu/leaf": sink | {"source": "ref/axi"}}),
        ("'gate'", nodes | {"gate": {"kind": "gate", "control_connections": {"enable": "reg.x"}}}),
        ("'sel' 或 'external_sel'", nodes | {"selector": {"kind": "mux", "source": {"1": "ref/axi[0]"}}}),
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
                       "tree.wide.ratio = 128;", "tree.narrow.ratio = 8;", "tree.fixed_div._hardwired = 1'b1;"):
        if assignment not in tree and assignment not in products["configurations.sv"]:
            raise ValueError(f"divider fixture lost {assignment}")
    divider = products["node/plugin/div_div.sv"]
    bind_hook = divider.partition("function void post_register_bind();")[2].partition("endfunction")[0]
    if ("if (!_hardwired)" not in bind_hook
            or "max_ratio = clk_tree_div_max_ratio_for_width(clk_tree_reg_field_width(f_div));" not in bind_hook
            or "!_hardwired -> max_ratio > 0 && _resolved_ratio <= max_ratio;" not in divider
            or "max_ratio = 64;" in divider):
        raise ValueError("divider solver ceiling must come from the bound field, not a fixed default")
    build = tree.partition("tree::build(")[2].partition("endfunction")[0]
    resolve = tree.partition("function bit resolve_configuration();")[2].partition("endfunction")[0]
    if (not 0 <= build.find("narrow.f_div.width = 3;") < build.find(".post_register_bind();")
            < build.find("resolve_configuration()")
            or not 0 <= resolve.find(".sample_external_controls(") < resolve.find("randomize()")):
        raise ValueError("divider bind hook must run between register binding and solving")


def check_pll_and_routing(executable: str, work: Path) -> int:
    selector = {"kind": "clk_mux_3to3", "source": {"0": "a", "1": "b", "2": "c"},
                "sel": 36, "out_paths": {"0": "dut.a", "1": "dut.b", "2": "dut.c"}}
    dual = {"kind": "pll2", "pll_kind": "INNO", "source": "a",
            "output_config": {"left": {"freq": 480_000_000}, "right": {"freq": 240_000_000}}}
    nodes = {key: {"kind": "source", "freq": rate}
             for key, rate in zip("abc", (24_000_000, 30_000_000, 48_000_000))}
    nodes.update({
        "pick": selector,
        "fixed_div": {"kind": "eth_div", "source": "pick[1]", "ratio": 20},
        "scan_div": {"kind": "eth_div", "source": "pick[2]", "scan_mode": True},
        "prog_div": {"kind": "eth_div", "source": "a", "regs": {"div": "ctrl.div[5:0]"}},
        "prog_pick": {key: value for key, value in selector.items() if key != "sel"}
                     | {"reg": "ctrl.select[5:0]", "out_paths": {}},
        "single": {"kind": "pll", "pll_kind": "DW", "freq": 96_000_000},
        "sc": {"kind": "pll", "pll_kind": "SC", "freq": 96_000_000},
        "tci": {"kind": "pll", "pll_kind": "TCI", "freq": 96_000_000},
        "dual": dual | {"out_paths": {"left": "dut.inno_left", "right": "dut.inno_right"}},
        "dw_dual": dual | {"pll_kind": "DW", "out_paths": {"left": "dut.left", "right": "dut.right"}},
        "watch": {"kind": "clk", "source": "dual[right]"},
    })
    dw_profile = {"outputs": ["left", "right"], "vco_min_hz": 1_200_000_000, "vco_max_hz": 3_200_000_000, "freq_tolerance": 0.02,
                  "fbdiv_max": 200, "p_max": 3}
    data = {"settings": {"direct_config": True, "class_regmodel": "fixture_ral",
                         "plugin": {"pll_dw": dw_profile, "pll_inno": {"outputs": ["left", "right"]}}},
            "nodes": nodes}
    result = render(executable, work, "pll-routing", data)
    if result.returncode:
        raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
    generated = read_output(work / "pll-routing")
    uvm_dir = os.environ.get("CLOCK_TREE_UVM_SRC")
    if uvm_dir:
        elaborate_routing(work, Path(uvm_dir).resolve())
    tree = generated["node/base/tree.sv"]
    for expected in (
        'single.kind = "pll";', 'pll#(clk_tree_pll_dw) single;', 'pll#(clk_tree_pll_sc) sc;',
        'pll#(clk_tree_pll_tci) tci;', 'pll2#(clk_tree_pll_inno) dual[string];',
        'pll2#(clk_tree_pll_dw) dw_dual[string];',
        'dual["left"].freq = 480000000;', 'dual["right"].freq = 240000000;',
        'watch.set_source("", dual["right"]);',
        'fixed_div.set_source("", pick["1"]);', 'scan_div.set_source("", pick["2"]);',
        'scan_div.scan_mode = 1\'b1;', 'fixed_div.ratio = 20;',
        'pick["2"].set_output_peer("0", pick["0"]);',
        'dual["left"].output_name = "0";', 'dual["right"].output_name = "1";',
        'prog_pick["0"].f_reg.field = regmodel.ctrl.select;',
        'prog_div.f_div.width = 6;',
        'if (prog_div.f_div.effective_width() == 0)',
    ):
        if expected not in tree and expected not in generated["configurations.sv"]:
            raise ValueError(f"new plugins did not generate {expected}")
    if tree.count(".f_reg.field = regmodel.ctrl.select;") != 1:
        raise ValueError("shared selector must have exactly one generated register binding")
    dw = generated["node/plugin/pll_dw.sv"]
    for setting in ("VCO_MIN_HZ = 1200000000", "VCO_MAX_HZ = 3200000000", "FREQ_TOLERANCE = 0.02",
                    "FBDIV_MAX = 200", "P_MAX = 3"):
        if setting not in dw:
            raise ValueError(f"DW did not use its template settings: {setting}")
    if ".vco_min_hz =" in tree or ".freq_tolerance =" in tree:
        raise ValueError("DW device settings were assigned per node")
    for plugin in ("eth_div", "clk_mux_3to3"):
        for file in ("all.f", "config.f"):
            if f"node/plugin/{plugin}.sv" not in filelist(generated, file):
                raise ValueError(f"{file} is missing {plugin}")
    common = {role: f"ctrl.{role}" for role in ("lock", "pd", "refdiv", "fbdiv")}
    left = {role: f"ctrl.left_{role}" for role in ("postdiv1", "postdiv2")}
    right = {role: f"ctrl.right_{role}" for role in left}
    groups = {"left": {"freq": 480_000_000, "group_id": "0"},
              "right": {"freq": 240_000_000, "group_id": "1"}}
    paired = dual | {"regs": common, "output_config": groups,
                     "output_regs": {"left": left, "right": right}}
    run = render(executable, work, "inno-pair",
                 data | {"nodes": nodes | {"dual": paired | {"regs": common | left}}})
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    inno = read_output(work / "inno-pair")["node/base/tree.sv"]
    for output, postdiv in (("left", "left_postdiv1"), ("right", "right_postdiv1")):
        for member, field in (("lock", "lock"), ("postdiv1", postdiv)):
            if f'dual["{output}"].f_{member}.field = regmodel.ctrl.{field};' not in inno:
                raise ValueError(f"INNO {output}: incorrect binding for {member}")
    other_output_regs = {output: {role: f"other.{output}_{role}" for role in fields}
                         for output, fields in paired["output_regs"].items()}
    for duplicate in (False, True):
        other_common = common if duplicate else {role: f"other.{role}" for role in common}
        other = paired | {"regs": other_common, "output_regs": other_output_regs}
        candidate = data | {"nodes": nodes | {"dual": paired, "another_inno": other}}
        run = render(executable, work, f"inno-owners-{duplicate}", candidate)
        message = (run.stdout + run.stderr).decode(errors="replace")
        if (not duplicate and run.returncode) or (
                duplicate and (not run.returncode or "CONTROL_OWNER_CONFLICT" not in message)):
            raise ValueError(f"incorrect INNO ownership decision: {message}")
    rejected = (
        ("single", {"pll_kind": "INNO"}, "pll_kind"),
        ("single", {"outputs": ["o"]}, "settings.plugin"),
        ("dual", {"outputs": ["left"]}, "settings.plugin"),
        ("dual", {"pll_kind": ["INNO"]}, "pll_kind"),
        ("dw_dual", {"out_paths": {"wrong": "dut.clock"}}, "'wrong'"),
        ("dw_dual", {"out_paths": {"left": "dut.same", "right": "dut.same"}}, "DUP_PLL_OUT_PATH"),
        ("dual", {"out_paths": {"left": "dut.same", "right": "dut.same"}}, "DUP_PLL_OUT_PATH"),
        ("watch", {"source": "dual"}, "'left'"),
        ("pick", {"source": {"1": "b", "2": "c"}}, "'source' keys"),
        ("pick", {"sel": 64}, "equal to 63"),
        ("pick", {"sel": None}, "provide fixed"),
        ("pick", {"output_config": {"0": {"sel": 1}}}, "per-output"),
        ("fixed_div", {"ratio": 65}, "equal to 64"),
        ("fixed_div", {"source": None}, "upstream"),
        ("scan_div", {"regs": {"div": "ctrl.div"}}, "external"),
        ("c", {"exclude": True}, "'source' keys"),
        ("dual", paired | {"source": None}, "reference"),
        ("dual", paired | {"output_regs": {"left": left}}, "complete"),
        ("dual", paired | {"output_config": groups | {"right": groups["right"] | {"group_id": "0"}}},
         "distinct"),
        ("dual", paired | {"output_regs": {"left": left, "right": right | {"lock": "ctrl.other_lock"}}},
         "share"),
        ("dual", paired | {"output_regs": {"left": left, "right": left}}, "belong"),
    )
    for index, (name, changes, expected) in enumerate(rejected):
        candidate = data | {"nodes": nodes | {name: nodes[name] | changes}}
        run = render(executable, work, f"bad-routing-{index}", candidate)
        message = (run.stdout + run.stderr).decode(errors="replace")
        if not run.returncode or expected not in message:
            raise ValueError(f"{name} {changes}: expected {expected!r} in rejection: {message}")
    retired = ("pll_dw", "pll_inno", "pll_sc", "pll_tci")
    for kind in retired:
        candidate = {"nodes": {"retired": {"kind": kind, "freq": 96_000_000}}}
        run = render(executable, work, f"retired-pll-{kind}", candidate)
        if not run.returncode or b"unknown_node_kind" not in run.stdout + run.stderr:
            message = (run.stdout + run.stderr).decode(errors="replace")
            raise ValueError(f"expected internal PLL kind rejection for {kind}: {message}")
    bad_profiles = (dw_profile | {"vco_min_hz": 3_300_000_000},
                    {key: value for key, value in dw_profile.items() if key != "vco_max_hz"})
    for index, profile in enumerate(bad_profiles):
        candidate = data | {"settings": data["settings"] | {"plugin": {"pll_dw": profile, "pll_inno": {"outputs": ["left", "right"]}}}}
        run = render(executable, work, f"dw-invalid-profile-{index}", candidate)
        if not run.returncode or b"VCO" not in run.stdout + run.stderr:
            raise ValueError("invalid DW VCO settings were not rejected")
    candidate = data | {"settings": data["settings"] | {"plugin": {"pll_dw": dw_profile | {"p_max": 8}, "pll_inno": {"outputs": ["left", "right"]}}}}
    run = render(executable, work, "dw-invalid-p-max", candidate)
    if not run.returncode or b"p_max" not in run.stdout + run.stderr:
        raise ValueError("invalid DW post-divider upper bound was not rejected")
    dw_roles = ("lock", "fbdiv", "prediv", "reset", "pwron", "shift", "bypass",
                "divvcor", "r", "p", "divvcop", "enr", "enp")
    dw_regs = {role: f"ctrl.dual_{role}" for role in dw_roles}
    dw_pair = nodes["dw_dual"] | {"regs": dw_regs, "output_config": {
        "left": {"freq": 600_000_000}, "right": {"freq": 400_000_000}}}
    dw_nodes = nodes | {"dw_dual": dw_pair,
                       "watch_dw": {"kind": "clk", "source": "dw_dual[right]"}}
    run = render(executable, work, "dw-pair", data | {"nodes": dw_nodes})
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    dw_tree = read_output(work / "dw-pair")["node/base/tree.sv"]
    for role in dw_roles:
        binding = f".f_{role}.field = regmodel.ctrl.dual_{role};"
        if dw_tree.count(binding) != 1 or f'dw_dual["left"]{binding}' not in dw_tree:
            raise ValueError(f"programmable DW must bind {role} on P only")
    if 'watch_dw.set_source("", dw_dual["right"]);' not in dw_tree:
        raise ValueError("DW R output was not routed independently")
    rejected_dw = (
        ({"dw_dual": dw_pair | {"regs": {"lock": "ctrl.lock"}}}, "fbdiv"),
        ({"dw_dual": dw_pair | {"source": None}}, "reference"),
        ({"dw_dual": dw_pair | {"output_regs": {"right": {"p": "ctrl.other"}}}}, "one shared"),
        ({"dw_dual": dw_pair | {"output_config": {
            "left": {"freq": 600_000_000}, "right": {"enabled": 0}}}}, "same enabled"),
        ({"other_dw": dw_pair | {"out_paths": {}}}, "CONTROL_OWNER_CONFLICT"),
    )
    for index, (changes, expected) in enumerate(rejected_dw):
        run = render(executable, work, f"dw-pair-invalid-{index}", data | {"nodes": dw_nodes | changes})
        message = (run.stdout + run.stderr).decode(errors="replace")
        if not run.returncode or expected not in message:
            raise ValueError(f"invalid DW pair did not report {expected!r}: {message}")
    first = nodes["single"] | {"source": "a", "regs": {role: f"ctrl.first_{role}" for role in dw_roles}}
    second = first | {"regs": {role: f"ctrl.second_{role}" for role in dw_roles}
                     | {"reset": first["regs"]["reset"]}}
    for duplicate in (False, True):
        candidate = data | {"nodes": nodes | {"single": first, "another_dw": first if duplicate else second}}
        run = render(executable, work, f"dw-owners-{duplicate}", candidate)
        message = (run.stdout + run.stderr).decode(errors="replace")
        expected = "CONTROL_OWNER_CONFLICT" if duplicate else "REG_SHARE"
        if not run.returncode or expected not in message:
            raise ValueError(f"incorrect DW ownership decision: {message}")
    return len(rejected) + len(rejected_dw) + len(retired) + len(bad_profiles) + 3


def check_external_controls(executable: str, work: Path) -> int:
    data = {"settings": {"direct_config": True, "plugin": {
        "pll_dw": {"outputs": ["clkoutp", "clkoutr"]}}}, "nodes": {
        "root": {"kind": "source", "freq": 24_000_000},
        "alternate": {"kind": "source", "freq": 12_000_000},
        "route": {"kind": "clk_mux_3to3", "source": {
            "0": "root", "1": "alternate", "2": "root"},
            "external_sel": "packed_selector", "external_scan": "scan", "scan_sel": 36},
        "mux_scan": {"kind": "mux", "source": {"0": "root", "1": "route[2]"},
                     "sel": 0, "external_scan": "scan", "scan_sel": 1},
        "polarity": {"kind": "inv_mux", "source": {"0": "root", "1": "alternate"},
                     "external_sel": "effective_polarity"},
        "peripheral": {"kind": "eth_div", "source": "mux_scan",
                       "external_ratio": "div_code", "external_scan": "scan"},
        "with_enable": {"kind": "clk_div_with_clken", "source": "root", "ratio": 2,
                        "output_aliases": {"enable_port": "hclken"}},
        "enable_sink": {"kind": "clk", "source": "with_enable[enable_port]"},
        "synth": {"kind": "pll2", "pll_kind": "DW", "source": "root",
                  "freq": 480_000_000,
                  "output_config": {"clkoutr": {"freq": 240_000_000}},
                  "output_aliases": {"p": "clkoutp", "r": "clkoutr"}},
        "synth_sink": {"kind": "clk", "source": "synth[r]"},
    }}
    run = render(executable, work, "external-controls", data)
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    products = read_output(work / "external-controls")
    tree = products["node/base/tree.sv"]
    for witness in (
        'mux_scan.set_source("1", route["2"]);',
        'route["0"].external_sel = "packed_selector";',
        'mux_scan.external_scan = "scan";',
        'polarity.external_sel = "effective_polarity";',
        'peripheral.external_ratio = "div_code";',
        'enable_sink.set_source("", with_enable["hclken"]);',
        'synth_sink.set_source("", synth["clkoutr"]);',
    ):
        if witness not in tree and witness not in products["configurations.sv"]:
            raise ValueError(f"外部控制生成缺少 {witness}")
    rejected = (
        ("route", {"output_aliases": {"0": "unknown"}}, "output_aliases"),
        ("route", {"output_aliases": {"2": "2"}}, "output_aliases"),
        ("route", {"sel": 0}, "combined"),
        ("mux_scan", {"scan_sel": 2}, "has no selectable source"),
        ("polarity", {"external_sel": "signal[0]"}, "external_sel"),
        ("peripheral", {"ratio": 2}, "combined"),
        ("peripheral", {"scan_mode": True}, "'scan_mode'"),
    )
    for index, (name, patch, diagnostic) in enumerate(rejected):
        nodes = data["nodes"].copy()
        nodes[name] = nodes[name] | patch
        run = render(executable, work, f"external-invalid-{index}", data | {"nodes": nodes})
        message = (run.stdout + run.stderr).decode(errors="replace")
        if run.returncode == 0 or diagnostic not in message:
            raise ValueError(f"{name}: expected {diagnostic!r}, got {message}")
    if uvm_dir := os.environ.get("CLOCK_TREE_UVM_SRC"):
        probe = "clock_tree_external_controls_probe"
        ral = work / "fixture_ral.sv"
        ral.write_text(PROBE_RAL, encoding="ascii")
        elaborate(work / "external-controls", Path(uvm_dir).resolve(), probe, (probe,), ral)
    return len(rejected)


def check_output_contract(executable: str, work: Path, *, basic_uvm: Path | None = None) -> int:
    xtal = {"kind": "source", "freq": 24_000_000}
    pll = {"kind": "pll2", "pll_kind": "INNO", "source": "xtal", "freq": 480_000_000}
    mux = {"kind": "clk_mux_3to3", "source": {"0": "xtal", "1": "inno[0]", "2": "dw[1]"}, "sel": 36}
    divider = {"kind": "clk_div_with_clken", "source": "xtal", "ratio": 2}
    nodes = {"xtal": xtal, "inno": pll, "dw": pll | {"pll_kind": "DW"},
             **{f"single_{kind.lower()}": pll | {"kind": "pll", "pll_kind": kind}
                for kind in ("DW", "SC", "TCI")},
             "mux": mux, "other": mux, "divider": divider,
             "fixed32": {"kind": "div32", "source": "xtal"},
             "sink": {"kind": "clk", "source": "mux[2]"},
             "enable": {"kind": "clk", "source": "divider[hclken]"},
             "fixed_sink": {"kind": "clk", "source": "fixed32"}}
    run = render(executable, work, "default-output-ports", {"nodes": nodes})
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    default_products = read_output(work / "default-output-ports")
    tree = default_products["node/base/tree.sv"]
    for line in ('mux["2"].set_source("1", inno["0"]);',
                 'other["2"].set_source("2", dw["1"]);',
                 'sink.set_source("", mux["2"]);',
                 'enable.set_source("", divider["hclken"]);',
                 'fixed32 = clk_tree_div32::type_id::create("fixed32");',
                 'clk_tree_pll#(clk_tree_pll_dw)::type_id::create("single_dw");',
                 'clk_tree_pll#(clk_tree_pll_sc)::type_id::create("single_sc");',
                 'clk_tree_pll#(clk_tree_pll_tci)::type_id::create("single_tci");',
                 'clk_tree_pll2#(clk_tree_pll_dw)::type_id::create("dw[0]");',
                 'clk_tree_pll2#(clk_tree_pll_inno)::type_id::create("inno[0]");',
                 'fixed32.kind = "div32";',
                 'fixed32.set_source("", xtal);', 'fixed_sink.set_source("", fixed32);'):
        if line not in tree:
            raise ValueError(f"Default output contract lost {line}")
    if "fixed32.f_" in tree:
        raise ValueError("Hardwired div32 emitted a register binding")
    settings = {"plugin": {"clk_mux_3to3": {"outputs": ["route_a", "route_b", "route_c"]},
                           "clk_div_with_clken": {"outputs": ["core", "bus", "valid"]}}}
    custom = nodes | {
        "mux": mux | {"out_paths": {"route_c": "dut.route_c"}},
        "divider": divider | {"out_paths": {"valid": "dut.valid"}},
        "inno": nodes["inno"] | {"output_config": {"0": {"freq": 480_000_000}}},
        "declared_divider": {"kind": "div_div_r", "source": "xtal", "ratio": 4},
        "sink": nodes["sink"] | {"source": "other[route_c]"},
        "enable": nodes["enable"] | {"source": "divider[valid]"},
    }
    run = render(executable, work, "project-output-ports", {"settings": settings, "nodes": custom})
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    products = read_output(work / "project-output-ports")
    tree = products["node/base/tree.sv"]
    for line in ('mux["route_c"].output_name = "2";',
                 'other["route_c"].set_output_peer("0", other["route_a"]);',
                 'sink.set_source("", other["route_c"]);',
                 'enable.set_source("", divider["valid"]);',
                 'divider["valid"].output_name = "hclken";',
                 'divider["valid"].set_output_peer("hclk", divider["bus"]);',
                 'fixed32 = clk_tree_div32::type_id::create("fixed32");',
                 'declared_divider.ratio = 4;'):
        if line not in tree and line not in products["configurations.sv"]:
            raise ValueError(f"Project output override changed or lost {line}")
    if "mux_route_c_out_default" not in products["connect.sv"] or "divider_valid_out_default" not in products["connect.sv"]:
        raise ValueError("Project output names lost their observation paths")

    annotated = {
        "root_metadata": {"owner": "rtl"},
        "settings": settings | {
            "strict_kinds": [False], "kind_aliases": {"div32": "clk"}, "notes": "unused",
            "plugin": settings["plugin"] | {
                "clk_mux_3to3": settings["plugin"]["clk_mux_3to3"] | {"notes": ["unused"]},
                "mux": {"outputs": ["unused"]}, "vendor_metadata": "not a mapping",
            },
        },
        "nodes": custom | {
            "inno": custom["inno"] | {"output_config": {"0": {"freq": 480_000_000, "notes": "unused"}}},
            "mux": custom["mux"] | {"output_config": {"route_c": {"notes": "unused"}}},
            "fixed32": custom["fixed32"] | {"foreign_metadata": {"kind": "clk"}},
        },
    }
    run = render(executable, work, "metadata-output-ports", annotated)
    if run.returncode or read_output(work / "metadata-output-ports") != products:
        raise ValueError("Metadata affected generation: " + (run.stdout + run.stderr).decode(errors="replace"))

    fixed_rejected = (
        *(({"ratio": value}, "DIV32_FIXED_RATIO") for value in (32, 16, None)),
        ({"unfix_ratio": False}, "RETIRED_CONFIG_FIELD"),
        ({"regs": {"div": "ctrl.div"}}, "不支持寄存器字段"),
    )
    rejected = (
        ({"nodes": nodes | {"xtal": xtal | {"outputs": []}}}, "settings.plugin"),
        ({"nodes": nodes | {"mux": mux | {"output": "2"}}}, "settings.plugin"),
        ({"settings": {"plugin": {"clk_mux_3to3": {"outputs": ["a", "b"]}}}, "nodes": nodes}, "distinct"),
    ) + tuple(
        ({"settings": {"class_regmodel": "regmodel_t"},
          "nodes": nodes | {"fixed32": nodes["fixed32"] | patch}}, diagnostic)
        for patch, diagnostic in fixed_rejected
    )
    rejected += (
        ({"nodes": {"typo": {"kind": "div_32"}}}, "unknown_node_kind"),
        ({"nodes": {"typo": {"kind": "div_32", "exclude": True}}}, "unknown_node_kind"),
        ({"nodes": {"missing": {"source": "xtal"}}}, "nodes.missing.kind"),
        ({"nodes": {"internal": {"kind": "pll_dw"}}}, "unknown_node_kind"),
        ({"nodes": {"typo": {"kind": "div_32"}},
          "settings": {"strict_kinds": False, "kind_aliases": {"div_32": "div32"}}}, "unknown_node_kind"),
        ({"nodes": nodes, "settings": {"plugin": {"mux": {"switch_cycles": "invalid"}}}}, "switch_cycles"),
        ({"nodes": nodes | {"mux": mux | {"output_config": {"2": {"sel": 36}}}}}, "per-output"),
    )
    if basic_uvm is not None:
        ral = work / "fixture_ral.sv"
        ral.write_text("import uvm_pkg::*;\n", encoding="ascii")
        probe = work / "output_smoke.sv"
        probe.write_text("""module dut;
    logic route_c, valid;
    clk_tree_tree_interface clock_if();
    clk_tree_tree tree;
    initial begin
        tree = new();
        clk_tree_apply_config(tree);
        tree.build(null);
        clk_tree_connect(clock_if, tree);
    end
endmodule
""", encoding="ascii")
        for profile in ("default-output-ports", "project-output-ports"):
            elaborate(work / profile, basic_uvm, probe, ("dut",), ral, filelist_name="all.f")
    else:
        rejected += (
            ({"nodes": nodes | {"enable": nodes["enable"] | {"source": "divider[2]"}}}, "hclken"),
            ({"nodes": nodes | {"sink": nodes["sink"] | {"source": "mux[3]"}}}, "mux[3]"),
            ({"settings": settings, "nodes": nodes}, "route_"),
            ({"settings": {"plugin": {"pll_dw": {"outputs": ["p", "p"]}}}, "nodes": nodes}, "distinct"),
        )
    for index, (data, diagnostic) in enumerate(rejected):
        name = f"bad-output-contract-{index}"
        run = render(executable, work, name, data)
        message = (run.stdout + run.stderr).decode(errors="replace")
        if not run.returncode or diagnostic not in message or (work / name / "node/base/tree.sv").exists():
            raise ValueError(f"output contract did not reject {diagnostic!r}: {message}")
    broken_template = work / "missing-plugin-template"
    shutil.copytree(ROOT / FAMILY, broken_template, ignore=shutil.ignore_patterns(".cursor", "__pycache__", "div32.sv.j2"))
    name = "missing-plugin"
    run = render(executable, work, name, {"nodes": nodes}, template_root=broken_template)
    log = run.stdout + run.stderr
    if (not run.returncode or b"missing_sv_plugin" not in log or b"nodes.fixed32" not in log
            or (work / name / "node/base/tree.sv").exists()):
        raise ValueError(f"missing same-name SV plugin was not rejected: {log.decode(errors='replace')}")
    return len(rejected) + 1


def check_extended_kinds(executable: str, work: Path, uvm: Path | None) -> int:
    upstream = {"kind": "source", "freq": 240_000_000}
    fixed = {"div2": 2, "div3": 3, "div32": 32, "div824": 824}
    leaves = {
        "clock": {"source": "sparse"},
        "pad_source": {"freq": 240_000_000},
        "occ_clk_cell": {"source": "endpoint"},
        "clockmux": {"source": {"0": "refclk", "1": "pad"}, "sel": 1},
        "mux2": {"source": {"0": "refclk"}, "sel": 0},
        "mux4": {"source": {"0": "refclk", "2": "two", "3": "three"}, "sel": 3},
        "dto_n": {"source": "refclk", "ratio": 4,
                  "regs": {"rst": "dto.rst", "bypass": "dto.bypass", "step": "dto.step"}},
        "div": {"source": "refclk", "ratio": 8, "regs": {"rst": "narrow.rst", "div": "narrow.div"}},
        "div_n": {"source": "refclk", "ratio": 8, "regs": {"rst": "other.rst", "div": "other.div"}},
        "div_n16": {"source": "refclk", "ratio": 131_072,
                    "regs": {"rst": "wide.rst", "div": "wide.div[18:2]", "load": "wide.load"}},
        **{kind: {"source": "refclk"} for kind in fixed},
    }
    names = ("endpoint", "pad", "occ", "sw", "single", "sparse", "dto_variant",
             "integer_a", "integer_b", "integer_16", "two", "three", "thirtytwo", "long_div")
    nodes = {name: {"kind": kind} | config for name, (kind, config) in zip(names, leaves.items(), strict=True)}
    nodes["integer_slice"] = {"kind": "div_n16", "source": "refclk", "ratio": 128,
                              "regs": {"rst": "byte_ctrl.rst", "div": "byte_ctrl.div[7:0]"}}
    settings = {"class_regmodel": "extended_ral", "direct_config": True}
    run = render(executable, work, "extended-kinds", {"settings": settings, "nodes": {"refclk": upstream} | nodes})
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    output = work / "extended-kinds"
    products = read_output(output)
    if any(path.startswith("skills/") for path in products):
        raise ValueError("Template maintenance skills must not become generated products")
    tree = products["node/base/tree.sv"]
    for name, config in nodes.items():
        kind = config["kind"]
        if (f'{name} = clk_tree_{kind}::type_id::create("{name}");' not in tree
                or f'{name}.kind = "{kind}";' not in tree):
            raise ValueError(f"{name}: kind {kind!r} was not instantiated by its own type")
        if kind in fixed:
            if (f"extends clk_tree_fixed_divider_base#({fixed[kind]});" not in products[f"node/plugin/{kind}.sv"]
                    or f"{name}.f_" in tree or f"{name}.ratio =" in tree):
                raise ValueError(f"{kind}: lost the built-in ratio or emitted a register binding")
    fixed_base = products["node/plugin/support/fixed_divider_base.sv"]
    for statement in ("_resolved_ratio == FIXED_RATIO;", "ratio = FIXED_RATIO;",
                      "_hardwired = 1'b1;", "unfix_ratio = 1'b0;"):
        if statement not in fixed_base:
            raise ValueError(f"Fixed divider behavior lost {statement}")
    for statement in ('sparse.set_source("2", two);', 'sparse.set_source("3", three);',
                      "integer_16.f_div.width = 17;", "integer_16.f_div.offset = 2;",
                      "integer_16.ratio = 131072;", "integer_slice.f_div.width = 8;",
                      "integer_slice.ratio = 128;"):
        if statement not in tree and statement not in products["configurations.sv"]:
            raise ValueError(f"Extended node contract lost {statement}")
    if 'sparse.set_source("1",' in tree:
        raise ValueError("Sparse mux inputs were renumbered")
    for kind in ("div", "div_n", "div_n16"):
        implementation = products[f"node/plugin/{kind}.sv"]
        if ("extends clk_tree_div_div;" not in implementation
                or "post_register_bind" in implementation or "constraint " in implementation):
            raise ValueError(f"{kind} must inherit the shared dynamic-width behavior")

    if uvm is not None:
        ral = work / "extended_ral.sv"
        ral.write_text("""import uvm_pkg::*;
class extended_div_controls;
    uvm_reg_field rst, div, load, bypass, step;
endclass
class extended_ral extends uvm_reg_block;
    extended_div_controls narrow, other, wide, byte_ctrl, dto;
    function new();
        super.new("extended_ral");
    endfunction
endclass
""", encoding="ascii")
        probe = work / "extended_smoke.sv"
        probe.write_text("module extended_smoke; clk_tree_tree tree; endmodule\n", encoding="ascii")
        for name in ("all.f", "config.f"):
            elaborate(output, uvm, probe, ("extended_smoke",), ral, filelist_name=name)

    rejected = (
        ("sw", {"source": {"0": "refclk"}}, "MUX_SOURCE_KEYS"),
        ("single", {"sel": 1}, "MUX_SEL_MISSING"),
        ("sparse", {"sel": 1}, "MUX_SEL_MISSING"),
        ("sparse", {"source": {"0": "refclk", "4": "refclk"}}, "MUX_SOURCE_KEYS"),
        ("pad", {"source": "refclk"}, "PAD_SOURCE_UPSTREAM"),
        ("two", {"ratio": 2}, "FIXED_DIVIDER_RATIO"),
        ("long_div", {"regs": {"div": "wide.div"}}, "不支持寄存器字段"),
    )
    for index, (name, patch, diagnostic) in enumerate(rejected):
        fixture = f"bad-extended-kind-{index}"
        run = render(executable, work, fixture, {"settings": settings, "nodes":
                     {"refclk": upstream} | nodes | {name: nodes[name] | patch}})
        message = (run.stdout + run.stderr).decode(errors="replace")
        if run.returncode == 0 or diagnostic not in message or (work / fixture / "node/base/tree.sv").exists():
            raise ValueError(f"{name}: expected {diagnostic!r}, got {message}")
    return len(rejected)


def check_register_policy_coverage(executable: str, work: Path) -> None:
    from check_clock_node_coverage import registered

    nodes = {kind: {"kind": kind, "source": "source"} for kind in (
        "clock", "clk", "cell", "occ_clk_cell", "div2", "div3", "div32", "div824")}
    nodes |= {kind: {"kind": kind, "freq": 24_000_000} for kind in ("source", "source_pad", "pad_source")}
    nodes["div_div_r"] = {"kind": "div_div_r", "source": "source", "ratio": 4}
    for kind in ("gate", "inv", "inv_cell"):
        nodes[kind] = {"kind": kind, "source": "source", "reg": f"ctrl.{kind}"}
    for kind in ("mux", "inv_mux", "clockmux", "mux2", "mux4", "clk_mux_3to3"):
        sources = {"0": "source", "1": "source_pad"}
        if kind == "clk_mux_3to3":
            sources["2"] = "pad_source"
        nodes[kind] = {"kind": kind, "source": sources, "reg": f"ctrl.{kind}[5:0]"}
    for kind in ("div", "div_div", "div_n", "div_n16", "div_dto", "dto_n", "eth_div", "clk_div_with_clken"):
        if kind in ("div_dto", "dto_n"):
            roles = ("rst", "load", "step", "bypass")
        elif kind == "eth_div":
            roles = ("div",)
        else:
            roles = ("rst", "load", "div")
        nodes[kind] = {"kind": kind, "source": "source", "ratio": 4,
                       "regs": {role: f"ctrl.{kind}_{role}[5:0]" for role in roles}}
        if kind == "clk_div_with_clken":
            nodes[kind]["regs"]["div"] = f"ctrl.{kind}_div[3:0]"
    pll_roles = {
        "DW": "lock fbdiv prediv reset pwron shift bypass divvcor r p divvcop enr enp",
        "SC": "lock vocpd postdivpd dsmpd pd bypass refdiv postdiv2 postdiv1 fbdiv",
        "TCI": "lock bypass pwrdn reset clkod clkf clkr bwadj",
        "INNO": "lock pd refdiv fbdiv",
    }
    for kind, variants in (("pll", ("DW", "SC", "TCI")), ("pll2", ("DW", "INNO"))):
        for variant in variants:
            name = f"{kind}_{variant.lower()}"
            node = {"kind": kind, "pll_kind": variant, "source": "source", "freq": 96_000_000,
                    "regs": {role: f"ctrl.{name}_{role}" for role in pll_roles[variant].split()}}
            if kind == "pll2":
                node["output_config"] = {"1": {"freq": 48_000_000}}
            if variant == "INNO":
                node["output_config"]["0"] = {"group_id": "0"}
                node["output_config"]["1"]["group_id"] = "1"
                node["output_regs"] = {str(i): {role: f"ctrl.{name}_{i}_{role}"
                                                for role in ("postdiv1", "postdiv2")} for i in range(2)}
            nodes[name] = node
    covered = {node["kind"] for node in nodes.values()}
    kinds = registered(FAMILY, "from node.python.registry import PLUGIN_CONFIGS as plugins")
    if kinds != covered:
        raise ValueError(f"Register policy fixtures differ from the registry: {sorted(kinds ^ covered)}")
    result = render(executable, work, "register-policy-kinds",
                    {"nodes": nodes, "settings": {"class_regmodel": "fixture_ral"}})
    if result.returncode:
        raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
    tree = read_output(work / "register-policy-kinds")["node/base/tree.sv"]
    claims = {}
    for declaration in tree.split("context_h.declare_field(")[1:]:
        access, _, role, _ = (part.strip() for part in declaration.split(",", 3))
        claims.setdefault(access.partition("[")[0], set()).add(json.loads(role))
    for name, node in nodes.items():
        if not node.get("reg") and not node.get("regs"):
            if name in claims:
                raise ValueError(f"{name}: no-register device emitted a write claim")
            continue
        expected = set(node.get("regs", ("reg",)))
        for overrides in node.get("output_regs", {}).values():
            expected.update(overrides)
        if missing := expected - claims.get(name, set()):
            raise ValueError(f"{name}: no register policy emitted for {sorted(missing)}")


def check_configuration_profiles(executable: str, work: Path, uvm: Path | None) -> int:
    from yaml import safe_dump

    topology = {
        "osc": {"kind": "source"},
        "pick": {"kind": "mux2", "source": {"0": "osc", "1": "pll[1]"}},
        "sparse": {"kind": "mux", "source": {"2": "osc", "5": "pll[1]"}},
        "cut": {"kind": "div", "source": "pick"},
        "pll": {"kind": "pll2", "pll_kind": "INNO"},
        "sink": {"kind": "clk", "source": "cut"},
        "protected_sink": {"kind": "clk", "source": "pick"},
        "gate0": {"kind": "gate", "source": "osc", "reg": "ctrl.div[0:0]"},
        "gate_peer": {"kind": "gate", "source": "gate0", "reg": "ctrl.div[0]"},
        "inv0": {"kind": "inv", "source": "osc", "reg": "ctrl.select[0:0]"},
        "shared_inv": {"kind": "inv", "source": "osc", "reg": "ctrl.div[0]"},
        "shared_mux_a": {"kind": "mux", "source": {"0": "osc", "1": "pll[1]"}, "reg": "ctrl.select[3:2]"},
        "shared_mux_b": {"kind": "mux2", "source": {"0": "pll[1]", "1": "osc"}, "reg": "ctrl.select[3:2]"},
        "shared_mux_c": {"kind": "clockmux", "source": {"0": "osc", "1": "pll[1]"}, "reg": "ctrl.select[3:2]"},
        "point": {"kind": "cell", "source": "osc"},
        "dto_probe": {"kind": "div_dto", "source": "osc"},
        "enable_probe": {"kind": "clk_div_with_clken", "source": "osc", "output_aliases": {"pulse": "hclken"}},
        "duty_mux": {"kind": "mux", "source": {"2": "osc", "5": "dto_probe"}},
        "duty_tap": {"kind": "clock", "source": "duty_mux"},
        "enable_tap": {"kind": "clock", "source": "enable_probe[pulse]"},
        "excluded": {"kind": "clk", "exclude": True},
    }
    default = {
        "osc": {"freq": 24_000_000}, "pick": {"sel": 0}, "sparse": {"sel": 2}, "cut": {"ratio": 2},
        "pll": {"freq": 96_000_000, "output_config": {"1": {"freq": 48_000_000}}},
        "sink": {"freq": 12_000_000},
        "protected_sink": {"stable": True},
        "gate0": {"open": 0}, "inv0": {"inverted": False},
        "shared_mux_a": {"external_scan": "scan", "scan_sel": 1},
        "shared_mux_b": {"sel": 0}, "shared_mux_c": {"sel": 0},
        "dto_probe": {"ratio": 3}, "enable_probe": {"ratio": 2}, "duty_mux": {"sel": 5},
    }
    fast = {
        "osc": {"freq": 24_000_000}, "pick": {"sel": 1}, "sparse": {"sel": 5}, "cut": {"ratio": 4},
        "pll": {"freq": 192_000_000, "output_config": {"1": {"freq": 96_000_000}}},
        "dto_probe": {"ratio": 1}, "enable_probe": {"ratio": 2}, "duty_mux": {"sel": 2},
    }
    settings = {"direct_config": True, "class_regmodel": "fixture_ral"}
    data = {"nodes": topology, "configurations": {"": default, "fast": fast}, "settings": settings}
    name = "configuration-profiles"
    yaml_input = work / f"{name}.yaml"
    yaml_input.write_text(safe_dump(data, sort_keys=False), encoding="utf-8")
    run = render(executable, work, name, yaml_input)
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    output = work / name
    products = read_output(output)
    if "clk_tree_apply_config(" in products["node/base/tree.sv"] or ".freq =" in products["node/base/tree.sv"]:
        raise ValueError("The topology constructor must not implicitly apply a profile")
    constraints = products["node/base/tree.sv"].partition("constraint cst_shared_registers {")[2].partition("}")[0]
    for condition in (
        "(gate0._resolved_open ^ !gate0.REG_HIGH_MEANS_OPEN) == "
        "(gate_peer._resolved_open ^ !gate_peer.REG_HIGH_MEANS_OPEN)",
        "(gate0._resolved_open ^ !gate0.REG_HIGH_MEANS_OPEN) == "
        "(shared_inv.inverted ^ !shared_inv.REG_HIGH_MEANS_INVERTED)",
    ):
        if f"{condition};" not in constraints:
            raise ValueError(f"Missing shared register constraint: {condition}")
    declaration_sv = " ".join(products["node/base/tree.sv"].split())
    for mux in ("shared_mux_a", "shared_mux_b", "shared_mux_c"):
        if (f'clk_tree_config_context::MERGE, {mux}._resolved_sel, !{mux}.sampled_scan, "stable_readback");'
                not in declaration_sv):
            raise ValueError(f"{mux}: missing guarded shared write declaration")
    for lhs, rhs in (("a", "b"), ("a", "c"), ("b", "c")):
        first, second = f"shared_mux_{lhs}", f"shared_mux_{rhs}"
        if (f"((!{first}.sampled_scan) && (!{second}.sampled_scan)) -> "
                f"{first}._resolved_sel == {second}._resolved_sel;") not in constraints:
            raise ValueError(f"Missing guarded encoding equality for {first} and {second}")

    role_conflicts = (
        (topology | {"point": topology["point"] | {"reg": "ctrl.unused"}}, "UNDECLARED_REG_ROLE"),
        (topology | {"gate_peer": topology["gate_peer"] | {"reg": "ctrl.div[1:0]"}}, "重叠切片"),
        (topology | {"conflict_div": {"kind": "div", "source": "osc",
                                     "regs": {"rst": "ctrl.div[0]", "div": "ctrl.other"}}},
         "REG_ROLE_CONFLICT"),
    )
    for index, (nodes, diagnostic) in enumerate(role_conflicts):
        rejected = render(executable, work, f"bad-register-role-{index}", data | {"nodes": nodes})
        message = (rejected.stdout + rejected.stderr).decode(errors="replace")
        if not rejected.returncode or diagnostic not in message:
            raise ValueError(f"Register role case did not fail with {diagnostic}: {message}")
    functions = products["configurations.sv"]
    if ".low_power =" in functions:
        raise ValueError("Profiles must not assign the internal low_power preference")
    if any("expected_activity" in products[part] for part in ("node/base/tree.sv", "node/base/node_base.sv")):
        raise ValueError("Route activity override survived in generated SV")
    if ("max_sel" in products["node/plugin/mux.sv"] or "check_duty" in products["node/plugin/clk.sv"]
            or "max_sel" in functions or "check_duty" in functions):
        raise ValueError("Retired YAML duty or selector field survived in generated SV")
    expected = {
        "apply_config": ('tree.pll["1"].freq = 48000000;', "tree.pick.sel = 0;", "tree.cut.ratio = 2;",
                         "tree.sink.enabled = 1;", "tree.protected_sink.enabled = 1;",
                         "tree.protected_sink.stable = 1'b1;",
                         "tree.gate0.open = 0;", "tree.gate0.unfix_open = 1'b0;",
                         "tree.inv0._configured_inverted = 0;"),
        "apply_config_fast": ('tree.pll["1"].freq = 96000000;', "tree.pick.sel = 1;", "tree.cut.ratio = 4;",
                              "tree.sink.enabled = -1;", "tree.sink.freq = -1;",
                              "tree.protected_sink.stable = 1'b0;",
                              "tree.gate0.open = -1;", "tree.gate0.unfix_open = 1'b1;",
                              "tree.inv0._configured_inverted = -1;"),
    }
    for function, assignments in expected.items():
        body = functions.partition(f"void clk_tree_{function}(")[2].partition("endfunction")[0]
        if not all(assignment in body for assignment in assignments):
            raise ValueError(f"{function} did not emit its independent target and reset values")
        if not all(line.strip().startswith("tree.") and line.endswith(";") for line in body.splitlines()[1:]):
            raise ValueError(f"{function} must contain only assignments")
    binding_cases = (
        ("named", {"regs": {"reg": "ctrl.div[0]"}}, True),
        ("equal", {"reg": "ctrl.div[0:0]", "regs": {"reg": "ctrl.div[0]"}}, True),
        ("conflict", {"reg": "ctrl.div[0:0]", "regs": {"reg": "ctrl.div[1]"}}, False),
    )
    for label, binding, valid in binding_cases:
        name = f"gate-binding-{label}"
        candidate = data | {"nodes": topology | {"gate0": {"kind": "gate", "source": "osc"} | binding}}
        path = work / f"{name}.yaml"
        path.write_text(safe_dump(candidate, sort_keys=False), encoding="utf-8")
        run = render(executable, work, name, path)
        if valid:
            if run.returncode or read_output(work / name) != products:
                raise ValueError(f"{name} changed the generated binding")
        elif (not run.returncode or b"REG_BINDING_CONFLICT" not in run.stdout + run.stderr
              or (work / name / "node/base/tree.sv").exists()):
            raise ValueError(f"{name} did not reject different default bindings before generation")
    annotated = data | {"nodes": topology | {
        "osc": topology["osc"] | {"freq": "ignored legacy field"},
        "cut": topology["cut"] | {"ratio": [3]},
        "pll": topology["pll"] | {"output_config": {"1": {"freq": "ignored legacy output field"}}},
        "point": topology["point"] | {"cell_kind": "ignored display metadata"},
    }}
    run = render(executable, work, "legacy-scenario-fields", annotated)
    if run.returncode or products != read_output(work / "legacy-scenario-fields"):
        raise ValueError("Legacy runtime values in nodes must not affect generation")
    named = render(executable, work, "named-configuration", data | {"configurations": {"fast": fast}})
    if named.returncode or "clk_tree_apply_config(" in read_output(work / "named-configuration")["configurations.sv"]:
        raise ValueError("A named-only input must not emit an implicit default configuration")

    if uvm is not None:
        imports = work / "configuration_imports.sv"
        imports.write_text(PROBE_RAL, encoding="ascii")
        probe = work / "configuration_smoke.sv"
        probe.write_text("""module configuration_smoke;
    clk_tree_tree tree;
    initial begin
        tree = new();
        clk_tree_apply_config(tree);
        if (tree.cut.ratio != 2 || tree.sink.enabled != 1) $fatal(1, "default");
        tree.low_power();
        if (!tree.sink.low_power || !tree.protected_sink.is_stability_anchor()
                || tree.protected_sink.enabled != 1) $fatal(1, "low power and stable anchor");
        tree.dto_probe._resolved_ratio = tree.dto_probe.ratio;
        tree.duty_mux._resolved_sel = tree.duty_mux.sel;
        tree.duty_mux.post_randomize();
        if (!tree.sink.supports_duty_observation() || tree.duty_tap.supports_duty_observation()
                || tree.enable_tap.supports_duty_observation()) $fatal(1, "duty waveform");
        tree.duty_mux._resolved_sel = 2;
        tree.duty_mux.post_randomize();
        if (!tree.duty_tap.supports_duty_observation()) $fatal(1, "selected oscillator waveform");
        clk_tree_apply_config_fast(tree);
        if (tree.cut.ratio != 4 || tree.sink.enabled != -1 || tree.sink.freq != -1) $fatal(1, "fast");
        tree.dto_probe._resolved_ratio = tree.dto_probe.ratio;
        tree.duty_mux._resolved_sel = 5;
        tree.duty_mux.post_randomize();
        if (!tree.duty_tap.supports_duty_observation()) $fatal(1, "DTO bypass waveform");
        clk_tree_apply_config(tree);
        if (tree.cut.ratio != 2 || !tree.sink.low_power) $fatal(1, "switch back");
    end
endmodule
""", encoding="ascii")
        for name in ("all.f", "config.f"):
            entries = filelist(products, name)
            if entries.index("configurations.sv") <= entries.index("node/base/tree.sv"):
                raise ValueError(f"{name}: configuration functions must follow the tree declaration")
            elaborate(output, uvm, probe, ("configuration_smoke",), imports, filelist_name=name)
        elaborate(output, uvm, ROOT / "tools/clock_tree_shared_write_probe.sv",
                  ("clock_tree_shared_write_probe",), imports, filelist_name="config.f")

        probe.write_text("""module measurement_calls;
    task automatic call_measure(clk_tree_kit_sequencer kit, clk_tree_tree tree);
        kit.check_measure();
        kit.test_measure();
        kit.check_measure(.tree(tree), .check_freq(0), .check_duty(0));
        kit.test_measure(.tree(tree), .check_freq(0), .check_duty(1));
    endtask
endmodule
""", encoding="ascii")
        elaborate(output, uvm, probe, ("measurement_calls",), imports, filelist_name="all.f")
        probe.write_text("""module legacy_measurement_calls;
    task automatic call_measure(clk_tree_kit_sequencer kit, clk_tree_tree tree);
        kit.check_measure(.check_observation(1));
        kit.test_measure(tree, 1, 0, 1);
    endtask
endmodule
""", encoding="ascii")
        try:
            elaborate(output, uvm, probe, ("legacy_measurement_calls",), imports, filelist_name="all.f")
        except ValueError as exc:
            diagnostic = str(exc)
            if "check_observation" not in diagnostic or "too many arguments" not in diagnostic:
                raise
        else:
            raise ValueError("Legacy measurement calls must reject the removed argument")

    invalid = (
        ("bad-name", fast, "CONFIG_SUFFIX"),
        ("fast", fast | {"absent": {"freq": 1}}, "CONFIG_NODE"),
        ("fast", fast | {"excluded": {"enabled": 0}}, "CONFIG_NODE"),
        ("fast", fast | {"sink": {"frq": 4}}, "'frq'"),
        ("fast", fast | {"sink": {"source": "osc"}}, "'source'"),
        ("fast", fast | {"osc": {"freq": "24000000"}}, "valid integer"),
        ("fast", fast | {"pll": {"freq": 1, "output_config": {"absent": {"freq": 1}}}}, "CONFIG_OUTPUT"),
        ("fast", fast | {"cut": {}}, "'ratio'"),
        ("fast", fast | {"sparse": {"sel": 3}}, "MUX_SEL_MISSING"),
    )
    for index, (suffix, patch, diagnostic) in enumerate(invalid):
        candidate = data | {"configurations": {"": default, suffix: patch}}
        name = f"bad-configuration-profile-{index}"
        run = render(executable, work, name, candidate)
        message = (run.stdout + run.stderr).decode(errors="replace")
        if run.returncode == 0 or diagnostic not in message or (work / name / "configurations.sv").exists():
            raise ValueError(f"Invalid profile {suffix!r} was not rejected for {diagnostic!r}: {message}")
    retired = [
        data | {"nodes": topology | {"sink": topology["sink"] | {"expected_activity": "static"}}},
        data | {"nodes": topology | {"sink": topology["sink"] | {"check_duty": False}}},
        data | {"nodes": topology | {"sink": topology["sink"] | {"low_power": False}}},
        data | {"nodes": topology | {"sparse": topology["sparse"] | {"max_sel": 5}}},
        data | {"nodes": topology | {"pll": topology["pll"] |
                {"output_config": {"1": {"expected_activity": "auto"}}}}},
        data | {"nodes": topology | {"pll": topology["pll"] |
                {"output_config": {"1": {"check_duty": False}}}}},
        data | {"configurations": {"": default | {"pll": default["pll"] |
                {"output_config": {"1": {"expected_activity": "toggling"}}}}}},
        data | {"configurations": {"": default | {"pll": default["pll"] |
                {"output_config": {"1": {"max_sel": 5}}}}}},
    ]
    legacy_values = {
        "sink": {"expected_activity": "auto", "unfix_enabled": True, "unfix_freq": False,
                 "check_duty": False, "low_power": True},
        "gate0": {"fix_open": True, "fix_close": True, "unfix_open": True},
        "inv0": {"fix_inverted": True},
        "pick": {"unfix_sel": True},
        "sparse": {"max_sel": 5},
        "cut": {"unfix_ratio": True},
    }
    for node, fields in legacy_values.items():
        for field, value in fields.items():
            retired.append(data | {"configurations": {"": default |
                           {node: default[node] | {field: value}}}})
    for index, candidate in enumerate(retired):
        name = f"retired-yaml-option-{index}"
        path = work / f"{name}.yaml"
        path.write_text(safe_dump(candidate, sort_keys=False), encoding="utf-8")
        run = render(executable, work, name, path)
        if run.returncode == 0 or b"RETIRED_CONFIG_FIELD" not in run.stdout + run.stderr:
            raise ValueError(f"{name} did not reject a retired YAML option: {run.stderr!r}")
    shared_nodes = {
        "shared_out": {"kind": "clk_div_with_clken", "source": "osc"},
        "first": {"kind": "div", "source": "osc", "regs": {"div": "ctrl.div[3:0]", "rst": "ctrl.rst_a"}},
        "second": {"kind": "div_n", "source": "osc", "regs": {"div": "ctrl.div[3:0]", "rst": "ctrl.rst_b"}},
    }
    common = {"shared_out": {"ratio": 2}, "first": {"ratio": 2}, "second": {"ratio": 2}}
    shared = {"nodes": {"osc": topology["osc"]} | shared_nodes,
              "settings": {"class_regmodel": "regmodel_t"},
              "configurations": {"": {"osc": default["osc"]} | common}}
    run = render(executable, work, "ordered-dividers", shared)
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    tree = read_output(work / "ordered-dividers")["node/base/tree.sv"]
    if "(first._resolved_ratio - 1) == (second._resolved_ratio - 1);" not in tree:
        raise ValueError("Independent ordered dividers lost their shared encoding constraint")
    conflicts = (
        ({"shared_out": {"ratio": 2, "output_config": {"hclken": {"ratio": 4}}}}, "SHARED_DIV_TARGET"),
        ({"second": {"ratio": 4}}, "SHARED_REG_TARGET"),
    )
    for index, (patch, diagnostic) in enumerate(conflicts):
        name = f"bad-shared-target-{index}"
        candidate = {"nodes": topology | shared_nodes, "settings": {"class_regmodel": "regmodel_t"},
                     "configurations": {"": default | common, "fast": fast | common | patch}}
        run = render(executable, work, name, candidate)
        if not run.returncode or diagnostic.encode() not in run.stdout + run.stderr:
            raise ValueError(f"Conflicting named profile was not rejected with {diagnostic}")
    return (len(role_conflicts) + len(invalid) + len(conflicts) + len(retired)
            + sum(not valid for _, _, valid in binding_cases))


def staged_clock_tree() -> bool:
    def paths(*args: str) -> set[str]:
        raw = subprocess.check_output(["git", *args, "-z"], cwd=ROOT)
        return {path for path in raw.decode("utf-8").split("\0")
                if (path.startswith(FAMILY + "/") and not path.endswith(".md"))
                or path == "tools/check_clock_tree_generation.py"}

    staged = paths("diff", "--cached", "--name-only")
    if staged and (unstaged := paths("diff", "--name-only") | paths("ls-files", "--others", "--exclude-standard")):
        raise ValueError(f"Clock-tree checks must use staged sources: {', '.join(sorted(unstaged))}")
    return bool(staged)


def basic_toolchain() -> Path:
    local = ROOT / ".codex/toolchain.local.json"
    config = json.loads(local.read_text(encoding="utf-8")) if local.is_file() else {}
    slang_path = os.environ.get("CLOCK_TREE_PYSLANG_PATH") or config.get("clock_tree_pyslang_path")
    if slang_path:
        sys.path.insert(0, str(Path(slang_path).resolve()))
    uvm = os.environ.get("CLOCK_TREE_UVM_SRC") or config.get("clock_tree_uvm_src")
    if not uvm or not (Path(uvm) / "uvm_pkg.sv").is_file():
        raise ValueError("Set CLOCK_TREE_UVM_SRC or clock_tree_uvm_src in .codex/toolchain.local.json")
    return Path(uvm).resolve()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--basic", action="store_true", help="generate and elaborate small fixtures; no simulation")
    parser.add_argument("--staged", action="store_true", help="only run when clock-tree changes are staged")
    args = parser.parse_args()
    if args.staged and not staged_clock_tree():
        return
    executable = renderer()
    workspace = ROOT / ".agent-tmp"
    workspace.mkdir(exist_ok=True)
    if args.basic:
        with tempfile.TemporaryDirectory(prefix="clock-tree-basic-", dir=workspace) as directory:
            work = Path(directory)
            uvm = basic_toolchain()
            rejected = check_output_contract(executable, work, basic_uvm=uvm)
            rejected += check_extended_kinds(executable, work, uvm)
            rejected += check_configuration_profiles(executable, work, uvm)
            check_register_policy_coverage(executable, work)
        print(json.dumps({"passed": True, "profile": "basic", "sv_elaborated": True,
                          "fixtures": 5, "rejected_controls": rejected}))
        return
    results = {}
    with (tempfile.TemporaryDirectory(prefix="clock-tree-generation-", dir=workspace) as directory,
          ThreadPoolExecutor(max_workers=2) as workers):
        work = Path(directory)
        outputs_work = work / "output-checks"
        outputs_work.mkdir()
        outputs_check = workers.submit(check_output_contract, executable, outputs_work)
        for suffix, implementation in (("yaml", "sc"), ("json", "tci")):
            name = f"example-{suffix}"
            run = render(executable, work, name, ROOT / FAMILY / f"example.{suffix}")
            if run.returncode:
                raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
            products = read_output(work / name)
            tree = products["node/base/tree.sv"]
            if f"pll#(clk_tree_pll_{implementation})::type_id::create(" not in tree or '.kind = "pll";' not in tree:
                raise ValueError(f"{name} did not route a public PLL kind to {implementation}")
            dw = products["node/plugin/pll_dw.sv"]
            for setting in ("FBDIV_MAX = 1023", "P_MAX = 7", "VCO_MIN_HZ = 0", "VCO_MAX_HZ = 0"):
                if setting not in dw:
                    raise ValueError(f"{name} missing default DW setting: {setting}")
        for name, enabled in (("normal", False), ("direct_config", True)):
            data = {
                "settings": {"class_regmodel": "regmodel_t", "direct_config": enabled},
                "nodes": {"root": {"kind": "source", "freq": 24000000},
                          "sink": {"kind": "clk", "source": "root", "path": "dut.clk",
                                   "freq": 12_000_000},
                          "outputs_probe": {"kind": "pll2", "pll_kind": "INNO",
                                            "freq": 12_000_000, "output_config": {"1": {"freq": 6_000_000}}}},
            }
            run = render(executable, work, name, data)
            if run.returncode:
                raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
            results[name] = read_output(work / name)
            tree = results[name]["node/base/tree.sv"]
            for assignment in ("root.freq = 24000000;", 'outputs_probe["1"].freq = 6000000;', 'sink.enabled = 1;'):
                if assignment not in results[name]["configurations.sv"]:
                    raise ValueError(f"{name} did not generate {assignment}")
            if any("frequence" in content for file, content in results[name].items()
                   if file.endswith(".sv")):
                raise ValueError(f"{name} generated a retired SV frequency identifier")
        fields_work = work / "node-field-checks"
        fields_work.mkdir()
        fields_check = workers.submit(check_node_fields, executable, fields_work, data, results["direct_config"])
        rejected_external = check_external_graph(executable, work)
        check_optional_load(executable, work)
        check_divider_width(executable, work)
        rejected_graph = check_graph(executable, work)
        rejected_routing = check_pll_and_routing(executable, work)
        rejected_controls = check_external_controls(executable, work)
        rejected_outputs = outputs_check.result()
        uvm = os.environ.get("CLOCK_TREE_UVM_SRC")
        rejected_kinds = check_extended_kinds(executable, work, Path(uvm).resolve() if uvm else None)
        rejected_profiles = check_configuration_profiles(executable, work, Path(uvm).resolve() if uvm else None)
        check_register_policy_coverage(executable, work)
        rejected_node_fields = fields_check.result()
        probe_output = os.environ.get("CLOCK_TREE_PROBE_OUTPUT")
        if probe_output:
            destination = Path(probe_output)
            shutil.copytree(work / "pll-routing", destination)
            (destination / "fixture_ral.sv").write_text(PROBE_RAL, encoding="ascii")
        shared_output = os.environ.get("CLOCK_TREE_SHARED_WRITE_PROBE_OUTPUT")
        if shared_output:
            destination = Path(shared_output)
            shutil.copytree(work / "configuration-profiles", destination)
            (destination / "fixture_ral.sv").write_text(PROBE_RAL, encoding="ascii")
    disabled, enabled = results["normal"], results["direct_config"]
    compare(disabled, enabled)
    print(json.dumps({"passed": True, "family": FAMILY,
                      "sv_elaborated": bool(os.environ.get("CLOCK_TREE_UVM_SRC")),
                      "profiles": {name: len(products) for name, products in results.items()},
                      "rejected_controls": check_controls(disabled, enabled) + rejected_node_fields
                      + rejected_external + rejected_graph + rejected_routing + rejected_controls + rejected_outputs
                      + rejected_kinds + rejected_profiles}))


if __name__ == "__main__":
    main()
