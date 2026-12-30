from typing import Literal

from ._fixed_divider import FixedDivider


class Div824Node(FixedDivider):
    kind: Literal["div824"] = "div824"
    divisor = 824
