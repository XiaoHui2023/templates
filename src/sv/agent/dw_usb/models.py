from pydantic import BaseModel, ConfigDict, Field


class Models(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_prefix: str = Field(
        "dw_usb_",
        pattern=r"^[A-Za-z_][A-Za-z0-9_$]*$",
        description="Prefix for generated SystemVerilog types and interfaces.",
    )
