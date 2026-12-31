from __future__ import annotations

from ._families import PllConfig


class PllTciConfig(PllConfig):
    """TCI PLL 配置。"""

    sv_type_parameters = ("pll_tci",)
    register_role_modes = {"lock": "status", **dict.fromkeys(
        ("bypass", "pwrdn", "reset", "clkod", "clkf", "clkr", "bwadj"), "sequence")}
    register_roles = tuple(register_role_modes)
