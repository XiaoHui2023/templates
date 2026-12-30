from __future__ import annotations

from pydantic import Field, model_validator

from schema_error import ERR

from ..config import NodePluginConfig


class ClkConfig(NodePluginConfig):
    """时钟端点配置。"""

    freq: int | None = Field(default=None, description="打开时的目标频率，单位为 Hz")
    enabled: int | None = Field(default=None, description="正数打开，零关闭，负数由约束决定")
    low_power: bool | None = Field(default=None, description="低功耗时优先关闭")
    stable: bool | None = Field(default=None, description="标记为稳定时钟")
    check_duty: bool | None = Field(default=None, description="是否检查占空比")
    unfix_freq: bool | None = Field(default=None, description="解除频率固定约束")
    unfix_enabled: bool | None = Field(default=None, description="解除使能固定约束")
    profile_defaults = {"freq": -1, "enabled": -1, "low_power": False, "stable": False,
                        "check_duty": True, "unfix_freq": False, "unfix_enabled": False}

    @model_validator(mode="after")
    def _normalize_enabled(self) -> "ClkConfig":
        """频率或稳定属性默认开启，保留显式开关。"""
        if self.enabled is None and (self.stable or (self.freq is not None and self.freq > 0)):
            self.enabled = 1
        if self.stable:
            if self.enabled <= 0:
                raise ValueError(f"{ERR.field('stable')} 为 true 时 {ERR.field('enabled')} 必须大于 0")
        return self
