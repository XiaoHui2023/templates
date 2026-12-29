from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator


Cycles = Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]


class ChannelTiming(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["inherit", "fixed", "uniform"] = "inherit"
    cycles: Cycles | None = None
    min_cycles: Cycles | None = None
    max_cycles: Cycles | None = None

    @model_validator(mode="after")
    def validate_mode(self) -> "ChannelTiming":
        """校验模式要求的周期参数。

        Returns:
            校验后的通道设置。

        Raises:
            ValueError: 周期参数与模式不匹配或区间顺序无效。
        """
        if self.mode == "inherit" and self.model_fields_set - {"mode"}:
            raise ValueError("inherit accepts no cycle settings")
        if self.mode == "fixed" and (
            self.cycles is None or self.model_fields_set - {"mode", "cycles"}
        ):
            raise ValueError("fixed requires only cycles")
        if self.mode == "uniform" and (
            self.min_cycles is None
            or self.max_cycles is None
            or self.min_cycles > self.max_cycles
            or self.model_fields_set - {"mode", "min_cycles", "max_cycles"}
        ):
            raise ValueError("uniform requires min_cycles <= max_cycles")
        return self

    @computed_field
    @property
    def bounds(self) -> tuple[int, int]:
        """返回 SV 使用的闭区间，继承用一对 -1 表示。"""
        if self.cycles is not None:
            return self.cycles, self.cycles
        if self.min_cycles is not None and self.max_cycles is not None:
            return self.min_cycles, self.max_cycles
        return -1, -1


class Timing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    arready: ChannelTiming = Field(default_factory=ChannelTiming, description="读地址握手等待周期。")
    rvalid: ChannelTiming = Field(default_factory=ChannelTiming, description="读数据有效信号延迟周期。")


class Models(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_prefix: str = Field(
        "axi_vip_",
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
        description="生成的类型名前缀，建议以下划线结尾。",
    )
    timing: Timing = Field(default_factory=Timing, description="从端读通道时序。")
