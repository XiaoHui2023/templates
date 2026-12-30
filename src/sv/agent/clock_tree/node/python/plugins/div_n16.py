from __future__ import annotations

from pydantic import Field

from reg_paths import parse_reg_path

from .div_div import DivDivConfig

DIV_WIDTH = 16


class DivN16Config(DivDivConfig):
    """Integer divider with a 16-bit N-1 field."""

    ratio: int | None = Field(default=None, ge=1, le=1 << DIV_WIDTH)

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        assignments = super().binding_assignments(registers)
        if registers:
            spec = parse_reg_path(registers["div"], ctx="'div_n16' div field")
            if spec.width is not None and spec.width != DIV_WIDTH:
                raise ValueError(f"DIV_N16_WIDTH: 'div' binding must be {DIV_WIDTH} bits")
        return assignments
