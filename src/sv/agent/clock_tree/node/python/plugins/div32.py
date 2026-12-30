from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import model_validator

from ..config import NodePluginConfig, require_registers

if TYPE_CHECKING:
    from ..base import Node


class Div32Config(NodePluginConfig):
    """A hardwired divide-by-32 with one clock input."""

    @model_validator(mode="before")
    @classmethod
    def _reject_ratio_options(cls, values: Any) -> Any:
        if isinstance(values, dict):
            for field in ("ratio", "unfix_ratio"):
                if field in values:
                    raise ValueError(f"DIV32_FIXED_RATIO: remove {field!r}; div32 has a fixed ratio")
        return values

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if input_keys != {""}:
            raise ValueError("'div32' requires one upstream clock in 'source'")

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        require_registers(registers, ())
        return []
