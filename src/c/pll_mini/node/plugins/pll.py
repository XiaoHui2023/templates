from typing import Literal

from node.base import NodeBase
from node.registry import specialize_schema


class PllNode(NodeBase):
    kind: Literal["pll"] = "pll"
    source: str = ""

    @classmethod
    def prepare_input(cls, values, plugins):
        variant = values.get("pll_kind")
        backend = {"DW": "pll_dw", "SC": "pll_sc", "TCI": "pll_tci"}.get(
            variant.upper() if isinstance(variant, str) else ""
        )
        if backend is None:
            raise ValueError("pll_kind must be DW, SC or TCI; use pll2 for INNO")
        if any(values.get(key) for key in ("reg", "output_config", "output_regs")):
            raise ValueError("pll uses the scalar freq and node-level regs")
        if values.get("enabled") not in (None, 1):
            raise ValueError("pll_mini only models enabled PLLs")
        return specialize_schema(cls.model_fields["kind"].default, plugins[backend], ()), values
