from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import ValidationError, create_model

from .base import NodeBase
from .discovery import discover

@lru_cache(maxsize=None)
def specialize_schema(kind, backend, outputs):
    schema = create_model(f"{kind}_{backend.__name__}", __base__=backend,
                          kind=(Literal[kind], kind))
    schema.output_names = outputs
    return schema


PLUGIN_TYPES, PLUGIN_SETTINGS = discover(__package__ + ".plugins")
OUTPUT_SETTING_SCOPES = frozenset(scope for plugin in PLUGIN_TYPES.values()
                                  for scope in plugin.output_setting_scopes())


def parse_plugin_settings(values: dict[str, object]) -> dict[str, object]:
    """将插件设置分别交给各自的配置模型。"""
    result = {}
    for schema in PLUGIN_SETTINGS:
        result.update(
            schema.model_validate(
                {
                    key: value
                    for key, value in values.items()
                    if key in schema.model_fields
                }
            ).model_dump()
        )
    return result


def default_plugin_settings(**common):
    """为独立调用者提供插件默认设置。"""
    from types import SimpleNamespace

    return SimpleNamespace(**parse_plugin_settings({}), **common)


def node_plugin(name: str, item: dict) -> type[NodeBase]:
    if "kind" not in item:
        raise ValueError(f"missing_kind: nodes[{name!r}].kind is required")
    kind = item["kind"]
    plugin = PLUGIN_TYPES.get(kind) if isinstance(kind, str) else None
    if plugin is None:
        raise ValueError(f"unknown_kind: nodes[{name!r}].kind={kind!r}: no matching plugin")
    for field in ("output", "outputs"):
        if field in item:
            raise ValueError(f"plugin_owned_outputs: nodes[{name!r}].{field}: output ports belong to the plugin")
    return plugin


def _read_output_config(item: dict) -> dict:
    config = item.get("output_config")
    if not isinstance(config, dict):
        return item
    fields = {"freq", "enabled", "group_id"}
    return item | {"output_config": {
        port: {key: val for key, val in options.items() if key in fields}
        if isinstance(options, dict) else options
        for port, options in config.items()
    }}


def parse_node(name: str, item: object) -> NodeBase:
    """通过插件模型校验节点，并保留字段位置。

    Args:
        name: 节点字典键。
        item: 节点配置。

    Returns:
        已校验的插件实例。

    Raises:
        ValueError: 插件未注册或字段配置错误。
    """
    if not isinstance(item, dict):
        raise ValueError(f"nodes[{name!r}] 应为对象")
    node_type = node_plugin(name, item)
    item = _read_output_config(item)
    if not node_type.accepts_output_overrides:
        config = item.get("output_config", {})
        if isinstance(config, dict) and all(isinstance(v, dict) and not v for v in config.values()):
            item = {key: value for key, value in item.items() if key != "output_config"}
        for field in ("output_config", "output_regs"):
            if item.get(field):
                raise ValueError(f"unsupported_output_override: nodes[{name!r}].{field}")
    try:
        node_type, values = node_type.prepare_input(item, PLUGIN_TYPES)
        if values.get("kind") != item["kind"]:
            raise ValueError("a plugin cannot rewrite kind")
        return node_type.model_validate(values, context={"node_name": name})
    except ValidationError as exc:
        details = []
        for error in exc.errors():
            suffix = ".".join(str(part) for part in error["loc"])
            details.append(
                f"nodes[{name!r}]"
                + (f".{suffix}" if suffix else "")
                + f": {error['msg']}"
            )
        raise ValueError("\n".join(details)) from exc
    except ValueError as exc:
        raise ValueError(f"nodes[{name!r}]: {exc}") from exc
