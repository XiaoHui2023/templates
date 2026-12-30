from __future__ import annotations

from pathlib import Path
from typing import TypeAlias

from pydantic_core import PydanticCustomError

from .config import NodePluginConfig, NodePluginSettings, OpaqueNodePluginSettings, OutputSettings
from .plugins.cell import CellConfig
from .plugins.clk import ClkConfig
from .plugins.clk_mux_3to3 import ClkMux3To3Config, ClkMux3To3Settings
from .plugins.eth_div import EthDivConfig
from .plugins.clk_div_with_clken import ClkDivWithClkenConfig, ClkDivWithClkenSettings
from .plugins.div_div import DivDivConfig, DivDivSettings
from .plugins.div32 import Div32Config
from .plugins.div_div_r import DivDivRConfig
from .plugins.div_dto import DivDtoConfig, DivDtoSettings
from .plugins.gate import GateConfig, GateSettings
from .plugins.inv import InvConfig
from .plugins.inv_cell import InvCellConfig
from .plugins.inv_mux import InvMuxConfig
from .plugins.mux import MuxConfig, MuxSettings
from .plugins.pll import PllNodeConfig
from .plugins.pll2 import Pll2NodeConfig
from .plugins import _pll_family
from .plugins.source import SourceNodeConfig
from .plugins.source_pad import SourcePadConfig
from .plugins._families import DividerSettings, InverterSettings

PluginConfigType: TypeAlias = type[NodePluginConfig]
PluginSettingsType: TypeAlias = type[NodePluginSettings]

PLUGIN_CONFIGS: dict[str, PluginConfigType] = {
    "cell": CellConfig,
    "clk": ClkConfig,
    "clk_mux_3to3": ClkMux3To3Config,
    "eth_div": EthDivConfig,
    "clk_div_with_clken": ClkDivWithClkenConfig,
    "div_div": DivDivConfig,
    "div_div_r": DivDivRConfig,
    "div32": Div32Config,
    "div_dto": DivDtoConfig,
    "gate": GateConfig,
    "inv": InvConfig,
    "inv_cell": InvCellConfig,
    "inv_mux": InvMuxConfig,
    "mux": MuxConfig,
    "pll": PllNodeConfig,
    "pll2": Pll2NodeConfig,
    "source": SourceNodeConfig,
    "source_pad": SourcePadConfig,
}

PLUGIN_SETTINGS: dict[str, PluginSettingsType] = {
    "mux": MuxSettings,
    "clk_mux_3to3": ClkMux3To3Settings,
    "clk_div_with_clken": ClkDivWithClkenSettings,
    "divider": DividerSettings,
    "div_div": DivDivSettings,
    "div_dto": DivDtoSettings,
    "gate": GateSettings,
    "inverter": InverterSettings,
    **_pll_family.PLUGIN_SETTINGS,
}

_RETIRED_FIELDS = {"frequence": "freq", "unfix_frequence": "unfix_freq"}
_SV_PLUGINS = Path(__file__).resolve().parents[1] / "plugin"

def plugin_for_kind(kind: str) -> PluginConfigType:
    plugin = PLUGIN_CONFIGS.get(kind)
    if plugin is None:
        raise PydanticCustomError("unknown_node_kind", "No node plugin registered for kind '{kind}'", {"kind": kind})
    if not (_SV_PLUGINS / f"{kind}.sv.j2").is_file():
        raise PydanticCustomError("missing_sv_plugin", "No same-name SV plugin for kind '{kind}'", {"kind": kind})
    return plugin


def parse_plugin_config(
    config_type: PluginConfigType, values: dict[str, object], overrides: dict[str, object] | None = None
) -> NodePluginConfig:
    """Parse declared plugin fields from the flat node and optional output overrides."""
    fields = overrides if overrides is not None else values
    for previous, current in _RETIRED_FIELDS.items():
        if previous in fields:
            location = "'output_config' 中的 " if overrides is not None else ""
            raise ValueError(f"{location}{previous!r} 已停用，请使用 {current!r}")
    if overrides:
        unknown = overrides.keys() - config_type.model_fields.keys()
        if unknown:
            raise ValueError(f"'output_config' 含未声明的插件字段 {sorted(unknown)!r}")
    return config_type.model_validate(values | overrides if overrides else values)


def parse_plugin_settings(scope: str, values: dict[str, object]) -> NodePluginSettings:
    """按显式注册表校验一个插件全局设置作用域。"""
    settings_type = PLUGIN_SETTINGS.get(scope, OpaqueNodePluginSettings)
    if "outputs" in values and not issubclass(settings_type, OutputSettings):
        raise ValueError(f"plugin {scope!r} does not support an outputs override")
    return settings_type.model_validate(values)
