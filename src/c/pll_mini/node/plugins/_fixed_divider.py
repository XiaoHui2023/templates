from typing import ClassVar

from pydantic import Field, model_validator

from node.ratio import QuotientNode


class FixedDivider(QuotientNode):
    divisor: ClassVar[int]
    minimum_ratio = 1
    configured_maximum = None
    source: str = Field(min_length=1)

    def intrinsic_ratio_limit(self):
        return self.divisor

    @model_validator(mode="before")
    @classmethod
    def _fixed_input(cls, values):
        if isinstance(values, dict):
            forbidden = {"ratio", "init_ratio", "unfix_ratio"} & values.keys()
            if forbidden:
                raise ValueError(f"FIXED_DIVIDER_RATIO: remove {sorted(forbidden)!r}")
            if any(values.get(key) for key in ("reg", "regs", "output_regs")):
                raise ValueError("FIXED_DIVIDER_BINDING: register bindings are not supported")
            return values | {"ratio": cls.divisor}
        return values
