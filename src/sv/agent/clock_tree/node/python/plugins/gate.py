from __future__ import annotations

from pydantic import Field

from ..config import NodePluginConfig, NodePluginSettings, RegisterRole, require_registers


class GateConfig(NodePluginConfig):
    """门控器配置。"""

    open: int | None = Field(default=None, description="正数打开，零关闭，负数由约束决定")
    profile_defaults = {"open": -1, "unfix_open": True}

    def register_role(self, role: str, access: str) -> RegisterRole | None:
        if role == "reg":
            return RegisterRole("steady", "merge", f"({access}._resolved_open ^ !{access}.REG_HIGH_MEANS_OPEN)")
        return super().register_role(role, access)

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        """检查门控寄存器或固定电平。"""
        if registers:
            require_registers(registers, ("reg",))
            return [("unfix_open", "1'b0")] if self.open in (0, 1) else []
        if self.open not in (0, 1):
            raise ValueError("缺少 'reg'；固定门控需要 'open: 0' 或 'open: 1'")
        return [("_hardwired", "1'b1"), ("unfix_open", "1'b0")]


class GateSettings(NodePluginSettings):
    """门控寄存器极性设置。"""

    reg_high_means_open: bool | None = None
