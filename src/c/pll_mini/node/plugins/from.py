from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictStr, ValidationInfo, field_validator

from diagnostics import field_error
from model.source_ref import checked_source_endpoint

from ..base import NodeBase


class FromNode(NodeBase):
    kind: Literal["from"] = "from"
    source: StrictStr | dict[StrictStr, StrictStr]
    outputs: list[StrictStr] = Field(default_factory=list)
    reg: object = None
    regs: object = None
    output_regs: object = None

    @field_validator("freq", "reg", "regs", "output_regs")
    @classmethod
    def _reject_configuration(cls, value, info: ValidationInfo):
        if value is not None:
            raise ValueError(f"{info.field_name} cannot be assigned to a virtual connection")
        return value

    @classmethod
    def virtual_outputs_from_config(cls, value) -> dict[str, str]:
        refs = cls.input_refs_from_config(value)
        outputs = value.get("outputs") if isinstance(value, dict) else value.outputs
        if outputs:
            return refs
        return {"": next(iter(refs.values()))} if len(refs) == 1 else {}

    def virtual_outputs(self) -> dict[str, str]:
        refs = self.virtual_outputs_from_config(self)
        location = ("nodes", self.name, "source")
        if not self.outputs:
            if len(refs) != 1:
                raise field_error(location, "clock_topology",
                                  "a single-output link needs exactly one source", self.source)
            return refs
        if set(self.outputs) != refs.keys() or len(self.outputs) != len(refs):
            raise field_error(location, "clock_topology",
                              "source keys must match the unique outputs", self.source)
        for index, output in enumerate(self.outputs):
            checked_source_endpoint(f"{self.name}[{output}]", ("nodes", self.name, "outputs", index))
        return refs
