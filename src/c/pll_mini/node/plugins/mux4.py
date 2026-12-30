from typing import Literal

from ._mux import BoundedMux


class Mux4Node(BoundedMux):
    kind: Literal["mux4"] = "mux4"
    channels = 4
    minimum_sources = 2
