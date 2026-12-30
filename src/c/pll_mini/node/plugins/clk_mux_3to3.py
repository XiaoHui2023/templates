from typing import Literal

from model.freq_graph import Port, parse_port_ref
from model.smt import act, freq
from pydantic import Field, computed_field, model_validator

from node.base import NodeBase
from reg_paths import validate_optional_reg
from registers.plan import _patch
from ._mux import MuxBehavior
from ._startup import apply_startup_value, single_binding


class ClkMux3To3Node(NodeBase):
    kind: Literal["clk_mux_3to3"] = "clk_mux_3to3"
    source: dict[str, str]
    sel: int | None = Field(default=None, ge=0, le=63)
    init_sel: int | None = Field(default=None, ge=0, le=63)
    scan_sel: int | None = Field(default=None, ge=0, le=63)
    reg: str = ""
    standalone_initialization = False
    plan_priority = MuxBehavior.plan_priority
    published_ports = ("0", "1", "2")

    @classmethod
    def terminal_demand_from_config(cls, value, *, frequency):
        binding = (value.get("reg") or value.get("regs")) if isinstance(value, dict) else value.reg
        return frequency or bool(binding)

    @computed_field
    @property
    def output_groups(self) -> list[str]:
        return list(self.published_ports)

    @model_validator(mode="before")
    @classmethod
    def _startup_input(cls, values):
        if not isinstance(values, dict):
            return values
        if any(values.get(key) is not None for key in ("external_sel", "external_scan")):
            raise ValueError("unsupported_startup: clk_mux_3to3 cannot sample external controls in pll_mini")
        data = values | {"reg": single_binding(values, "reg")}
        if "source" in data:
            data["source"] = MuxBehavior._normalize_inputs(data["source"])
        return apply_startup_value(data, "sel", "reg")

    @model_validator(mode="after")
    def _validate_route(self):
        if set(self.source) != set(self.output_groups):
            raise ValueError("source must bind input keys '0', '1', '2'")
        if self.reg:
            if self.scan_sel is not None:
                raise ValueError("scan_sel cannot be combined with the selector register")
            validate_optional_reg(self.reg, node_name=self.name, kind=self.kind)
        elif self.init_sel is not None or (self.sel is None) == (self.scan_sel is None):
            raise ValueError("exactly one fixed sel or scan_sel is required")
        return self

    @staticmethod
    def _input_key(value: int, group: str) -> str:
        code = (value >> (2 * int(group))) & 3
        return str(2 if code & 2 else code & 1)

    def _configured(self):
        return next((value for value in (self.init_sel, self.sel, self.scan_sel) if value is not None), None)

    def frequency_parent(self, group: str = "") -> str | None:
        value = self._configured()
        return self.source[self._input_key(value, group or "0")] if value is not None else None

    def input_condition(self, builder, key: str) -> str:
        value = self._configured()
        if value is not None:
            return "true" if key in {self._input_key(value, group) for group in self.output_groups} else "false"
        sel = builder.variable(self.name, "sel")
        return "(or " + " ".join(self._selects(sel, group, key) for group in self.output_groups) + ")"

    @staticmethod
    def _selects(sel, group, key):
        code = f"(mod (div {sel} {4 ** int(group)}) 4)"
        return f"(>= {code} 2)" if key == "2" else f"(= {code} {key})"

    def add_constraints(self, builder) -> None:
        paths = (f"nodes[{self.name!r}].source", f"nodes[{self.name!r}].sel")
        if self.reg:
            sel = builder.variable(self.name, "sel")
            builder._add(f"{self.name}__configured_sel_domain", f"(and (>= {sel} 0) (<= {sel} 63))", paths=paths)
            if self.init_sel is not None:
                builder._add(f"{self.name}__init_sel", f"(= {sel} {self.init_sel})", paths=paths)
        for group in self.output_groups:
            parents = self.source.items() if self.reg else (("", self.frequency_parent(group)),)
            for key, raw in parents:
                parent = parse_port_ref(raw, ctx=f"{self.name}.source")
                when = act(self.name)
                if self.reg:
                    when = f"(and {when} {self._selects(sel, group, key)})"
                builder._add(f"{self.name}__route_{group}_{key}",
                             f"(=> {when} (and {act(parent.node)} "
                             f"(= {freq(Port(self.name, group))} {freq(parent)})))", paths=paths)

    def control_encodings(self, builder):
        return {"reg": (self.reg, builder.variable(self.name, "sel"))} if self.reg else {}

    def control_domain(self, builder, role, encoding, maximum):
        if maximum != 63:
            raise ValueError("clk_mux_3to3 requires a six-bit selector field")
        return super().control_domain(builder, role, encoding, maximum)

    def read_solution(self, builder, raw, model):
        if self.reg:
            model.values(self.name)["sel"] = raw[builder.variable(self.name, "sel")]

    def static_hz(self, tree, model, group: str, upstream) -> int:
        value = model.values(self.name).get("sel", self._configured())
        return upstream(self.source[self._input_key(value, group or "0")]) if value is not None else 0

    def resolved_values(self, model):
        return {"mux_sel": model.values(self.name).get("sel", self._configured())}

    def plan_patches(self, index, settings, resolved):
        return [_patch(index, node_name=self.name, raw_path=self.reg,
                       value=resolved.mux_sel, note=f"{self.name} mux sel={resolved.mux_sel}")] if self.reg else []
