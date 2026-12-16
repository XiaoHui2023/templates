from __future__ import annotations

import json
import tempfile
import hashlib
from dataclasses import asdict, dataclass
from itertools import chain
from pathlib import Path
from time import monotonic

from diagnostics import reg_location
from load.regmodel import RegModelIndex, reg_bound_max
from load.tools import consolver_path, run_consolver_solve
from model.arithmetic import freq_tolerance_bounds
from node.errors import graph_context, node_context
from registers.patches import FieldPatch, bind_extra_regs, visible_patches

from .freq_graph import Port, output_ports, parse_port_ref, required_frequencies
from .nodes import Tree
from .smt import act as _act, bit_window, freq as _freq, safe_name, symbol
from .solve_model import SolveModel


@dataclass(frozen=True)
class NamedConstraint:
    """一个断言及其配置来源。"""

    name: str
    expr: str
    node: str = ""
    rule: str = ""
    paths: tuple[str, ...] = ()


def solve_tree_with_consolver(
    tree: Tree,
    *,
    period_tolerance: float,
    timeout_ms: int | None = None,
    debug_smt_path: Path | None = None,
    reg_index: RegModelIndex | None = None,
    extra_patches: tuple[FieldPatch, ...] | None = None,
    plugin_settings=None,
) -> SolveModel:
    """求解插件生成的频率图，并在失败时保存可复现诊断。"""
    options = dict(
        period_tolerance=period_tolerance,
        reg_index=reg_index,
        extra_patches=extra_patches,
        plugin_settings=plugin_settings,
    )
    started = monotonic()
    builder = _SmtBuilder(tree, **options)
    data, model = _solve_once(builder, debug_smt_path, timeout_ms)
    if data["status"] != "unknown" and any(
        node.needs_rate_refinement(tree, model, period_tolerance)
        for node in tree.nodes.values()
    ):
        remaining = None if timeout_ms is None else timeout_ms - int((monotonic() - started) * 1000)
        if remaining is not None and remaining <= 0:
            data, model = {"status": "unknown", "reason": "rate refinement deadline exhausted"}, None
        else:
            builder = _SmtBuilder(tree, refine_rates=True, **options)
            data, model = _solve_once(builder, debug_smt_path, remaining)
    if model is not None:
        return model

    from report.constraints import diagnose_constraints

    path = builder.failure_path(debug_smt_path)
    report = diagnose_constraints(builder, data, timeout_ms=timeout_ms)
    builder.write_debug(path, report)
    raise RuntimeError(report["message"] + f"\nSMT: {path}\n映射: {path.with_suffix('.json')}")


def _solve_once(builder, debug_smt_path: Path | None, timeout_ms: int | None) -> tuple[dict, SolveModel | None]:
    smt2 = builder.render()
    if debug_smt_path is not None:
        builder.write_debug(debug_smt_path)
    try:
        raw = run_consolver_solve(smt2, timeout_ms=timeout_ms)
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("status") not in {
            "sat",
            "unsat",
            "unknown",
        }:
            raise ValueError(f"invalid solver result: {data!r}")
    except (RuntimeError, OSError, ValueError) as exc:
        path = builder.failure_path(debug_smt_path)
        builder.write_debug(path, {"status": "tool_error", "error": str(exc)})
        raise RuntimeError(
            f"[solve/tool_error] {exc}\n{graph_context(builder.tree)}\nSMT: {path}\n映射: {path.with_suffix('.json')}"
        ) from exc
    if data["status"] != "sat":
        return data, None
    raw_model = data.get("model")
    try:
        if not isinstance(raw_model, dict):
            raise ValueError("consolver 输出缺少 model 对象")
        return data, builder.to_solve_model(raw_model)
    except (TypeError, ValueError, RuntimeError) as exc:
        path = builder.failure_path(debug_smt_path)
        builder.write_debug(
            path, {"status": "model_error", "error": str(exc), "solver": data}
        )
        raise RuntimeError(
            f"[solve/model_error] {exc}\n{graph_context(builder.tree)}\nSMT: {path}"
        ) from exc


def build_tree_smt2(
    tree: Tree,
    *,
    period_tolerance: float,
    reg_index: RegModelIndex | None = None,
    plugin_settings=None,
) -> str:
    """生成与正式求解相同的 SMT-LIB 输入。"""
    return _SmtBuilder(
        tree,
        period_tolerance=period_tolerance,
        reg_index=reg_index,
        plugin_settings=plugin_settings,
    ).render()


class _SmtBuilder:
    """调度插件并管理公共符号、来源映射与共享字段。"""

    def __init__(
        self,
        tree: Tree,
        *,
        period_tolerance: float,
        reg_index: RegModelIndex | None,
        extra_patches: tuple[FieldPatch, ...] | None = None,
        plugin_settings=None,
        refine_rates: bool = False,
    ) -> None:
        """绑定图、容差及可选寄存器索引。"""
        self.tree = tree
        self.refine_rates = refine_rates
        self.required_freqs = required_frequencies(tree)
        self.tol_lo, self.tol_hi, self.tol_den = freq_tolerance_bounds(period_tolerance)
        self.reg_index = reg_index
        if plugin_settings is None and reg_index is not None:
            from node.registry import default_plugin_settings

            plugin_settings = default_plugin_settings(period_tolerance=period_tolerance)
        self.settings = plugin_settings
        if extra_patches is None:
            extra_patches = bind_extra_regs(reg_index, tree.extra_regs) if reg_index is not None else ()
        self.extra_patches = extra_patches
        self.constraints: list[NamedConstraint] = []
        self.decls: dict[str, str] = {}
        self.symbol_nodes: dict[str, set[str]] = {}
        self.controls: list[dict[str, object]] = []
        self.controls_by_symbol: dict[str, list[dict[str, object]]] = {}
        self.shared_symbols: set[str] = set()
        self.extra_constraints: list[tuple[dict[str, object], str, int]] = []
        self.consumers: dict[Port, list[tuple[str, str]]] = {}
        for name, node in tree.nodes.items():
            for key, raw in node.input_refs().items():
                port = parse_port_ref(raw, ctx=f"nodes[{name!r}].source")
                self.consumers.setdefault(port, []).append((name, key))
        self.current_node = ""
        self._build()

    def render(self, constraints=None) -> str:
        """渲染全部或诊断子集断言，保持声明一致。"""
        selected = self.constraints if constraints is None else constraints
        lines = ["(set-logic ALL)", "(set-option :produce-models true)"]
        lines.extend(
            f"(declare-const {name} {typ})" for name, typ in sorted(self.decls.items())
        )
        lines.extend(
            f"(assert (! {item.expr} :named {item.name}))" for item in selected
        )
        return "\n".join([*lines, "(check-sat)", "(get-model)", ""])

    def failure_path(self, configured: Path | None) -> Path:
        """未配置调试路径时保留独立临时目录。"""
        return (
            configured
            or Path(tempfile.mkdtemp(prefix="pll_mini_debug_")) / "problem.smt2"
        )

    def write_debug(self, path: Path, result=None) -> None:
        """保存完整 SMT、节点配置、约束来源和求解结果。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.render(), encoding="utf-8")
        data = {
            "schema": 1,
            "nodes": {
                name: node.model_dump(mode="json")
                for name, node in self.tree.nodes.items()
            },
            "constraints": [asdict(item) for item in self.constraints],
            "controls": self.controls,
            "symbol_nodes": {
                key: sorted(value) for key, value in self.symbol_nodes.items()
            },
            "result": result,
            "replay": [str(consolver_path()), "solve", str(path), "--format", "json"],
            "smt_sha256": hashlib.sha256(self.render().encode("utf-8")).hexdigest(),
        }
        path.with_suffix(".json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def to_solve_model(self, raw: dict[str, object]) -> SolveModel:
        """解码公共变量，并由插件读取自有变量。"""
        model = SolveModel(active={}, port_freq={}, refined_rates=self.refine_rates)
        for name, typ in self.decls.items():
            expected = {"Bool": bool, "Int": int}.get(typ)
            if name in raw and expected is not None and type(raw[name]) is not expected:
                raise ValueError(
                    f"nodes={sorted(self.symbol_nodes.get(name, self.tree.nodes))!r}: "
                    f"missing/invalid {typ} variable {name}={raw.get(name)!r}"
                )
        for name, node in self.tree.nodes.items():
            active = raw.get(_act(name))
            if type(active) is not bool:
                raise ValueError(
                    f"nodes[{name!r}]: missing/invalid {_act(name)}={active!r}"
                )
            model.active[name] = active
            for port in output_ports(self.tree, name):
                value = raw.get(_freq(port))
                if type(value) is not int or value < 0:
                    raise ValueError(
                        f"nodes[{name!r}]: missing/invalid {_freq(port)}={value!r}"
                    )
                model.port_freq[port] = value
            with node_context(node, "decode"):
                node.read_solution(self, raw, model)
        return model

    def _build(self) -> None:
        if self.reg_index is not None:
            self._collect_controls()
        for name in self.tree.nodes:
            self.current_node = name
            with node_context(self.tree.nodes[name], "constraints"):
                self._declare(_act(name), "Bool")
                for port in output_ports(self.tree, name):
                    self._declare(_freq(port), "Int")
        for name, node in self.tree.nodes.items():
            self.current_node = name
            with node_context(node, "constraints"):
                self._common_node_constraints(name)
                node.add_constraints(self)
        if self.reg_index is not None:
            self._shared_register_constraints()

    def _common_node_constraints(self, name: str) -> None:
        node = self.tree.nodes[name]
        act = _act(name)
        for port in output_ports(self.tree, name):
            freq = _freq(port)
            suffix = port.group or "out"
            self._add(f"{name}__freq_non_negative__{suffix}", f"(>= {freq} 0)")
            self._add(
                f"{name}__inactive_zero__{suffix}", f"(=> (not {act}) (= {freq} 0))"
            )
            if not (node.independent_outputs and port.group):
                self._add(
                    f"{name}__active_positive__{suffix}", f"(=> {act} (> {freq} 0))"
                )
            elif node.fixed_hz(port.group) is None:
                consumers = self._port_consumer_exprs(port)
                condition = f"(or {' '.join(consumers)})" if consumers else "false"
                self._add(
                    f"{name}__unused_zero__{suffix}",
                    f"(=> (not {condition}) (= {freq} 0))",
                )
            fixed = node.fixed_hz(port.group)
            if fixed is not None:
                self._add(
                    f"{name}__fixed_freq__{suffix}",
                    f"(=> {act} (= {freq} {fixed}))",
                    paths=(f"nodes[{name!r}].freq",),
                )

    def _single_input_equal_constraints(
        self, name: str, *, target: bool = False
    ) -> None:
        act = _act(name)
        raw = self.tree.nodes[name].input_refs().get("")
        if raw:
            parent = parse_port_ref(raw, ctx=f"nodes[{name!r}].source")
            self._add(f"{name}__parent_active", f"(=> {act} {_act(parent.node)})")
            self._add(
                f"{name}__freq_equal_parent",
                f"(=> {act} (= {_freq(Port(name))} {_freq(parent)}))",
            )
        node = self.tree.nodes[name]
        if target and (node.fixed_hz() or 0) > 0:
            self._add(f"{name}__target_active", act)
            self._add(
                f"{name}__target_freq",
                f"(= {_freq(Port(name))} {node.fixed_hz()})",
                paths=(f"nodes[{name!r}].freq",),
            )

    def _declare(self, name: str, typ: str, *, node_name: str | None = None) -> None:
        if name in self.decls and self.decls[name] != typ:
            raise ValueError(
                f"nodes[{node_name or self.current_node!r}]: symbol type collision: {name}"
            )
        self.decls[name] = typ
        owner = node_name or self.current_node
        if owner:
            self.symbol_nodes.setdefault(name, set()).add(owner)

    def _add(self, rule: str, expr: str, *, paths: tuple[str, ...] = ()) -> None:
        label = f"c{len(self.constraints):06d}"
        node = self.tree.nodes[self.current_node]
        self.constraints.append(
            NamedConstraint(
                label,
                expr,
                self.current_node,
                rule,
                paths or node.constraint_paths(rule),
            )
        )

    def _port_consumer_exprs(self, port: Port) -> list[str]:
        return [
            f"(and {_act(name)} {self.tree.nodes[name].input_condition(self, key)})"
            for name, key in self.consumers.get(port, ())
        ]

    def variable(self, name: str, role: str, typ: str = "Int") -> str:
        """声明插件自有变量，公共层不解释变量角色。"""
        value = symbol("plugin", role, name)
        self._declare(value, typ, node_name=name)
        return value

    def _collect_controls(self) -> None:
        """只解析一次写寄存器插件与物理字段，复用于范围和共享约束。"""
        by_symbol = self.controls_by_symbol
        address_slices: dict[int, dict[tuple[int, int], str]] = {}
        for name, node in self.tree.nodes.items():
            self.current_node = name
            with node_context(node, "controls"):
                encodings = node.control_encodings(self)
                fixed = node.fixed_controls(self.settings)
            for role, (path, expr) in chain(encodings.items(), fixed.items()):
                location = reg_location(name, None if role == "reg" else role)
                ref = self.reg_index.resolve(
                    path, location=location, operation="write"
                )
                if isinstance(expr, int):
                    self.reg_index.validate_value(ref, expr, location=location)
                bits = (ref.effective_lsb, ref.effective_width)
                slices = address_slices.setdefault(ref.reg.address, {})
                symbol = slices.get(bits)
                if symbol is None:
                    key = (ref.reg.path, ref.field.name, *bits)
                    symbol = slices[bits] = "register__" + safe_name(repr(key))
                control = {
                    "node": name,
                    "role": role,
                    "path": path,
                    "address": ref.reg.address,
                    "symbol": symbol,
                    "encoding": expr,
                    "maximum": reg_bound_max(ref),
                    "input_path": f"nodes[{name!r}]." + ("reg" if role == "reg" else f"regs.{role}"),
                }
                self.controls.append(control)
                by_symbol.setdefault(symbol, []).append(control)

        if self.extra_patches:
            self._collect_extra_constraints(address_slices)

        merged = False
        for address, slices in address_slices.items():
            if len(slices) < 2:
                continue
            component: list[tuple[int, int, str]] = []
            end = 0
            for (lsb, width), old_symbol in sorted(slices.items()):
                if lsb >= end:
                    merged = self._merge_register_slices(address, component) or merged
                    component = []
                component.append((lsb, width, old_symbol))
                end = max(end, lsb + width)
            merged = self._merge_register_slices(address, component) or merged
        if merged:
            by_symbol.clear()
            for control in self.controls:
                by_symbol.setdefault(control["symbol"], []).append(control)

    def _merge_register_slices(
        self, address: int, component: list[tuple[int, int, str]]
    ) -> bool:
        if len(component) < 2:
            return False
        # Only intersecting slices share storage; adjacent slices stay independent.
        start = component[0][0]
        shared = symbol("register_slice", str(address), str(start))
        for lsb, width, old_symbol in component:
            window = bit_window(shared, lsb - start, width)
            for control in self.controls_by_symbol[old_symbol]:
                control["symbol"] = shared
                control["storage_expr"] = window
        return True

    def _collect_extra_constraints(
        self, address_slices: dict[int, dict[tuple[int, int], str]]
    ) -> None:
        by_address: dict[int, list[FieldPatch]] = {}
        for patch in self.extra_patches:
            address = patch.field_ref.reg.address
            if address in address_slices:
                by_address.setdefault(address, []).append(patch)
        for address, patches in by_address.items():
            for patch in visible_patches(patches):
                ref = patch.field_ref
                for (lsb, width), name in address_slices[address].items():
                    start = max(lsb, ref.effective_lsb)
                    count = min(lsb + width, ref.effective_lsb + ref.effective_width) - start
                    if count <= 0:
                        continue
                    # Equal slices already share a solver value; pin that value once.
                    control = self.controls_by_symbol[name][0]
                    expr = control["encoding"]
                    offset = start - lsb
                    mask = (1 << count) - 1
                    value = (patch.value >> (start - ref.effective_lsb)) & mask
                    if isinstance(expr, int):
                        expr = (expr >> offset) & mask
                        if expr == value:
                            continue
                    elif count != width:
                        expr = bit_window(expr, offset, count)
                    self.extra_constraints.append((control, f"(= {expr} {value})", patch.location[1]))

    def _shared_register_constraints(self) -> None:
        """使用已解析的字段生成无条件范围与共享编码约束。"""
        by_symbol = self.controls_by_symbol
        for control in self.controls:
            if isinstance(control["encoding"], int):
                continue
            name, role = control["node"], control["role"]
            self.current_node = name
            node = self.tree.nodes[name]
            with node_context(node, "register_range"):
                expr = node.control_domain(
                    self, role, control["encoding"], control["maximum"]
                )
            self._add(f"{name}__register_range__{role}", expr, paths=(control["input_path"],))
        for symbol, controls in by_symbol.items():
            if len(controls) < 2:
                continue
            first = controls[0]["encoding"]
            if isinstance(first, int) and all(
                row["encoding"] == first and "storage_expr" not in row for row in controls
            ):
                continue
            self.shared_symbols.add(symbol)
            for control in controls:
                self._declare(symbol, "Int", node_name=control["node"])
            for control in controls:
                name, role, expr = control["node"], control["role"], control["encoding"]
                self.current_node = name
                self._add(
                    f"{name}__register_encoding__{role}",
                    f"(= {control.get('storage_expr', symbol)} {expr})",
                    paths=(control["input_path"],),
                )
        for control, expr, idx in self.extra_constraints:
            self.current_node = control["node"]
            self._add(
                f"{self.current_node}__extra_register__{control['role']}",
                expr,
                paths=(control["input_path"], f"extra_regs[{idx}].path", f"extra_regs[{idx}].value"),
            )
