from __future__ import annotations

from typing import ClassVar, final

from load.regmodel import reg_bound_max, validate_field_value
from model.coefficient_search import CoefficientProblem
from pydantic import (
    Field,
    ValidationInfo,
    computed_field,
    field_validator,
    model_validator,
)
from reg_paths import validate_reg_roles

from .base import NodeBase, _coerce_optional_source_field, _validation_node_name


class SynthesizedNode(NodeBase):
    """Fixed output targets with plugin-owned fitting and register programming."""

    is_anchor = True
    independent_outputs = True
    output_names: ClassVar[tuple[str, ...]] = ()
    reg_keys: ClassVar[frozenset[str]]
    configuration_key: ClassVar[str]
    program_variant: ClassVar[str]
    function_prefix: ClassVar[str]
    frequency_rule: ClassVar[str]
    ready_key: ClassVar[str]
    source: str = Field("")
    freq: int | dict[str, int] | None = None
    regs: dict[str, str] = Field(default_factory=dict)

    @field_validator("source", mode="before")
    @classmethod
    def _coerce_source(cls, value):
        return _coerce_optional_source_field(value)

    @field_validator("freq", mode="before")
    @classmethod
    def _coerce_targets(cls, value):
        if value is None or value == "":
            return None
        return (
            {str(k): int(v) for k, v in value.items()}
            if isinstance(value, dict)
            else int(value)
        )

    @model_validator(mode="after")
    def _validate_targets_and_registers(self, info: ValidationInfo):
        name = _validation_node_name(self, info)
        if self.regs and not self.source:
            raise ValueError(f"nodes[{name!r}].source is required when regs are configured")
        if self.freq is None:
            raise ValueError(f"nodes[{name!r}].freq is required")
        if isinstance(self.freq, dict):
            if not self.output_names or set(self.freq) != set(self.output_names):
                raise ValueError(
                    f"nodes[{name!r}].freq keys must be {self.output_names!r}"
                )
            if any(value < 1 for value in self.freq.values()):
                raise ValueError(f"nodes[{name!r}].freq values must be positive")
        elif self.freq < 1:
            raise ValueError(f"nodes[{name!r}].freq must be positive")
        validate_reg_roles(self.regs, self.reg_keys, node_name=name, kind=self.kind)
        return self

    @computed_field
    @property
    def output_groups(self) -> list[str]:
        return list(self.output_names)

    def freq_for_group(self, group):
        return self.freq.get(group) if isinstance(self.freq, dict) else self.freq

    def fixed_hz(self, group=""):
        return self.freq_for_group(group)

    def add_constraints(self, builder):
        from model.freq_graph import output_ports, parent_port_for_child
        from model.smt import act, freq, port_suffix

        name = self.name
        ports = output_ports(builder.tree, name)
        if any(self.fixed_hz(port.group) is not None for port in ports):
            builder._add(f"{name}__fixed_freq_active", act(name))
        if self.regs:
            try:
                parent = parent_port_for_child(builder.tree, name)
            except ValueError:
                parent = None
            if parent is not None:
                builder._add(
                    f"{name}__parent_active", f"(=> {act(name)} {act(parent.node)})"
                )
        for port in ports:
            fixed = self.fixed_hz(port.group)
            if fixed is not None:
                builder._add(
                    f"{name}__{self.frequency_rule}__{port_suffix(port)}",
                    f"(=> {act(name)} (= {freq(port)} {fixed}))",
                )

    @final
    def fit(self, tree, model, settings, index=None):
        from model.arithmetic import freq_tolerance_bounds
        from model.freq_graph import Port, parent_port_for_child, static_port_hz

        values = model.values(self.name)
        if not self.regs or "coefficients" in values:
            return
        parent = parent_port_for_child(tree, self.name)
        ref = model.port_hz(parent) or static_port_hz(tree, model, parent)
        if ref <= 0:
            raise RuntimeError(f"nodes[{self.name!r}] invalid reference frequency")
        targets = {
            group: model.port_hz(Port(self.name, group)) or self.fixed_hz(group) or 0
            for group in self.output_groups or [""]
        }
        tolerance = freq_tolerance_bounds(settings.period_tolerance)
        bindings = {}
        used = {}
        for role, path in self.regs.items():
            ctx = f"nodes[{self.name!r}].regs.{role}"
            binding = index.resolve(path, ctx=ctx)
            address, mask = binding.reg.address, binding.effective_mask
            if used.get(address, 0) & mask:
                raise ValueError(f"{ctx} ({path!r}) overlaps another register role")
            used[address] = used.get(address, 0) | mask
            bindings[role] = binding
        maxima = {role: reg_bound_max(binding) for role, binding in bindings.items()}
        problem = self.coefficient_problem(settings)
        written_roles = problem.written_roles()
        if written_roles != bindings.keys() - {self.ready_key}:
            raise ValueError(f"coefficient declaration does not cover bound write roles: "
                             f"{sorted(written_roles ^ (bindings.keys() - {self.ready_key}))!r}")
        for role, value in problem.fixed.items():
            validate_field_value(bindings[role], value, ctx=f"nodes[{self.name!r}].regs.{role}")
        try:
            coefficients = problem.select(ref, targets, maxima, tolerance)
        except ValueError as exc:
            ranges = ", ".join(f"{role}=0..{maxima[role]}" for role in sorted(maxima))
            raise RuntimeError(
                f"{exc}; "
                f"ref_hz={ref}, targets_hz={targets}, "
                f"tolerance={0 if problem.exact else settings.period_tolerance:g}, "
                f"field_ranges: {ranges}"
            ) from exc
        config = problem.encode(coefficients)
        for role, value in config.items():
            validate_field_value(bindings[role], value, ctx=f"nodes[{self.name!r}].regs.{role}")
        problem.check_encoding(config, ref, targets, tolerance)
        values["coefficients"] = coefficients
        values[self.configuration_key] = config

    def coefficient_problem(self, settings) -> CoefficientProblem:
        raise NotImplementedError

    def slot_specs(self, index):
        raise NotImplementedError

    def configuration_keys(self, configurations):
        raise NotImplementedError

    def write_templates(self, index):
        raise NotImplementedError

    def resolved_values(self, model):
        config = model.values(self.name).get(self.configuration_key)
        return {self.configuration_key: config} if config is not None else {}

    def status_register(self, index):
        ref = index.resolve(
            self.regs[self.ready_key], ctx=f"nodes[{self.name!r}].regs.{self.ready_key}"
        )
        return ref.reg.addr_macro

    def build_plan_group(self, nodes, index, resolved):
        from registers.program import build_program

        return build_program(
            [node for node in nodes if node.plan_group == self.plan_group],
            index,
            resolved,
        )
