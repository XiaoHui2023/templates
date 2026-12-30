from typing import Literal

from model.freq_graph import Port, parse_port_ref
from model.smt import act, freq
from pydantic import Field, computed_field, model_validator

from node.base import NodeBase


class ClkMux3To3Node(NodeBase):
    kind: Literal["clk_mux_3to3"] = "clk_mux_3to3"
    source: dict[str, str]
    sel: int | None = Field(default=None, ge=0, le=63)
    scan_sel: int | None = Field(default=None, ge=0, le=63)
    standalone_initialization = False
    published_ports = ("0", "1", "2")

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
        if any(values.get(key) for key in ("reg", "regs", "output_regs", "output_config", "unfix_sel")):
            raise ValueError("unsupported_startup: programmable clk_mux_3to3 requires wait and readback")
        return values

    @model_validator(mode="after")
    def _validate_route(self):
        if set(self.source) != set(self.output_groups):
            raise ValueError("source must bind input keys '0', '1', '2'")
        if (self.sel is None) == (self.scan_sel is None):
            raise ValueError("exactly one fixed sel or scan_sel is required")
        return self

    def _input_key(self, group: str) -> str:
        value = self.sel if self.sel is not None else self.scan_sel
        code = (value >> (2 * int(group))) & 3
        return str(2 if code & 2 else code & 1)

    def frequency_parent(self, group: str = "") -> str | None:
        return self.source[self._input_key(group or "0")]

    def input_condition(self, builder, key: str) -> str:
        return "true" if key in {self._input_key(group) for group in self.output_groups} else "false"

    def add_constraints(self, builder) -> None:
        for group in self.output_groups:
            parent = parse_port_ref(self.frequency_parent(group), ctx=f"{self.name}.source")
            builder._add(f"{self.name}__route_{group}",
                         f"(=> {act(self.name)} (and {act(parent.node)} "
                         f"(= {freq(Port(self.name, group))} {freq(parent)})))",
                         paths=(f"nodes[{self.name!r}].source",))

    def static_hz(self, tree, model, group: str, upstream) -> int:
        return upstream(self.frequency_parent(group))
