from typing import Literal

from ._div_div import StartupIntegerDivider


class DivN16Node(StartupIntegerDivider):
    kind: Literal["div_n16"] = "div_n16"
