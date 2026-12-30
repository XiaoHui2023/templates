from typing import Literal

from ._mux import BoundedMux


class ClockMuxNode(BoundedMux):
    kind: Literal["clockmux"] = "clockmux"
    channels = 2
    minimum_sources = 2
