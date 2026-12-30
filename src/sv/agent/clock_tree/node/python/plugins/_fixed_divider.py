from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import model_validator

from ..config import NodePluginConfig, require_registers

if TYPE_CHECKING:
    from ..base import Node


class FixedDividerConfig(NodePluginConfig):
    ratio_error_code: ClassVar[str] = "FIXED_DIVIDER_RATIO"

    @model_validator(mode="before")
    @classmethod
    def _reject_ratio_options(cls, values: Any) -> Any:
        if isinstance(values, dict):
            for field in ("ratio", "unfix_ratio"):
                if field in values:
                    raise ValueError(f"{cls.ratio_error_code}: remove {field!r}; the ratio is built into the plugin")
        return values

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if input_keys != {""}:
            raise ValueError(f"{node.kind!r} requires one upstream clock in 'source'")

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        require_registers(registers, ())
        return []
