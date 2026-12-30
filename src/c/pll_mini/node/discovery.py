from __future__ import annotations

from importlib import import_module
from pkgutil import iter_modules

from pydantic import BaseModel

from .base import NodeBase


def discover(
    package: str,
) -> tuple[dict[str, type[NodeBase]], tuple[type[BaseModel], ...]]:
    """Discover local plugins; imports must not require a partially built registry."""
    namespace = import_module(package)
    plugins = {}
    settings = []
    for entry in sorted(iter_modules(namespace.__path__), key=lambda item: item.name):
        if entry.name.startswith("_"):
            continue
        module = import_module(f"{package}.{entry.name}")
        owned = [
            value
            for value in vars(module).values()
            if isinstance(value, type)
            and issubclass(value, NodeBase)
            and value is not NodeBase
            and value.__module__ == module.__name__
        ]
        if len(owned) != 1:
            raise ValueError(f"{module.__name__}: exactly one owned node is required")
        plugin = owned[0]
        kind = plugin.model_fields["kind"].default
        if kind != entry.name or kind in plugins:
            raise ValueError(
                f"{module.__name__}: missing or duplicate plugin kind {kind!r}"
            )
        plugins[kind] = plugin
        for schema in getattr(module, "SETTINGS", ()):
            if (
                not isinstance(schema, type)
                or not issubclass(schema, BaseModel)
                or schema.__module__ != module.__name__
            ):
                raise ValueError(
                    f"{module.__name__}: settings must be owned validation models"
                )
            duplicates = set(schema.model_fields).intersection(
                key for previous in settings for key in previous.model_fields
            )
            if duplicates:
                raise ValueError(
                    f"{module.__name__}: duplicate settings fields {sorted(duplicates)}"
                )
            settings.append(schema)
    return plugins, tuple(settings)
