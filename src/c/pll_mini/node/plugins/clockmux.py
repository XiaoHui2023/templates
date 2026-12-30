from typing import Literal

from ._mux import StartupMux


class ClockMuxNode(StartupMux):
    kind: Literal["clockmux"] = "clockmux"
    channels = 2
    minimum_sources = 2
