from typing import Literal

from ._mux import MuxBehavior


class MuxNode(MuxBehavior):
    kind: Literal["mux"] = "mux"
