from typing import Literal

from pydantic import Field, TypeAdapter, model_validator

from node.ratio import QuotientNode


class EthDivNode(QuotientNode):
    kind: Literal["eth_div"] = "eth_div"
    source: str = Field(min_length=1)
    scan_mode: bool | None = None
    minimum_ratio = 1
    maximum_ratio = configured_maximum = 64
    fixed_required = True

    @model_validator(mode="before")
    @classmethod
    def _startup_input(cls, values):
        if not isinstance(values, dict):
            return values
        if any(values.get(key) is not None for key in ("external_ratio", "external_scan")):
            raise ValueError("unsupported_startup: eth_div cannot sample external controls in pll_mini")
        if any(values.get(key) for key in ("reg", "regs", "output_regs", "output_config", "unfix_ratio")):
            raise ValueError("unsupported_startup: programmable eth_div requires wait and readback")
        if TypeAdapter(bool | None).validate_python(values.get("scan_mode")):
            return {"ratio": 1, **values}
        return values

    @model_validator(mode="after")
    def _scan_bypass(self):
        if self.scan_mode:
            self.ratio = 1
        return self
