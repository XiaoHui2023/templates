from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import PrivateAttr

from reg_paths import parse_reg_path

from ..config import NodePluginConfig
from ._families import PllConfig, PllSettings
from .pll_dw import PllDwConfig, PllDwSettings
from .pll_inno import PllInnoConfig
from .pll_sc import PllScConfig, PllScSettings
from .pll_tci import PllTciConfig

if TYPE_CHECKING:
    from ..base import Node


class SingleOutput:
    def normalize_outputs(self, outputs: list[str]) -> list[str]:
        if outputs:
            raise ValueError("'pll' has one default output; omit 'outputs'")
        return outputs


class SingleDwConfig(SingleOutput, PllDwConfig):
    pass


class SingleScConfig(SingleOutput, PllScConfig):
    pass


class SingleTciConfig(SingleOutput, PllTciConfig):
    pass


class NamedOutputs:
    def normalize_outputs(self, outputs: list[str]) -> list[str]:
        if len(outputs) != 2:
            raise ValueError("'pll2' requires exactly two named 'outputs'; declare both outputs on one node")
        return outputs

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if not node.out_paths.keys() <= set(node.outputs):
            raise ValueError("'pll2' 'out_paths' must name declared 'outputs'")
        left, right = node.outputs
        if left in node.out_paths and node.out_paths[left] == node.out_paths.get(right):
            raise ValueError(f"DUP_PLL_OUT_PATH: outputs {left!r} and {right!r} use the same observation path")
        if input_keys - {""}:
            raise ValueError("'pll2' takes one default reference clock, not numbered inputs")

    def port_paths_for_output(
        self, output: str, ports: list[tuple[str, str, str]]
    ) -> list[tuple[str, str, str]]:
        result = []
        for role, key, path in ports:
            if role == "out":
                if key == "default":
                    raise ValueError("'pll2' requires named 'out_paths', not 'out_path'")
                if key == output:
                    result.append((role, "default", path))
            elif role == "tap":
                raise ValueError("'pll2' uses 'out_paths', not 'path'")
            else:
                result.append((role, key, path))
        return result


class DualInnoConfig(NamedOutputs, PllInnoConfig):
    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        super().validate_node(node, input_keys)
        left, right = node.outputs
        bindings = [node.regs_for_output(output) for output in node.outputs]
        if not any(bindings):
            return
        if input_keys != {""}:
            raise ValueError("programmable INNO 'pll2' requires a reference clock")
        if not all(binding.keys() == set(self.register_roles) for binding in bindings):
            raise ValueError("programmable INNO needs complete bindings on both outputs")
        groups = [node.output_config.get(output, {}).get("group_id", self.group_id)
                  for output in node.outputs]
        if not all(isinstance(group, str) and group for group in groups) or groups[0] == groups[1]:
            raise ValueError("programmable INNO needs two distinct group IDs")
        specs = [{role: parse_reg_path(raw, ctx=f"{node.name}[{output}].{role}")
                  for role, raw in binding.items()}
                 for output, binding in zip(node.outputs, bindings)]
        for role in self.exclusive_control_roles:
            if specs[0][role] != specs[1][role]:
                raise ValueError(f"INNO outputs {left!r} and {right!r} must share {role!r}")
        for role in ("postdiv1", "postdiv2"):
            if any(sum(other == group[role] for fields in specs for other in fields.values()) != 1
                   for group in specs):
                raise ValueError(f"INNO {role!r} must belong to one output")

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        if registers and not self.group_id:
            raise ValueError("programmable INNO 'pll2' requires 'group_id' on each output")
        return super().binding_assignments(registers)


class DualDwConfig(NamedOutputs, PllDwConfig):
    _primary: str | None = PrivateAttr(default=None)

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        super().validate_node(node, input_keys)
        self._primary = node.outputs[0]
        if node.output_regs:
            raise ValueError("DW 'pll2' uses one shared 'regs' mapping, not 'output_regs'")
        if not node.regs and not node.reg:
            return
        if input_keys != {""}:
            raise ValueError("programmable DW 'pll2' requires one reference clock")
        configs = [dict(node.assignments_for_output(output)) for output in node.outputs]
        active = [cfg.get("enabled") != "0" for cfg in configs]
        if active[0] != active[1]:
            raise ValueError("programmable DW 'pll2' outputs must share the same enabled state")
        if active[0] and any(int(cfg.get("freq", "0")) <= 0 for cfg in configs):
            raise ValueError("enabled DW 'pll2' requires a positive frequency for each output")

    def owns_register_bindings(self, output: str) -> bool:
        return output == self._primary


_VARIANTS: dict[str, dict[str, tuple[str, type[NodePluginConfig]]]] = {
    "pll": {
        "DW": ("pll_dw", SingleDwConfig),
        "SC": ("pll_sc", SingleScConfig),
        "TCI": ("pll_tci", SingleTciConfig),
    },
    "pll2": {
        "DW": ("pll_dw", DualDwConfig),
        "INNO": ("pll_inno", DualInnoConfig),
    },
}


def resolve_variant(kind: str, values: dict[str, object]) -> tuple[str, type[NodePluginConfig]]:
    variants = _VARIANTS[kind]
    variant = values.get("pll_kind")
    if not isinstance(variant, str) or variant not in variants:
        raise ValueError(f"{kind!r} requires 'pll_kind' in {', '.join(variants)}; got {variant!r}")
    return variants[variant]


KIND_RESOLVERS = dict.fromkeys(_VARIANTS, resolve_variant)
INTERNAL_KINDS = {implementation for variants in _VARIANTS.values() for implementation, _ in variants.values()}
PLUGIN_SETTINGS = {"pll": PllSettings, "pll_dw": PllDwSettings, "pll_sc": PllScSettings}
