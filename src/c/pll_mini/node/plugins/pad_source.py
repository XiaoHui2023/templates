from typing import Literal

from pydantic import model_validator

from ._source_pad import PadBehavior


class PadSourceNode(PadBehavior):
    kind: Literal["pad_source"] = "pad_source"

    @model_validator(mode="before")
    @classmethod
    def _external_only(cls, values):
        if isinstance(values, dict) and any(values.get(key) for key in ("source", "reg", "regs")):
            raise ValueError("PAD_SOURCE_BINDING: pad_source accepts no upstream or register binding")
        return values
