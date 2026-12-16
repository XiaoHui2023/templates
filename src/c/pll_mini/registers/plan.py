from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, List, Sequence, Protocol

from diagnostics import field_error, reg_location

if TYPE_CHECKING:
    from model.nodes import Tree
    from .resolve import TreeResolve
from node.errors import node_context
from .c_expr import shift_operand
from .patches import FieldPatch, visible_patches
from load.regmodel import (
    Reg,
    RegModelIndex,
    field_part_label,
)


@dataclass(frozen=True)
class FieldPartView:
    """Single field value fragment for one register write."""

    field_name: str
    part_label: str
    lsb: int
    width: int
    value: int
    comment: str

    @property
    def c_value_expr(self) -> str:
        """按旧版风格保留字段值与位移，不添加数字后缀。"""
        literal = shift_operand(f"0x{self.value:X}", self.value, self.lsb)
        return f"({literal:<6} << {self.lsb:<4})"


@dataclass(frozen=True)
class RegWriteStep:
    """One register write in the generated configuration sequence."""

    node_name: str
    reg: Reg
    parts: tuple[FieldPartView, ...]
    step_index: int
    addr_pad_width: int = 0
    read_back: bool = False

    @property
    def addr_macro(self) -> str:
        return self.reg.addr_macro

    @property
    def c_clear_mask(self) -> str:
        mask = sum(((1 << part.width) - 1) << part.lsb for part in self.parts)
        return f"0x{mask:X}"

    @property
    def c_config_step_lines(self) -> str:
        """按字段拼接寄存器初值，保留位移与注释对齐。"""
        pad = self.addr_pad_width if self.addr_pad_width > 0 else len(self.addr_macro)
        base_indent = "    "
        addr_field = "{ " + f"{self.addr_macro:<{pad}}" + ", "
        field_start_col = len(base_indent) + len(addr_field)
        cont_indent = " " * field_start_col
        lines = []
        for idx, part in enumerate(self.parts):
            prefix = base_indent + addr_field if idx == 0 else cont_indent
            sep = " |" if idx + 1 < len(self.parts) else " },"
            comment = part.comment.replace("\r", r"\r").replace("\n", r"\n")
            lines.append(f"{prefix}{part.c_value_expr}{sep} // {comment}")
        return "\n".join(lines)


@dataclass(frozen=True)
class CodeSections:
    """Opaque plugin code contributions in execution order."""

    definitions: tuple[str, ...] = ()
    calls: tuple[str, ...] = ()
    after_calls: tuple[str, ...] = ()
    register_macros: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConfigPlan:
    function_plans: tuple[object, ...]
    instances: tuple[object, ...]
    steps: tuple[RegWriteStep, ...]
    code: CodeSections = CodeSections()

    @property
    def read_back_steps(self) -> tuple[RegWriteStep, ...]:
        return tuple(step for step in self.steps if step.read_back)


class SettingsView(Protocol):
    """Read-only access to settings declared by plugins."""

    def __getattr__(self, name: str) -> object: ...


def _patch(
    index: RegModelIndex,
    *,
    node_name: str,
    raw_path: str,
    value: int,
    note: str,
    reg_key: str | None = None,
) -> FieldPatch:
    location = reg_location(node_name, reg_key)
    ref = index.resolve(raw_path, location=location, operation="write")
    index.validate_value(ref, value, location=location)
    return FieldPatch(
        node_name=node_name,
        field_ref=ref,
        value=value,
        note=note,
        location=location,
    )


def _patch_to_part_view(patch: FieldPatch) -> FieldPartView:
    ref = patch.field_ref
    label = field_part_label(ref.field, ref.offset, ref.width)
    note = patch.note.strip() if patch.note else ""
    if note:
        comment = note
    else:
        comment = f"{patch.node_name} {ref.reg.path}.{label}"
    return FieldPartView(
        field_name=ref.field.name,
        part_label=label,
        lsb=ref.effective_lsb,
        width=ref.effective_width,
        value=patch.value & ((1 << ref.effective_width) - 1),
        comment=comment,
    )


def merge_field_patches(
    patches: List[FieldPatch], index: RegModelIndex, *, programmed: Sequence[FieldPatch] = (),
) -> List[RegWriteStep]:
    """把 field 赋值合并为按 32 位寄存器的一次写。

    同一寄存器的多个 field 即使中间夹了其它寄存器，也合并到首次出现的位置。
    位段重叠时，每个位使用最后一次赋值。
    """
    if not patches:
        return []

    by_reg: dict[int, list[FieldPatch]] = {}
    for patch in patches:
        by_reg.setdefault(patch.field_ref.reg.address, []).append(patch)

    previous_by_reg: dict[int, list[FieldPatch]] = {}
    for patch in programmed:
        address = patch.field_ref.reg.address
        if address in by_reg:
            previous_by_reg.setdefault(address, []).append(patch)

    steps = []
    for address, group in by_reg.items():
        first_patch = group[0]
        previous = previous_by_reg.get(address)
        remaining = tuple(visible_patches(group))
        if previous:
            preserved = tuple(visible_patches(previous))
            for patch in remaining:
                ref = patch.field_ref
                for earlier in preserved:
                    peer = earlier.field_ref
                    overlap = ref.effective_mask & peer.effective_mask
                    difference = (patch.value << ref.effective_lsb) ^ (earlier.value << peer.effective_lsb)
                    if overlap & difference:
                        raise field_error(
                            patch.location, "register_binding",
                            f"{ref.path}={patch.value} conflicts with "
                            f"nodes[{earlier.node_name!r}].regs[{earlier.location[-1]!r}] "
                            f"({peer.path}={earlier.value}) after programming address 0x{address:X}",
                            patch.value,
                        )
            protected_mask = sum(patch.field_ref.effective_mask for patch in preserved)
            remaining = tuple(visible_patches(group, covered=protected_mask))
            if not remaining:
                continue
            for patch in remaining:
                index.validate_access(patch.field_ref, "read-modify-write", location=patch.location)
        steps.append(
            RegWriteStep(
                node_name=first_patch.node_name,
                reg=first_patch.field_ref.reg,
                parts=tuple(sorted(map(_patch_to_part_view, remaining), key=lambda part: part.lsb)),
                step_index=0,
                read_back=bool(previous),
            )
        )
    return steps


def _with_step_indexes(steps: List[RegWriteStep]) -> tuple[RegWriteStep, ...]:
    pad = max((len(s.addr_macro) for s in steps), default=0)
    return tuple(
        replace(step, step_index=idx, addr_pad_width=pad)
        for idx, step in enumerate(steps)
    )


@dataclass(frozen=True)
class HeaderRegAddress:
    """C 头文件中单个寄存器地址宏。"""

    reg: Reg
    addr_expr: str


@dataclass(frozen=True)
class HeaderAddressPlan:
    """pll_mini.h 地址宏生成计划。"""

    reg_base_macro: str
    reg_base_hex: str
    regs: tuple[HeaderRegAddress, ...]


def global_reg_base_macro(header_guard: str) -> str:
    """由头文件 guard 名推导全局寄存器基址宏名。"""
    if header_guard.endswith("_H"):
        return f"{header_guard[:-2]}_REG_BASE"
    return f"{header_guard}_REG_BASE"


def build_header_address_plan(
    regs: Sequence[Reg],
    *,
    reg_base_offset: int,
    header_guard: str,
) -> HeaderAddressPlan:
    """全局基址宏 + 各寄存器地址，地址为基址与 RALF 偏移常量之和。"""
    reg_base_macro = global_reg_base_macro(header_guard)
    reg_base_hex = f"0x{reg_base_offset:X}"
    if not regs:
        return HeaderAddressPlan(reg_base_macro, reg_base_hex, ())

    header_regs = tuple(
        HeaderRegAddress(
            reg=reg,
            addr_expr=f"{reg_base_macro} + 0x{reg.address:X}",
        )
        for reg in sorted(
            regs,
            key=lambda item: (item.address, item.addr_macro, item.path),
        )
    )
    return HeaderAddressPlan(reg_base_macro, reg_base_hex, header_regs)


def collect_used_regs(
    index: RegModelIndex,
    plan: ConfigPlan,
    *,
    extra_regs: Sequence[Reg] = (),
) -> tuple[Reg, ...]:
    """Collect registers referenced by generated C configuration code."""
    by_path: dict[str, Reg] = {}
    macro_to_reg = {reg.addr_macro: reg for reg in index.regs}
    for step in plan.steps:
        by_path[step.reg.path] = step.reg
    for macro in plan.code.register_macros:
        reg = macro_to_reg.get(macro)
        if reg is None:
            raise ValueError(f"未知地址宏 {macro!r}")
        by_path[reg.path] = reg
    for reg in extra_regs:
        by_path[reg.path] = reg
    return tuple(reg for reg in index.regs if reg.path in by_path)


def build_config_plan(
    tree: Tree,
    index: RegModelIndex,
    settings: SettingsView,
    resolved: TreeResolve,
    extra_patches: Sequence[FieldPatch] = (),
) -> ConfigPlan:
    """Collect plugin contributions and merge ordinary register initialization."""
    nodes = tree.nodes_ordered
    groups = {}
    for node in nodes:
        if node.plan_group:
            groups.setdefault(node.plan_group, node)
    bundles = []
    for node in groups.values():
        with node_context(node, "plan"):
            bundles.append(node.build_plan_group(nodes, index, resolved))
    dev_patches: List[FieldPatch] = []
    for node in sorted(nodes, key=lambda item: item.plan_priority):
        with node_context(node, "plan"):
            dev_patches.extend(
                node.plan_patches(index, settings, resolved.by_name[node.name])
            )

    dev_reg_addresses = {patch.field_ref.reg.address for patch in dev_patches}
    extra_only_patches: List[FieldPatch] = []
    extra_shared_patches: List[FieldPatch] = []
    for patch in extra_patches:
        if patch.field_ref.reg.address in dev_reg_addresses:
            extra_shared_patches.append(patch)
        else:
            extra_only_patches.append(patch)

    patches = [*extra_only_patches, *dev_patches, *extra_shared_patches]

    return ConfigPlan(
        function_plans=tuple(
            item for bundle in bundles if bundle for item in bundle.function_plans
        ),
        instances=tuple(
            item for bundle in bundles if bundle for item in bundle.instances
        ),
        steps=_with_step_indexes(merge_field_patches(
            patches, index, programmed=tuple(
                patch for bundle in bundles if bundle for patch in bundle.programmed
            ),
        )),
        code=CodeSections(
            **{
                field: tuple(
                    item
                    for bundle in bundles
                    if bundle
                    for item in getattr(bundle.code, field)
                )
                for field in CodeSections.__dataclass_fields__
            }
        ),
    )
