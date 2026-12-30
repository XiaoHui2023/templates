from typing import Literal

from ._fixed_divider import FixedDivider


class Div2Node(FixedDivider):
    kind: Literal["div2"] = "div2"
    divisor = 2
