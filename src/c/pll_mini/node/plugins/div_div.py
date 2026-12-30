from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from node.validation import normalized_choice
from ._div_div import IntegerDivider


class DivDivNode(IntegerDivider):
    kind: Literal["div_div"] = "div_div"
    div_kind: Literal["div", "div_n"] = "div"

    @field_validator("div_kind", mode="before")
    @classmethod
    def _normalize_variant(cls, value):
        return normalized_choice(value, ("div", "div_n"), "div_kind")


class DivSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    div_reg_high_means_reset: bool = Field(
        False, description="为真时 div 的 rst 写 1 表示复位；为假时写 0 表示复位。"
    )


SETTINGS = (DivSettings,)
