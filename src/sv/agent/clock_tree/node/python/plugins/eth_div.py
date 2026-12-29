from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from ..config import ExternalKey
from ._families import DividerConfig

if TYPE_CHECKING:
    from ..base import Node


class EthDivConfig(DividerConfig):
    """A divide-by-(code+1) clock with externally selected scan bypass."""

    ratio: int | None = Field(default=None, ge=1, le=64)
    scan_mode: bool | None = None
    external_ratio: ExternalKey | None = None
    external_scan: ExternalKey | None = None
    register_roles = ("div",)

    def normalize_outputs(self, outputs: list[str]) -> list[str]:
        if outputs:
            raise ValueError("'eth_div' has one clock output; the enable pulse is not a clock")
        return outputs

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if input_keys != {""}:
            raise ValueError("'eth_div' requires one upstream clock in 'source'")

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        if self.scan_mode is not None and self.external_scan is not None:
            raise ValueError("'scan_mode' and 'external_scan' cannot be combined")
        if self.external_ratio is not None:
            if registers or self.ratio is not None or self.unfix_ratio or self.scan_mode:
                raise ValueError("'external_ratio' cannot be combined with fixed ratio, fixed scan bypass or a register")
            return [("_hardwired", "1'b1")]
        if self.scan_mode and registers:
            raise ValueError("'eth_div' scan bypass is an external scenario; omit the programming binding")
        if self.scan_mode and self.ratio is None and not self.unfix_ratio:
            return [("ratio", "1"), ("_hardwired", "1'b1")]
        return super().binding_assignments(registers)

    def register_encoding(self, role: str, access: str) -> str | None:
        return f"({access}._programmed_ratio - 1)" if role == "div" else None
