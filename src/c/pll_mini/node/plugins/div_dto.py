from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from node.validation import normalized_choice
from ._div_dto import DtoDivider


class DivDtoNode(DtoDivider):
    kind: Literal["div_dto"] = "div_dto"
    div_kind: Literal["dto", "dto_n"] = "dto"

    @field_validator("div_kind", mode="before")
    @classmethod
    def _normalize_variant(cls, value):
        return normalized_choice(value, ("dto", "dto_n"), "div_kind")


class DtoSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dto_reg_high_means_reset: bool = Field(
        False, description="为真时 dto 的 rst 写 1 表示复位；为假时写 0 表示复位。"
    )


SETTINGS = (DtoSettings,)
