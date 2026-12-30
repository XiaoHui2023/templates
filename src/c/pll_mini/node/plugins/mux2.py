from typing import Literal

from ._mux import StartupMux


class Mux2Node(StartupMux):
    kind: Literal["mux2"] = "mux2"
    channels = 2
    minimum_sources = 1
