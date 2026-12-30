from typing import Literal

from pydantic import Field, TypeAdapter, model_validator

from node.ratio import QuotientNode
from registers.plan import _patch
from ._startup import apply_startup_value, single_binding


class EthDivNode(QuotientNode):
    kind: Literal["eth_div"] = "eth_div"
    source: str = Field(min_length=1)
    scan_mode: bool | None = None
    minimum_ratio = 1
    maximum_ratio = configured_maximum = 64
    reg_keys = frozenset({"div"})

    @model_validator(mode="before")
    @classmethod
    def _startup_input(cls, values):
        if not isinstance(values, dict):
            return values
        if any(values.get(key) is not None for key in ("external_ratio", "external_scan")):
            raise ValueError("unsupported_startup: eth_div cannot sample external controls in pll_mini")
        values = dict(values)
        binding = single_binding(values, "div")
        values["regs"] = {"div": binding} if binding else {}
        if TypeAdapter(bool | None).validate_python(values.get("scan_mode")):
            requested = values.get("init_ratio", values.get("ratio"))
            if requested is not None and not 1 <= TypeAdapter(int).validate_python(requested) <= 64:
                raise ValueError("eth_div ratio must be in 1..64")
            values.pop("init_ratio", None)
            values["ratio"] = 1
        if not binding and values.get("ratio") is None:
            raise ValueError("eth_div requires a fixed ratio or a divisor register")
        return apply_startup_value(values, "ratio", "regs")

    def control_encodings(self, builder):
        return {"div": (self.regs["div"], f"(- {builder.variable(self.name, 'ratio')} 1)")} if self.regs else {}

    def control_domain(self, builder, role, encoding, maximum):
        if maximum != 63:
            raise ValueError("eth_div requires a six-bit divisor field")
        return super().control_domain(builder, role, encoding, maximum)

    def plan_patches(self, index, settings, resolved):
        return [_patch(index, node_name=self.name, raw_path=self.regs["div"],
                       value=resolved.ratio - 1, note=f"{self.name} ratio={resolved.ratio}")] if self.regs else []
