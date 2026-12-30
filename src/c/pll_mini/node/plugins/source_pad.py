from typing import Literal

from ._source_pad import PadBehavior


class PadNode(PadBehavior):
    kind: Literal["source_pad"] = "source_pad"
