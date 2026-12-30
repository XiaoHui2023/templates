from typing import Literal

from ._fixed_divider import FixedDivider


class Div3Node(FixedDivider):
    kind: Literal["div3"] = "div3"
    divisor = 3
