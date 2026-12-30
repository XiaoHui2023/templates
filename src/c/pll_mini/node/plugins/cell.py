from typing import Literal

from ._cell import CellBehavior


class CellNode(CellBehavior):
    kind: Literal["cell"] = "cell"
