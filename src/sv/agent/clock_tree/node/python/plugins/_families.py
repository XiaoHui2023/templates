from __future__ import annotations

from typing import ClassVar

from pydantic import Field

from ..config import NodePluginConfig, NodePluginSettings, OutputSettings, RegisterRole, require_registers


class SourceConfig(NodePluginConfig):
    """时钟源的频率配置。"""

    freq: int | None = Field(default=None, description="输出目标频率，单位为 Hz")
    profile_defaults = {"freq": 0}


class PllConfig(NodePluginConfig):
    """PLL 的频率与开关配置。"""

    freq: int | None = Field(default=None, description="输出目标频率，单位为 Hz")
    enabled: int | None = Field(default=None, description="正数打开，零关闭，负数由约束决定")
    profile_defaults = {"freq": 0, "enabled": -1}
    register_roles: ClassVar[tuple[str, ...]] = ()

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        """检查完整控制字段或外部固定频率。"""
        if registers:
            require_registers(registers, self.register_roles)
            return []
        if self.enabled != 0 and (self.freq is None or self.freq <= 0):
            raise ValueError("缺少 PLL 寄存器；外部固定时钟需要正频率或明确关闭")
        return [("_hardwired", "1'b1")]


class DualPllOutputSettings(OutputSettings):
    output_ports = ("0", "1")


class PllSettings(NodePluginSettings):
    """全部 PLL 共享的运行时设置。"""

    lock_timeout_us: int | None = Field(default=None, ge=1)


class DividerConfig(NodePluginConfig):
    """分频器的通用配置。"""

    ratio: int | None = Field(default=None, description="目标分频比")
    profile_defaults = {"ratio": -1, "unfix_ratio": True}
    register_roles: ClassVar[tuple[str, ...]] = ()
    optional_register_roles: ClassVar[tuple[str, ...]] = ()

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        """检查可编程分频字段或固定分频比。"""
        if registers:
            require_registers(registers, self.register_roles, self.optional_register_roles)
            return [("unfix_ratio", "1'b0")] if self.ratio is not None and self.ratio > 0 else []
        if self.ratio is None or self.ratio <= 0:
            raise ValueError("缺少分频寄存器；固定分频需要正数 'ratio'")
        return [("_hardwired", "1'b1"), ("unfix_ratio", "1'b0")]


class DividerSettings(NodePluginSettings):
    """分频器共享的频率检查设置。"""

    freq_tolerance: float | None = Field(default=None, gt=0.0, lt=1.0)


class InverterConfig(NodePluginConfig):
    """反相器的通用配置。"""

    inverted: bool | None = Field(default=None, description="是否输出反相信号")
    profile_defaults = {"_configured_inverted": -1, "_fixed_inverted": False}

    def register_role(self, role: str, access: str) -> RegisterRole | None:
        if role == "reg":
            return RegisterRole("steady", "merge", f"({access}.inverted ^ !{access}.REG_HIGH_MEANS_INVERTED)")
        return super().register_role(role, access)

    def sv_assignments(self) -> list[tuple[str, str]]:
        # Fixed and programmable polarities use different generated members.
        return []

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        """检查可编程极性或固定反相状态。"""
        if registers:
            require_registers(registers, ("reg",))
            return [] if self.inverted is None else [("_configured_inverted", str(int(self.inverted)))]
        return [("_hardwired", "1'b1"), ("_fixed_inverted", "1'b0" if self.inverted is False else "1'b1")]


class InverterSettings(NodePluginSettings):
    """反相器共享的寄存器极性与等待设置。"""

    reg_high_means_inverted: bool | None = None
    settle_ns: int | None = Field(default=None, ge=0)
