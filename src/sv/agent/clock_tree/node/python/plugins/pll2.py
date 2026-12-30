from __future__ import annotations

from ..config import NodePluginConfig
from ._pll_family import DualDwConfig, DualInnoConfig, variant_config


class Pll2NodeConfig(NodePluginConfig):
    """Dual-output PLL plugin."""

    @classmethod
    def configuration_type(cls, values: dict[str, object]) -> type[NodePluginConfig]:
        return variant_config(values, {"DW": DualDwConfig, "INNO": DualInnoConfig})
