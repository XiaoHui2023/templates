from __future__ import annotations

from ._fixed_divider import FixedDividerConfig


class Div32Config(FixedDividerConfig):
    """A hardwired divide-by-32 with one clock input."""

    ratio_error_code = "DIV32_FIXED_RATIO"
