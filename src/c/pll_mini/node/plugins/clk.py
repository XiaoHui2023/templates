from typing import Literal

from ._clk import ClockBehavior


class ClkNode(ClockBehavior):
    kind: Literal["clk"] = "clk"
