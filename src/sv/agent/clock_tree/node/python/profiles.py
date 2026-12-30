from __future__ import annotations

from dataclasses import dataclass
import re

from reg_paths import validate_fixed_register_values

from .base import Tree

_SUFFIX = re.compile(r"[A-Za-z0-9_$]+")


@dataclass(frozen=True)
class ConfigurationProfile:
    function: str
    assignments: list[tuple[str, str, str]]


def compile_configurations(
        tree: Tree, configurations: dict[str, dict[str, dict[str, object]]],
) -> list[ConfigurationProfile]:
    """Validate independent profiles and fill resets needed when switching between them."""
    active_nodes = {node.name: node for node in tree.nodes_ordered}
    input_keys = {name: {source.input_key for source in sources}
                  for name, sources in tree.sv_sources_by_node.items()}
    used = {}
    profiles = {}
    for suffix, config in configurations.items():
        if suffix and not _SUFFIX.fullmatch(suffix):
            raise ValueError(f"CONFIG_SUFFIX: invalid suffix {suffix!r}")
        if unknown := config.keys() - active_nodes.keys():
            raise ValueError(f"CONFIG_NODE: configuration {suffix!r} references unknown or excluded nodes: {sorted(unknown)!r}")
        assignments = {}
        configured_nodes = []
        for name, node in active_nodes.items():
            try:
                configured = node.configured(config.get(name, {}))
                configured.validate_configuration(input_keys[name])
            except ValueError as exc:
                raise ValueError(f"configuration {suffix!r}, node {name!r}: {exc}") from exc
            configured_nodes.append(configured)
            for output in node.output_groups or [""]:
                structural = dict(node.assignments_for_output(output))
                access = node.sv_access(output)
                for field, value in configured.assignments_for_output(output):
                    if field not in structural:
                        assignments[access, field] = value
                        used[access, field] = node
        try:
            validate_fixed_register_values(configured_nodes)
        except ValueError as exc:
            raise ValueError(f"configuration {suffix!r}: {exc}") from exc
        profiles[suffix] = assignments

    result = []
    for suffix in sorted(profiles, key=bool):
        assigned = profiles[suffix]
        rows = [
            (access, field, assigned[access, field] if (access, field) in assigned else
             node.configuration_default(field))
            for (access, field), node in used.items()
        ]
        result.append(ConfigurationProfile("apply_config" + (f"_{suffix}" if suffix else ""), rows))
    return result
