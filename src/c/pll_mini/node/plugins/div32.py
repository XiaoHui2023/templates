from typing import Literal

from ._fixed_divider import FixedDivider


class Div32Node(FixedDivider):
    kind: Literal["div32"] = "div32"
    divisor = 32
