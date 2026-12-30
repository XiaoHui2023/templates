from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import model_validator

from ..config import sv_literal
from ._families import DividerConfig

if TYPE_CHECKING:
    from ..base import Node


class DivDivRConfig(DividerConfig):
    """固定分频器配置。"""


class Div32Config(DivDivRConfig):
    """A hardwired divide-by-32 with one clock input."""

    ratio: ClassVar[int] = 32
    unfix_ratio: ClassVar[None] = None

    @model_validator(mode="before")
    @classmethod
    def _reject_ratio_options(cls, values: Any) -> Any:
        if isinstance(values, dict):
            for field in ("ratio", "unfix_ratio"):
                if field in values:
                    raise ValueError(f"DIV32_FIXED_RATIO: remove {field!r}; the ratio is fixed at {cls.ratio}")
        return values

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if input_keys != {""}:
            raise ValueError("'div32' requires one upstream clock in 'source'")

    def sv_assignments(self) -> list[tuple[str, str]]:
        return [*super().sv_assignments(), ("ratio", sv_literal(self.ratio))]


def resolve_div32(_kind: str, _values: dict[str, object]) -> tuple[str, type[Div32Config]]:
    return "div_div_r", Div32Config
