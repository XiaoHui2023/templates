from typing import Literal

from ._cell import CellBehavior


class OccClockCellNode(CellBehavior):
    kind: Literal["occ_clk_cell"] = "occ_clk_cell"
