from typing import Literal

from pydantic import Field, model_validator

from node.ratio import QuotientNode


class Div32Node(QuotientNode):
    kind: Literal["div32"] = "div32"
    source: str = Field(min_length=1)
    ratio: Literal[32] = 32
    minimum_ratio = maximum_ratio = 32
    configured_maximum = None

    @model_validator(mode="before")
    @classmethod
    def _fixed_input(cls, values):
        if isinstance(values, dict):
            forbidden = {"ratio", "init_ratio", "unfix_ratio"} & values.keys()
            if forbidden:
                raise ValueError(f"DIV32_FIXED_RATIO: remove {sorted(forbidden)!r}")
            if any(values.get(key) for key in ("reg", "regs", "output_regs")):
                raise ValueError("DIV32_BINDING: div32 does not accept register bindings")
        return values
