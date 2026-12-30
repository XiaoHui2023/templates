from __future__ import annotations

from ..config import NodePluginConfig
from ._pll_family import variant_config
from .pll_dw import PllDwConfig
from .pll_sc import PllScConfig
from .pll_tci import PllTciConfig


class PllNodeConfig(NodePluginConfig):
    """Single-output PLL plugin."""

    @classmethod
    def configuration_type(cls, values: dict[str, object]) -> type[NodePluginConfig]:
        return variant_config(values, {"DW": PllDwConfig, "SC": PllScConfig, "TCI": PllTciConfig})
