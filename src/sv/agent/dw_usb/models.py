from typing import Literal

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

    poll_limit: int = Field(1000, strict=True, ge=1, le=0xFFFFFFFF, description="寄存器最多轮询次数。")
    poll_us: int = Field(1, strict=True, ge=1, le=0xFFFFFFFF, description="轮询间隔，单位为微秒。")
    max_transfer_bytes: int = Field(65535, strict=True, ge=1, le=0x7FFFF, description="单次传输的软件字节上限。")

    fs_ep0_packet_bytes: Literal[8, 16, 32, 64] = Field(64, description="全速 EP0 最大包长，单位为字节。")
