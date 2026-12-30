from __future__ import annotations

from pathlib import Path
from typing import TypeAlias

from pydantic_core import PydanticCustomError

from .config import NodePluginConfig, NodePluginSettings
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
from .plugins.clock import ClockConfig
from .plugins.clockmux import ClockMuxConfig
from .plugins.div import DivConfig
from .plugins.div_n import DivNConfig
from .plugins.div_n16 import DivN16Config
from .plugins.div2 import Div2Config
from .plugins.div3 import Div3Config
from .plugins.div824 import Div824Config
from .plugins.dto_n import DtoNConfig
from .plugins.mux2 import Mux2Config
from .plugins.mux4 import Mux4Config
from .plugins.occ_clk_cell import OccClkCellConfig
from .plugins.pad_source import PadSourceConfig
from .plugins._families import DividerSettings, InverterSettings

PluginConfigType: TypeAlias = type[NodePluginConfig]
PluginSettingsType: TypeAlias = type[NodePluginSettings]

PLUGIN_CONFIGS: dict[str, PluginConfigType] = {
    "clock": ClockConfig,
    "clockmux": ClockMuxConfig,
    "div": DivConfig,
    "div_n": DivNConfig,
    "div_n16": DivN16Config,
    "div2": Div2Config,
    "div3": Div3Config,
    "div824": Div824Config,
    "dto_n": DtoNConfig,
    "mux2": Mux2Config,
    "mux4": Mux4Config,
    "occ_clk_cell": OccClkCellConfig,
    "pad_source": PadSourceConfig,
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

_RETIRED_FIELDS = {
    "low_power": "use explicit 'enabled' and gate 'open' targets; tree.low_power() is an SV operation",
    "check_duty": "duty support is owned by the output plugin; use the measurement request for a test-wide override",
    "max_sel": "MUX inputs come from 'source'; use 'sel' to select a specific input",
    "expected_activity": "route checking determines activity from the plugin and observed state",
    "fix_open": "use 'open: 1'",
    "fix_close": "use 'open: 0'",
    "fix_inverted": "use 'inverted: true'",
    **{f"unfix_{field}": f"omit '{field}' to leave it unconstrained"
       for field in ("freq", "enabled", "open", "ratio", "sel")},
}
_SV_PLUGINS = Path(__file__).resolve().parents[1] / "plugin"

def reject_retired_fields(values: dict[str, object], location: str = "") -> None:
    for field in sorted(values.keys() & _RETIRED_FIELDS.keys()):
        raise ValueError(f"RETIRED_CONFIG_FIELD: {location}{field!r}: {_RETIRED_FIELDS[field]}")

def plugin_for_kind(kind: str) -> PluginConfigType:
    plugin = PLUGIN_CONFIGS.get(kind)
    if plugin is None:
        raise PydanticCustomError("unknown_node_kind", "No node plugin registered for kind '{kind}'", {"kind": kind})
    if not (_SV_PLUGINS / f"{kind}.sv.j2").is_file():
        raise PydanticCustomError("missing_sv_plugin", "No same-name SV plugin for kind '{kind}'", {"kind": kind})
    return plugin


def parse_plugin_config(
    config_type: PluginConfigType, values: dict[str, object], overrides: dict[str, object] | None = None,
    *, strict: bool = False,
) -> NodePluginConfig:
    """Parse declared plugin fields from the flat node and optional output overrides."""
    fields = overrides if overrides is not None else values
    location = "'output_config' 中的 " if overrides is not None else ""
    reject_retired_fields(fields, location)
    if "frequence" in fields:
        raise ValueError(f"{location}'frequence' 已停用，请使用 'freq'")
    if "unfix_frequence" in fields:
        raise ValueError(f"{location}'unfix_frequence' 已停用；省略 'freq' 可不约束目标频率")
    return config_type.model_validate(values | overrides if overrides else values, strict=strict)


def parse_plugin_settings(scope: object, values: object) -> NodePluginSettings | None:
    """Validate only registered plugin settings scopes."""
    settings_type = PLUGIN_SETTINGS.get(scope) if isinstance(scope, str) else None
    if settings_type is None:
        return None
    return settings_type.model_validate(values)
