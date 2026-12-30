from typing import Literal

from ._div_dto import DtoDivider
from ._startup import apply_startup_value


class DtoNNode(DtoDivider):
    kind: Literal["dto_n"] = "dto_n"
    minimum_ratio = 1
    configured_maximum = None

    @classmethod
    def prepare_input(cls, values, plugins):
        if not values.get("regs") and values.get("ratio") is None:
            raise ValueError("DTO_RATIO_MISSING: provide a fixed ratio or register bindings")
        return cls, apply_startup_value(values, "ratio", "regs")
