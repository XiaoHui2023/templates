from pydantic import BaseModel, ConfigDict, Field


class Models(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_prefix: str = Field(
        "dw_usb_",
        pattern=r"^[A-Za-z_][A-Za-z0-9_$]*$",
        description="Prefix for generated SystemVerilog types.",
    )

    reset_us: int = Field(50, strict=True, ge=1, le=0xFFFFFFFF, description="根端口复位保持时间，单位为微秒。")
    recovery_us: int = Field(10, strict=True, ge=0, le=0xFFFFFFFF, description="释放复位后的等待时间，单位为微秒。")
