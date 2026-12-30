from typing import Literal

from ._div_div import StartupIntegerDivider


class DivNode(StartupIntegerDivider):
    kind: Literal["div"] = "div"
