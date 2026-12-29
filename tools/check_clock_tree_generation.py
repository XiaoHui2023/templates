"""Verify that the optional config entry leaves the full clock tree unchanged."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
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


def elaborate_routing(work: Path, uvm: Path) -> None:
    ral = work / "fixture_ral.sv"
    ral.write_text(PROBE_RAL, encoding="ascii")
    elaborate(work / "pll-routing", uvm, "clock_tree_plugins_probe",
              ("clock_tree_plugins_probe", "clock_tree_register_probe"), ral)


def elaborate(output: Path, uvm: Path, probe: str, tops: tuple[str, ...], *sources: Path) -> None:
    from pyslang import DiagnosticEngine
    from pyslang.driver import Driver

    command = ["slang", "--single-unit", "--allow-use-before-declare",
               *(arg for top in tops for arg in ("--top", top)),
               "--timescale", "1ns/1ps", "-DUVM_NO_DPI", f'-I"{uvm.as_posix()}"',
               f'"{(uvm / "uvm_pkg.sv").as_posix()}"',
               *(f'"{source.as_posix()}"' for source in sources),
               "-F", f'"{(output / "config.f").as_posix()}"',
               f'"{(ROOT / f"tools/{probe}.sv").as_posix()}"']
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
    resolve = tree.partition("function bit resolve_configuration();")[2].partition("endfunction")[0]
    if (not 0 <= build.find("narrow.f_div.width = 3;") < build.find(".post_register_bind();")
            < build.find("resolve_configuration()")
            or not 0 <= resolve.find(".sample_external_controls(") < resolve.find("randomize()")):
        raise ValueError("divider bind hook must run between register binding and solving")


def check_pll_and_routing(executable: str, work: Path) -> int:
    selector = {"kind": "clk_mux_3to3", "source": {"0": "a", "1": "b", "2": "c"},
                "sel": 36, "out_paths": {"out0": "dut.a", "out1": "dut.b", "out2": "dut.c"}}
    dual = {"kind": "pll2", "pll_kind": "INNO", "source": "a", "outputs": ["left", "right"],
            "output_config": {"left": {"freq": 480_000_000}, "right": {"freq": 240_000_000}}}
    nodes = {key: {"kind": "source", "freq": rate}
             for key, rate in zip("abc", (24_000_000, 30_000_000, 48_000_000))}
    nodes.update({
        "pick": selector,
        "fixed_div": {"kind": "eth_div", "source": "pick[out1]", "ratio": 20},
        "scan_div": {"kind": "eth_div", "source": "pick[out2]", "scan_mode": True},
        "prog_div": {"kind": "eth_div", "source": "a", "regs": {"div": "ctrl.div[5:0]"}},
        "prog_pick": (selector | {"reg": "ctrl.select[5:0]", "unfix_sel": True, "out_paths": {}}),
        "single": {"kind": "pll", "pll_kind": "DW", "freq": 96_000_000},
        "sc": {"kind": "pll", "pll_kind": "SC", "freq": 96_000_000},
        "tci": {"kind": "pll", "pll_kind": "TCI", "freq": 96_000_000},
        "dual": dual | {"out_paths": {"left": "dut.inno_left", "right": "dut.inno_right"}},
        "dw_dual": dual | {"pll_kind": "DW", "out_paths": {"left": "dut.left", "right": "dut.right"}},
        "watch": {"kind": "clk", "source": "dual[right]"},
    })
    dw_profile = {"vco_min_hz": 1_200_000_000, "vco_max_hz": 3_200_000_000, "freq_tolerance": 0.02,
                  "fbdiv_max": 200, "p_max": 3}
    data = {"settings": {"strict_kinds": True, "direct_config": True, "class_regmodel": "fixture_ral",
                         "plugin": {"pll_dw": dw_profile}},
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
        'single.kind = "pll";', 'pll_dw single;', 'pll_sc sc;', 'pll_tci tci;',
        'pll_inno dual[string];', 'pll_dw dw_dual[string];',
        'dual["left"].freq = 480000000;', 'dual["right"].freq = 240000000;',
        'watch.set_source("", dual["right"]);',
        'fixed_div.set_source("", pick["out1"]);', 'scan_div.set_source("", pick["out2"]);',
        'scan_div.scan_mode = 1\'b1;', 'fixed_div.ratio = 20;',
        'pick["out2"].set_output_peer("out0", pick["out0"]);',
        'prog_pick["out0"].f_reg.field = regmodel.ctrl.select;',
        'prog_div.f_div.width = 6;',
        'if (prog_div.f_div.effective_width() == 0)',
    ):
        if expected not in tree:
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
    paired = dual | {"outputs": ["right", "left"], "regs": common, "output_config": groups,
                     "output_regs": {"left": left, "right": right}}
    run = render(executable, work, "inno-pair", data | {"nodes": nodes | {"dual": paired}})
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
        ("single", {"outputs": ["o"]}, "one default"),
        ("dual", {"outputs": ["left"]}, "exactly two"),
        ("dual", {"pll_kind": ["INNO"]}, "pll_kind"),
        ("dw_dual", {"out_paths": {"wrong": "dut.clock"}}, "declared"),
        ("dw_dual", {"out_paths": {"left": "dut.same", "right": "dut.same"}}, "DUP_PLL_OUT_PATH"),
        ("dual", {"out_paths": {"left": "dut.same", "right": "dut.same"}}, "DUP_PLL_OUT_PATH"),
        ("watch", {"source": "dual"}, "'left'"),
        ("pick", {"source": {"1": "b", "2": "c"}}, "'source' keys"),
        ("pick", {"sel": 64}, "equal to 63"),
        ("pick", {"sel": None}, "provide fixed"),
        ("pick", {"output_config": {"out0": {"sel": 1}}}, "per-output"),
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
    for strict in (False, True):
        for kind in retired:
            candidate = {"settings": {"strict_kinds": strict},
                         "nodes": {"retired": {"kind": kind, "freq": 96_000_000}}}
            run = render(executable, work, f"retired-pll-{strict}-{kind}", candidate)
            if not run.returncode or b"internal" not in run.stdout + run.stderr:
                message = (run.stdout + run.stderr).decode(errors="replace")
                raise ValueError(f"expected internal PLL rejection for {kind} (strict={strict}): {message}")
    alias_rejections = ({"pll_dw": "pll"}, {"vendor": "pll_inno"})
    for index, aliases in enumerate(alias_rejections):
        candidate = data | {"settings": data["settings"] | {"kind_aliases": aliases}}
        run = render(executable, work, f"retired-pll-alias-{index}", candidate)
        if not run.returncode or b"kind_aliases" not in run.stdout + run.stderr:
            raise ValueError(f"accepted internal PLL alias {aliases}")
    bad_profiles = (dw_profile | {"vco_min_hz": 3_300_000_000},
                    {key: value for key, value in dw_profile.items() if key != "vco_max_hz"})
    for index, profile in enumerate(bad_profiles):
        candidate = data | {"settings": data["settings"] | {"plugin": {"pll_dw": profile}}}
        run = render(executable, work, f"dw-invalid-profile-{index}", candidate)
        if not run.returncode or b"VCO" not in run.stdout + run.stderr:
            raise ValueError("invalid DW VCO settings were not rejected")
    candidate = data | {"settings": data["settings"] | {"plugin": {"pll_dw": dw_profile | {"p_max": 8}}}}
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
        if (not duplicate and run.returncode) or (
                duplicate and (not run.returncode or "CONTROL_OWNER_CONFLICT" not in message)):
            raise ValueError(f"incorrect DW ownership decision: {message}")
    return len(rejected) + len(rejected_dw) + 2 * len(retired) + len(alias_rejections) + len(bad_profiles) + 3


def check_external_controls(executable: str, work: Path) -> int:
    data = {"settings": {"direct_config": True}, "nodes": {
        "root": {"kind": "source", "freq": 24_000_000},
        "alternate": {"kind": "source", "freq": 12_000_000},
        "route": {"kind": "clk_mux_3to3", "source": {
            "0": "root", "1": "alternate", "2": "root"},
            "output_aliases": {"0": "out0", "1": "out1", "2": "out2"},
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
                  "outputs": ["clkoutp", "clkoutr"], "freq": 480_000_000,
                  "output_config": {"clkoutr": {"freq": 240_000_000}},
                  "output_aliases": {"p": "clkoutp", "r": "clkoutr"}},
        "synth_sink": {"kind": "clk", "source": "synth[r]"},
    }}
    run = render(executable, work, "external-controls", data)
    if run.returncode:
        raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
    tree = read_output(work / "external-controls")["node/base/tree.sv"]
    for witness in (
        'mux_scan.set_source("1", route["out2"]);',
        'route["out0"].external_sel = "packed_selector";',
        'mux_scan.external_scan = "scan";',
        'polarity.external_sel = "effective_polarity";',
        'peripheral.external_ratio = "div_code";',
        'enable_sink.set_source("", with_enable["hclken"]);',
        'synth_sink.set_source("", synth["clkoutr"]);',
    ):
        if witness not in tree:
            raise ValueError(f"外部控制生成缺少 {witness}")
    rejected = (
        ("route", {"output_aliases": {"0": "unknown"}}, "output_aliases"),
        ("route", {"output_aliases": {"out2": "out2"}}, "output_aliases"),
        ("route", {"sel": 0}, "cannot be combined"),
        ("mux_scan", {"scan_sel": 2}, "has no selectable source"),
        ("polarity", {"external_sel": "signal[0]"}, "external_sel"),
        ("peripheral", {"ratio": 2}, "be combined with fixed"),
        ("peripheral", {"scan_mode": True}, "'scan_mode'"),
    )
    for index, (name, patch, diagnostic) in enumerate(rejected):
        nodes = data["nodes"].copy()
        nodes[name] = nodes[name] | patch
        run = render(executable, work, f"external-invalid-{index}", {"nodes": nodes})
        message = (run.stdout + run.stderr).decode(errors="replace")
        if run.returncode == 0 or diagnostic not in message:
            raise ValueError(f"{name}: expected {diagnostic!r}, got {message}")
    if uvm_dir := os.environ.get("CLOCK_TREE_UVM_SRC"):
        probe = "clock_tree_external_controls_probe"
        ral = work / "fixture_ral.sv"
        ral.write_text(PROBE_RAL, encoding="ascii")
        elaborate(work / "external-controls", Path(uvm_dir).resolve(), probe, (probe,), ral)
    return len(rejected)


def main() -> None:
    executable = renderer()
    workspace = ROOT / ".agent-tmp"
    workspace.mkdir(exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix="clock-tree-generation-", dir=workspace) as directory:
        work = Path(directory)
        for suffix, implementation in (("yaml", "sc"), ("json", "tci")):
            name = f"example-{suffix}"
            run = render(executable, work, name, ROOT / FAMILY / f"example.{suffix}")
            if run.returncode:
                raise ValueError((run.stdout + run.stderr).decode(errors="replace"))
            products = read_output(work / name)
            tree = products["node/base/tree.sv"]
            if f"pll_{implementation}::type_id::create(" not in tree or '.kind = "pll";' not in tree:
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
        rejected_routing = check_pll_and_routing(executable, work)
        rejected_controls = check_external_controls(executable, work)
        probe_output = os.environ.get("CLOCK_TREE_PROBE_OUTPUT")
        if probe_output:
            destination = Path(probe_output)
            shutil.copytree(work / "pll-routing", destination)
            (destination / "fixture_ral.sv").write_text(PROBE_RAL, encoding="ascii")
    disabled, enabled = results["normal"], results["direct_config"]
    compare(disabled, enabled)
    print(json.dumps({"passed": True, "family": FAMILY,
                      "sv_elaborated": bool(os.environ.get("CLOCK_TREE_UVM_SRC")),
                      "profiles": {name: len(products) for name, products in results.items()},
                      "rejected_controls": check_controls(disabled, enabled) + rejected_node_fields
                      + rejected_external + rejected_graph + rejected_routing + rejected_controls}))


if __name__ == "__main__":
    main()
