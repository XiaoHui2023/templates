from __future__ import annotations

from pydantic import Field

from ..config import NodePluginSettings, RegisterRole
from ._families import DividerConfig


class DivDivConfig(DividerConfig):
    """整数分频器配置。"""

    register_roles = ("rst", "div")
    optional_register_roles = ("load",)
    register_role_modes = {"rst": "sequence", "load": "trigger"}

    def register_role(self, role: str, access: str) -> RegisterRole | None:
        if role == "div":
            return RegisterRole("steady", "ordered", f"({access}._resolved_ratio - 1)")
        return super().register_role(role, access)

    def fixed_register_value(self, role: str) -> int | None:
        if role == "div" and self.ratio is not None and self.ratio > 0:
            return self.ratio - 1
        return None


class DivDivSettings(NodePluginSettings):
    """整数分频器的寄存器与稳定等待设置。"""

    reg_high_means_reset: bool | None = None
    reset_on_config: bool | None = None
    settle_ns: int | None = Field(default=None, ge=0)
