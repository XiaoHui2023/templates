from typing import Literal

from ._div_div import StartupIntegerDivider


class DivNNode(StartupIntegerDivider):
    kind: Literal["div_n"] = "div_n"
