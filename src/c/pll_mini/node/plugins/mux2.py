from typing import Literal

from ._mux import BoundedMux


class Mux2Node(BoundedMux):
    kind: Literal["mux2"] = "mux2"
    channels = 2
    minimum_sources = 1
