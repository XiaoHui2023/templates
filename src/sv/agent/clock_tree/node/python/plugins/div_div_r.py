from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from ..config import sv_literal
from ._families import DividerConfig

if TYPE_CHECKING:
    from ..base import Node


class DivDivRConfig(DividerConfig):
    """固定分频器配置。"""


class Div32Config(DivDivRConfig):
    """A hardwired divide-by-32 with one clock input."""

    ratio: Literal[32] = 32
    unfix_ratio: Literal[False] | None = None

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if input_keys != {""}:
            raise ValueError("'div32' requires one upstream clock in 'source'")

    def sv_assignments(self) -> list[tuple[str, str]]:
        values = dict(super().sv_assignments())
        values.setdefault("ratio", sv_literal(self.ratio))
        return list(values.items())


def resolve_div32(_kind: str, _values: dict[str, object]) -> tuple[str, type[Div32Config]]:
    return "div_div_r", Div32Config
