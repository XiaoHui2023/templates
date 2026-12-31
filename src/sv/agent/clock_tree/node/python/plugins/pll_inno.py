from __future__ import annotations

from pydantic import Field

from ._families import DualPllOutputSettings, PllConfig


class PllInnoConfig(PllConfig):
    """INNO PLL 配置。"""

    sv_type_parameters = ("pll_inno",)
    group_id: str | None = Field(default=None, description="共享配置组标识")
    topology_fields = frozenset({"group_id"})
    register_role_modes = {"lock": "status", **dict.fromkeys(
        ("pd", "postdiv1", "refdiv", "postdiv2", "fbdiv"), "sequence")}
    register_roles = tuple(register_role_modes)
    exclusive_control_roles = ("lock", "pd", "refdiv", "fbdiv")


class PllInnoSettings(DualPllOutputSettings):
    primary_group: str | int = "0"
