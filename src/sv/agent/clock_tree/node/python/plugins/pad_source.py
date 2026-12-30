from __future__ import annotations

from typing import TYPE_CHECKING

from ..config import require_registers
from .source_pad import SourcePadConfig

if TYPE_CHECKING:
    from ..base import Node


class PadSourceConfig(SourcePadConfig):
    """External PAD clock source."""

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if input_keys:
            raise ValueError("PAD_SOURCE_UPSTREAM: 'pad_source' does not accept an upstream 'source'")

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        require_registers(registers, ())
        return []
