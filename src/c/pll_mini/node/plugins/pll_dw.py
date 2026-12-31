from __future__ import annotations

from model.coefficient_search import Coefficient, CoefficientProblem, ScaledRate
from reg_paths import reg_key_to_c_ident
from registers.program import (
    WriteTemplate,
    WritePartTemplate,
    slot_param_name,
)

from node.validation import normalized_choice
from pydantic import field_validator

from typing import Literal
from load.regmodel import RegModelIndex

from pydantic import Field

from node.synthesis import SynthesizedNode


class PllDwNode(SynthesizedNode):
    plan_group = "pll"
    program_variant = "dw"
    function_prefix = "pll_mini_config_pll_"
    configuration_key = "pll_cfg"
    ready_key = "lock"
    frequency_rule = "pll_freq"
    constraint_fields = {"pll_freq": ("freq",), "fixed_freq": ("freq",)}
    reg_keys = frozenset(
        (
            "bypass",
            "divvcop",
            "divvcor",
            "enp",
            "enr",
            "fbdiv",
            "lock",
            "p",
            "prediv",
            "pwron",
            "r",
            "reset",
            "shift",
        )
    )

    kind: Literal["pll_dw"] = "pll_dw"
    pll_kind: Literal["dw"] = Field(default="dw", description="Device variant")

    def coefficient_problem(self, settings):
        coefficients = {"fbdiv": Coefficient(1, 1023, (("fbdiv", 0),)),
                        "p": Coefficient(0, 7, (("p", 0),))}
        fixed = dict(prediv=0, reset=0, pwron=1, shift=0, bypass=0, divvcor=0, divvcop=0, enr=1, enp=1)
        if self.output_names:
            coefficients["r"] = Coefficient(0, 7, (("r", 0),))
            return CoefficientProblem(coefficients, {
                "0": ScaledRate("fbdiv", (("p", 1),), integer=False),
                "1": ScaledRate("fbdiv", (("r", 1),), integer=False),
            }, fixed, shared=("fbdiv",), relative_error=True)
        return CoefficientProblem(coefficients, {"": ScaledRate("fbdiv", (("p", 1),))}, fixed | {"r": 4})

    def slot_specs(self, index):
        reg_paths_order: list[str] = []
        keys_by_reg: dict[str, list[str]] = {}
        for key in PLL_DW_ORDER:
            ref = index.resolve(
                self.regs[key], ctx=f"pll self {self.name!r} regs[{key!r}]"
            )
            reg_path = ref.reg.path
            if reg_path not in keys_by_reg:
                reg_paths_order.append(reg_path)
                keys_by_reg[reg_path] = []
            keys_by_reg[reg_path].append(key)
        return tuple(
            (
                (f"dw_{idx}", tuple(keys_by_reg[reg_path]))
                for idx, reg_path in enumerate(reg_paths_order)
            )
        )

    def configuration_keys(self, cfg_by_freq):
        keys = set().union(*(cfg.keys() for cfg in cfg_by_freq.values()))
        return tuple(key for key in PLL_DW_ORDER if key in keys)

    def write_templates(self, index):
        return _dw_write_templates(index, self)

    @field_validator("pll_kind", mode="before")
    @classmethod
    def _normalize_variant(cls, value):
        return normalized_choice(value, ("dw",), "pll_kind")


PLL_DW_ORDER = (
    "fbdiv",
    "prediv",
    "reset",
    "pwron",
    "shift",
    "bypass",
    "divvcor",
    "r",
    "p",
    "divvcop",
    "enr",
    "enp",
)


def _dw_write_templates(
    index: RegModelIndex,
    template_node: SynthesizedNode,
) -> tuple[WriteTemplate, ...]:
    slot_specs = template_node.slot_specs(index)
    templates: list[WriteTemplate] = []
    for slot_id, keys in slot_specs:
        parts: list[WritePartTemplate] = []
        reg_path = ""
        for key in keys:
            ref = index.resolve(
                template_node.regs[key],
                ctx=f"pll node {template_node.name!r} regs[{key!r}]",
            )
            reg_path = ref.reg.path
            parts.append(
                WritePartTemplate(
                    ref.effective_lsb,
                    ref.effective_width,
                    reg_key_to_c_ident(key),
                    key,
                )
            )
        templates.append(
            WriteTemplate(
                slot_param_name(slot_id),
                tuple(parts),
                reg_path,
                slot_id,
            )
        )
    return tuple(templates)
