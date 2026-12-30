from typing import Literal

from ._mux import StartupMux


class Mux4Node(StartupMux):
    kind: Literal["mux4"] = "mux4"
    channels = 4
    minimum_sources = 2
