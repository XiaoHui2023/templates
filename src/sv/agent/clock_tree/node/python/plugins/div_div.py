from __future__ import annotations

from pydantic import Field, model_validator

from schema_error import field_error
from ..config import NodePluginSettings
from ._families import DividerConfig


class DivDivConfig(DividerConfig):
    """整数分频器配置。"""

    register_roles = ("rst", "div")
    optional_register_roles = ("load",)
    max_ratio: int | None = Field(default=None, ge=1, le=1 << 30, strict=True)

    @model_validator(mode="after")
    def validate_fixed_ratio(self):
        if self.max_ratio is not None and self.ratio is not None and not self.unfix_ratio:
            if self.ratio > self.max_ratio:
                raise field_error(("ratio",), "ratio_range", f"ratio must not exceed {self.max_ratio}", self.ratio)
        return self

    def register_encoding(self, role: str, access: str) -> str | None:
        """返回分频字段的 N-1 编码。"""
        return f"({access}._resolved_ratio - 1)" if role == "div" else None


class DivDivSettings(NodePluginSettings):
    """整数分频器的寄存器与稳定等待设置。"""

    reg_high_means_reset: bool | None = None
    reset_on_config: bool | None = None
    settle_ns: int | None = Field(default=None, ge=0)
