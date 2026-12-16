from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from pydantic_core import InitErrorDetails, PydanticCustomError

from .base import NodeBase
from .discovery import discover

PLUGIN_TYPES, PLUGIN_SETTINGS = discover(__package__ + ".plugins")
INPUT_FORMS = {}
for _canonical, _plugin in PLUGIN_TYPES.items():
    for _form in _plugin.input_forms:
        INPUT_FORMS.setdefault(_form.kind, []).append((_canonical, _form))


def parse_plugin_settings(values: dict[str, object]) -> dict[str, object]:
    """将插件设置分别交给各自的配置模型。"""
    allowed = {key for schema in PLUGIN_SETTINGS for key in schema.model_fields}
    unknown = set(values) - allowed
    if unknown:
        raise ValueError(f"settings 未注册配置字段: {sorted(unknown)}")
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


def normalize_node_item(item: dict[str, Any]) -> dict[str, Any]:
    """按注册表转换节点别名，保留显式填写的配置。"""
    while True:
        kind = item.get("kind")
        matches = [
            (form, result)
            for canonical, form in (
                INPUT_FORMS.get(kind, ()) if isinstance(kind, str) else ()
            )
            if (result := form.normalize(item, canonical)) is not None
        ]
        if not matches:
            return item
        if len(matches) > 1:
            raise ValueError(f"ambiguous plugin input: {item!r}")
        form, item = matches[0]
        if not form.target_kind:
            return item


def _input_issue(field: str, code: str, message: str, value: object) -> InitErrorDetails:
    return InitErrorDetails(
        type=PydanticCustomError(code, "{message}", {"message": message}),
        loc=(field,),
        input=value,
    )


def parse_node(name: str, item: object, *, normalized: bool = False) -> NodeBase:
    """Validate one node, retaining its plugin's field paths."""
    if not isinstance(item, dict):
        raise ValidationError.from_exception_data(
            "Node", [InitErrorDetails(type="dict_type", input=item)]
        )
    values = item if normalized else normalize_node_item(item)
    kind = values.get("kind")
    if not isinstance(kind, str) or not kind.strip():
        raise ValidationError.from_exception_data("Node", [
            _input_issue("kind", "node_kind_type", "expected a nonempty string", kind)
        ])
    node_type = PLUGIN_TYPES.get(kind)
    if node_type is None:
        selectors: dict[str, set[str]] = {}
        for _, form in INPUT_FORMS.get(kind, ()):
            if form.field:
                selectors.setdefault(form.field, set()).update(form.values)
        if not selectors:
            raise ValidationError.from_exception_data("Node", [
                _input_issue("kind", "unknown_node_kind",
                             f"unknown kind {kind!r}; registered kinds: {', '.join(sorted(PLUGIN_TYPES))}",
                             kind)
            ])
        details = []
        for field, choices in selectors.items():
            value = values.get(field)
            if field not in values:
                code = "missing_node_discriminator"
                reason = "missing discriminator"
            elif not isinstance(value, str) or not value.strip():
                code = "node_discriminator_type"
                reason = "expected a nonempty string"
            else:
                code = "unsupported_node_discriminator"
                reason = f"unsupported discriminator {value!r}"
            details.append(
                _input_issue(field, code, f"{reason} for {kind!r}; choices: {', '.join(sorted(choices))}", value)
            )
        raise ValidationError.from_exception_data("Node", details)
    return node_type.model_validate(values, context={"node_name": name})
