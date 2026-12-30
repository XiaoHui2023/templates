from typing import Literal

from ._clk import ClockBehavior


class ClockNode(ClockBehavior):
    kind: Literal["clock"] = "clock"
