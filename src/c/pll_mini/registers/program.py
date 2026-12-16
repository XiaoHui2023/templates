from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cached_property
from typing import TYPE_CHECKING, Sequence

from diagnostics import field_error, reg_location
from load.regmodel import FieldRef, RegModelIndex, reg_bound_max
from node.base import NodeBase
from node.synthesis import SynthesizedNode
from node.errors import node_context
from reg_paths import reg_key_to_c_ident
from .c_expr import shift_operand
from .patches import FieldPatch

if TYPE_CHECKING:
    from registers.resolve import TreeResolve


@dataclass(frozen=True)
class WritePartTemplate:
    lsb: int
    width: int
    value_expr: str
    comment: str
    binding_key: str

    def value(self, assignments: dict[str, int]) -> int:
        return int(self.value_expr) if _is_int_literal(self.value_expr) else assignments[self.value_expr]


def _c_compact_hex32(value: int) -> str:
    return f"0x{value & 0xFFFFFFFF:X}"


def _field_mask(width: int) -> int:
    if width >= 32:
        return 0xFFFFFFFF
    return (1 << width) - 1


def _is_int_literal(expr: str) -> bool:
    text = expr.strip()
    if not text:
        return False
    if text[0] == "-":
        return text[1:].isdigit()
    return text.isdigit()


@dataclass(frozen=True)
class WriteTemplate:
    addr_param: str
    parts: tuple[WritePartTemplate, ...]
    slot_id: str

    def shared_bit_conflict(self, assignments: dict[str, int]):
        covered = 0
        previous = []
        for part in self.parts:
            mask = _field_mask(part.width) << part.lsb
            if mask & covered:
                current = part.value(assignments)
                for other, other_mask in previous:
                    overlap = mask & other_mask
                    if not overlap:
                        continue
                    earlier = other.value(assignments)
                    if ((current << part.lsb) ^ (earlier << other.lsb)) & overlap:
                        return other.binding_key, earlier, part.binding_key, current, overlap
            previous.append((part, mask))
            covered |= mask
        return None

    def validate_shared_bits(self, node: SynthesizedNode, assignments: dict[str, int]) -> None:
        conflict = self.shared_bit_conflict(assignments)
        if conflict is not None:
            other, earlier, role, current, overlap = conflict
            path = node.regs[role]
            raise field_error(
                reg_location(node.name, role), "register_binding",
                f"one write assigns conflicting bits 0x{overlap:X}: "
                f"{other}={earlier} ({node.regs[other]}), {role}={current} ({path})",
                path,
            )

    def has_shared_bits(self) -> bool:
        combined = 0
        for part in self.parts:
            mask = _field_mask(part.width) << part.lsb
            if combined & mask:
                return True
            combined |= mask
        return False

    @property
    def value_var(self) -> str:
        if self.addr_param.endswith("_addr"):
            return f"{self.addr_param[: -len('_addr')]}_value"
        return f"{self.addr_param}_value"

    @classmethod
    def _combined_clear_mask_hex(cls, parts: tuple[WritePartTemplate, ...]) -> str:
        total = 0
        for part in parts:
            total |= _field_mask(part.width) << part.lsb
        return _c_compact_hex32(total)

    @classmethod
    def _part_set_term(cls, part: WritePartTemplate) -> str:
        if _is_int_literal(part.value_expr):
            val = int(part.value_expr)
            return f"({shift_operand(str(val), val, part.lsb)} << {part.lsb})"
        if part.lsb == 0:
            return part.value_expr
        return f"({part.value_expr} << {part.lsb})"

    @property
    def c_value_update_stmt(self) -> str:
        """Combine field updates for one stage, preserving the untouched bits."""
        var = self.value_var
        clear_mask = self._combined_clear_mask_hex(self.parts)
        set_parts = [(self._part_set_term(part), part.comment) for part in self.parts]
        if not set_parts:
            comments = ", ".join(part.comment for part in self.parts if part.comment)
            suffix = f" // {comments}" if comments else ""
            return f"{var} = {var} & ~{clear_mask};{suffix}"
        cont_indent = " " * (4 + len(var) + 3)
        lines = [f"{var} = ({var} & ~{clear_mask})"]
        for idx, (term, comment) in enumerate(set_parts):
            is_last = idx + 1 == len(set_parts)
            sep = ";" if is_last else ""
            suffix = f" // {comment}" if comment else ""
            lines.append(f"{cont_indent}| {term}{sep}{suffix}")
        return "\n".join(lines)


@dataclass(frozen=True)
class ValueBranch:
    freq_hz: int
    assignments: tuple[tuple[str, int], ...]

    @property
    def freq_case_lit(self) -> str:
        return str(self.freq_hz)


@dataclass(frozen=True)
class FunctionPlan:
    fn_name: str
    addr_params: tuple[str, ...]
    cfg_var_names: tuple[str, ...]
    freq_branches: tuple[ValueBranch, ...]
    write_templates: tuple[WriteTemplate, ...]

    @property
    def c_fn_params(self) -> str:
        addr = ", ".join(f"unsigned long {name}" for name in self.addr_params)
        return f"{addr}, unsigned int out_freq_hz"

    @property
    def addr_value_vars(self) -> tuple[str, ...]:
        return tuple(
            f"{name[: -len('_addr')]}_value"
            if name.endswith("_addr")
            else f"{name}_value"
            for name in self.addr_params
        )

    @property
    def c_definition(self) -> str:
        lines = [f"static void {self.fn_name}({self.c_fn_params})", "{"]
        lines.extend(
            f"    unsigned int {name};"
            for name in (*self.cfg_var_names, *self.addr_value_vars)
        )
        lines.append("    switch (out_freq_hz) {")
        for branch in self.freq_branches:
            lines.append(f"    case {branch.freq_case_lit}:")
            lines.extend(
                f"        {name} = {value};" for name, value in branch.assignments
            )
            lines.append("        break;")
        lines.extend(("    default:", "        return;", "    }"))
        lines.extend(
            f"    cpu_config_read(&{value}, {addr});"
            for addr, value in zip(self.addr_params, self.addr_value_vars, strict=True)
        )
        for write in self.write_templates:
            lines.extend(
                (
                    "",
                    f"    {write.c_value_update_stmt}",
                    f"    cpu_config_write({write.addr_param}, {write.value_var});",
                )
            )
        return "\n".join((*lines, "}"))


@dataclass(frozen=True)
class InstancePlan:
    node_name: str
    fn_name: str
    addr_args: tuple[str, ...]
    freq_hz: int
    poll_ready: bool
    ready_addr_macro: str
    ready_mask_hex: str
    poll_function: str
    poll_parameter: str

    @property
    def c_call_args(self) -> str:
        return ", ".join([*self.addr_args, str(self.freq_hz)])


@dataclass(frozen=True)
class ProgramBundle:
    function_plans: tuple[FunctionPlan, ...]
    instances: tuple[InstancePlan, ...]
    programmed: tuple[FieldPatch, ...]

    @cached_property
    def code(self):
        from .plan import CodeSections

        definitions = []
        after = []
        polls = {}
        for inst in self.instances:
            if inst.poll_ready:
                polls.setdefault(inst.poll_function, []).append(inst)
        for name, instances in polls.items():
            masks = {inst.ready_mask_hex for inst in instances}
            mask = next(iter(masks)) if len(masks) == 1 else None
            value = int(mask, 16) if mask else 0
            fixed = mask if value and value & (value - 1) == 0 else None
            mask_parameter = instances[0].poll_parameter
            parameter = "" if fixed else f", unsigned int {mask_parameter}"
            definitions.append(
                "\n".join(
                    (
                        f"static int {name}(unsigned long addr{parameter})",
                        "{",
                        "    unsigned int data;",
                        "    unsigned int attempt;",
                        "",
                        "    for (attempt = 0; attempt < PLL_MINI_LOCK_POLL_ATTEMPTS; attempt++) {",
                        "        cpu_config_read(&data, addr);",
                        f"        if ((data & {fixed or mask_parameter}) != 0)",
                        "            return 0;",
                        "    }",
                        "    return -1;",
                        "}",
                    )
                )
            )
            after.extend(
                f"    if ({name}({inst.ready_addr_macro}"
                + ("" if fixed else f", {inst.ready_mask_hex}")
                + ") != 0)\n        return -1;"
                for inst in instances
            )
        definitions.extend(fn.c_definition for fn in self.function_plans)
        return CodeSections(
            definitions=tuple(definitions),
            calls=tuple(
                f"    {inst.fn_name}({inst.c_call_args});" for inst in self.instances
            ),
            after_calls=tuple(after),
            register_macros=tuple(
                macro
                for inst in self.instances
                for macro in (*inst.addr_args, inst.ready_addr_macro)
                if macro
            ),
        )


SlotSpec = tuple[str, tuple[str, ...]]


def candidate_binding_checks(node: SynthesizedNode, index: RegModelIndex, config: dict[str, int]):
    fields = tuple(
        (key, index.resolve(node.regs[key], location=reg_location(node.name, key)))
        for key in config
    )
    limits = tuple((key, reg_bound_max(ref)) for key, ref in fields)
    identifiers = tuple((key, reg_key_to_c_ident(key)) for key in config)
    shared_writes = tuple(write for write in node.write_templates(index) if write.has_shared_bits())

    def assignments(candidate):
        return {identifier: candidate[key] for key, identifier in identifiers}

    def accepts(candidate):
        if any(not 0 <= candidate[key] <= maximum for key, maximum in limits):
            return False
        if shared_writes:
            values = assignments(candidate)
            return all(write.shared_bit_conflict(values) is None for write in shared_writes)
        return True

    def validate(candidate):
        for key, ref in fields:
            index.validate_value(ref, candidate[key], location=reg_location(node.name, key))
        values = assignments(candidate)
        for write in shared_writes:
            write.validate_shared_bits(node, values)

    return accepts, validate


def slot_param_name(slot_id: str) -> str:
    return f"{slot_id}_addr"


def keys_slot_specs(
    keys: Sequence[str],
    slot_prefix: str,
    node: SynthesizedNode,
    index: RegModelIndex,
    *,
    numbered: bool = False,
) -> tuple[SlotSpec, ...]:
    return tuple(
        (slot_id, tuple(key for key, _ in fields))
        for slot_id, fields in _address_slots(keys, slot_prefix, node, index, numbered=numbered)
    )


def _address_slots(
    keys: Sequence[str], prefix: str, node: SynthesizedNode, index: RegModelIndex, *,
    numbered: bool = False,
):
    groups: dict[int, list[tuple[str, FieldRef]]] = {}
    for key in keys:
        ref = index.resolve(
            node.regs[key],
            location=reg_location(node.name, key),
        )
        groups.setdefault(ref.reg.address, []).append((key, ref))
    for i, fields in enumerate(groups.values()):
        slot_id = f"{prefix}_{i}" if numbered or len(groups) > 1 else prefix
        yield slot_id, fields


def unique_slot_specs_in_order(
    slot_specs: tuple[SlotSpec, ...],
) -> tuple[SlotSpec, ...]:
    seen: set[str] = set()
    ordered: list[SlotSpec] = []
    for spec in slot_specs:
        slot_id = spec[0]
        if slot_id in seen:
            continue
        seen.add(slot_id)
        ordered.append(spec)
    return tuple(ordered)


def slot_id_for_reg_key(
    key: str,
    slot_specs: tuple[SlotSpec, ...],
) -> str:
    for slot_id, keys in slot_specs:
        if key in keys:
            return slot_id
    raise ValueError(f"program 逻辑键 {key!r} 不在 slot_specs 中")


def group_reg_write_templates(
    index: RegModelIndex,
    template_node: SynthesizedNode,
    keys: Sequence[str],
    *,
    slot_id: str,
    value_expr_for_key,
    comment_for_key,
    numbered: bool = False,
) -> tuple[WriteTemplate, ...]:
    """Combine fields by address within this stage, in first-use order."""
    return tuple(
        WriteTemplate(
            slot_param_name(slot),
            tuple(
                WritePartTemplate(
                    ref.effective_lsb, ref.effective_width, value_expr_for_key(key), comment_for_key(key), key,
                )
                for key, ref in fields
            ),
            slot,
        )
        for slot, fields in _address_slots(keys, slot_id, template_node, index, numbered=numbered)
    )


def _slot_representatives(
    nodes: Sequence[SynthesizedNode],
    index: RegModelIndex,
    slot_specs: tuple[SlotSpec, ...],
) -> dict[str, str]:
    by_address: dict[tuple[int, ...], str] = {}
    representatives: dict[str, str] = {}
    for slot_id, keys in slot_specs:
        addresses = tuple(
            index.resolve(
                node.regs[keys[0]],
                location=reg_location(node.name, keys[0]),
            ).reg.address
            for node in nodes
        )
        representatives[slot_id] = by_address.setdefault(addresses, slot_id)
    return representatives


def _consolidate_program_addr_params(
    variant: str,
    write_templates: tuple[WriteTemplate, ...],
    nodes: Sequence[SynthesizedNode],
    index: RegModelIndex,
    slot_specs: tuple[SlotSpec, ...],
) -> tuple[tuple[WriteTemplate, ...], tuple[str, ...], tuple[str, ...]]:
    """Keep one snapshot per physical address without changing stage order."""
    slot_to_rep = _slot_representatives(nodes, index, slot_specs)

    rep_order: list[str] = []
    for wt in write_templates:
        rep = slot_to_rep[wt.slot_id]
        if rep not in rep_order:
            rep_order.append(rep)

    n_unique = len(rep_order)
    rep_to_param: dict[str, str] = {}
    for rep in rep_order:
        if n_unique == 1:
            rep_to_param[rep] = f"{variant}_addr"
        else:
            rep_to_param[rep] = slot_param_name(rep)

    remapped: list[WriteTemplate] = []
    for wt in write_templates:
        rep = slot_to_rep[wt.slot_id]
        remapped.append(replace(wt, addr_param=rep_to_param[rep]))

    addr_params: list[str] = []
    param_to_slot: dict[str, str] = {}
    for wt in remapped:
        if wt.addr_param in param_to_slot:
            continue
        param_to_slot[wt.addr_param] = slot_to_rep[wt.slot_id]
        addr_params.append(wt.addr_param)

    addr_param_slot_ids = tuple(param_to_slot[p] for p in addr_params)

    return tuple(remapped), tuple(addr_params), addr_param_slot_ids


def _freq_branches(
    cfg_by_freq: dict[int, dict[str, int]],
    cfg_logical_keys: tuple[str, ...],
) -> tuple[ValueBranch, ...]:
    branches: list[ValueBranch] = []
    for freq_hz in sorted(cfg_by_freq):
        cfg = cfg_by_freq[freq_hz]
        assignments = tuple(
            (reg_key_to_c_ident(name), cfg[name]) for name in cfg_logical_keys
        )
        branches.append(ValueBranch(freq_hz=freq_hz, assignments=assignments))
    return tuple(branches)


def _instance_addr_args_by_slots(
    node: SynthesizedNode,
    index: RegModelIndex,
    addr_param_slot_ids: Sequence[str],
    slot_specs: tuple[SlotSpec, ...],
) -> tuple[str, ...]:
    slot_to_keys = {slot_id: keys for slot_id, keys in slot_specs}
    args: list[str] = []
    for slot_id in addr_param_slot_ids:
        keys = slot_to_keys.get(slot_id)
        if keys is None:
            raise ValueError(
                f"program 节点 {node.name!r} 写槽 {slot_id!r} 与型号模板不一致"
            )
        ref = index.resolve(
            node.regs[keys[0]],
            location=reg_location(node.name, keys[0]),
        )
        args.append(ref.reg.addr_macro)
    return tuple(args)


def _collect_configured_program_nodes(
    candidates: Sequence[NodeBase],
    resolved: TreeResolve,
) -> list[SynthesizedNode]:
    nodes: list[SynthesizedNode] = []
    for node in candidates:
        if not isinstance(node, SynthesizedNode) or not node.regs:
            continue
        if resolved.by_name[node.name].values[node.configuration_key]:
            nodes.append(node)
    return nodes


def build_program(
    nodes: Sequence[NodeBase],
    index: RegModelIndex,
    resolved: TreeResolve,
) -> ProgramBundle:
    groups = {}
    layouts = {}
    configurations = {}
    for node in _collect_configured_program_nodes(nodes, resolved):
        state = resolved.by_name[node.name]
        cfg = state.values[node.configuration_key]
        fields = []
        keys_by_register = {}
        with node_context(node, "plan"):
            for key in sorted(node.regs):
                location = reg_location(node.name, key)
                ref = index.resolve(node.regs[key], location=location)
                if key in cfg:
                    index.validate_value(ref, cfg[key], location=location)
                fields.append((key, ref.effective_lsb, ref.effective_width))
                keys_by_register.setdefault(ref.reg.address, set()).add(key)
        layout = (
            tuple(fields),
            frozenset(frozenset(keys) for keys in keys_by_register.values()),
        )
        subgroup = 1
        group_key = (node.program_variant, subgroup)
        while group_key in groups:
            previous = configurations[group_key].get(state.resolved_freq)
            if layout == layouts[group_key] and (previous is None or previous == cfg):
                break
            subgroup += 1
            group_key = (node.program_variant, subgroup)
        groups.setdefault(group_key, []).append(node)
        layouts.setdefault(group_key, layout)
        configurations.setdefault(group_key, {})[state.resolved_freq] = cfg

    kind_plans: list[FunctionPlan] = []
    instances: list[InstancePlan] = []
    programmed: list[FieldPatch] = []

    for group_key in sorted(groups.keys()):
        nodes = groups[group_key]
        variant, subgroup = group_key
        cfg_by_freq = configurations[group_key]
        template_node = nodes[0]
        slot_specs = unique_slot_specs_in_order(template_node.slot_specs(index))
        write_templates_raw = template_node.write_templates(index)
        write_templates, addr_params, addr_param_slot_ids = (
            _consolidate_program_addr_params(
                variant, write_templates_raw, nodes, index, slot_specs
            )
        )
        cfg_logical_keys = template_node.configuration_keys(cfg_by_freq)
        cfg_var_names = tuple(reg_key_to_c_ident(name) for name in cfg_logical_keys)
        branches = _freq_branches(cfg_by_freq, cfg_logical_keys)
        assignments_by_freq = {branch.freq_hz: dict(branch.assignments) for branch in branches}
        for node in nodes:
            assignments = assignments_by_freq[resolved.by_name[node.name].resolved_freq]
            refs = {}
            for write in write_templates:
                write.validate_shared_bits(node, assignments)
                for part in write.parts:
                    key = part.binding_key
                    location = reg_location(node.name, key)
                    if key not in refs:
                        refs[key] = index.resolve(node.regs[key], location=location, operation="read-modify-write")
                    programmed.append(FieldPatch(refs[key], part.value(assignments), node.name, "", location))
        fn_name = (template_node.function_prefix + variant) + (
            f"_{subgroup}" if subgroup > 1 else ""
        )
        kind_plans.append(
            FunctionPlan(
                fn_name=fn_name,
                addr_params=addr_params,
                cfg_var_names=cfg_var_names,
                freq_branches=branches,
                write_templates=write_templates,
            )
        )
        for node in nodes:
            ready_addr_macro, ready_mask_hex = node.ready_view(index)
            node_slot_specs = unique_slot_specs_in_order(node.slot_specs(index))
            if node_slot_specs != slot_specs:
                raise ValueError(
                    f"variant {variant!r} 节点 {node.name!r} 写槽与模板不一致"
                )
            instances.append(
                InstancePlan(
                    node_name=node.name,
                    fn_name=fn_name,
                    addr_args=_instance_addr_args_by_slots(
                        node, index, addr_param_slot_ids, slot_specs
                    ),
                    freq_hz=resolved.by_name[node.name].resolved_freq,
                    poll_ready=True,
                    poll_function=node.poll_function,
                    poll_parameter=node.poll_parameter,
                    ready_addr_macro=ready_addr_macro,
                    ready_mask_hex=ready_mask_hex,
                )
            )

    return ProgramBundle(
        function_plans=tuple(kind_plans),
        instances=tuple(instances),
        programmed=tuple(programmed),
    )
