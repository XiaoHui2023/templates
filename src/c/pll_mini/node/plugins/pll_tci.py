from __future__ import annotations

from model.coefficient_search import Coefficient, CoefficientProblem, ScaledRate
from reg_paths import reg_key_to_c_ident
from registers.program import (
    WriteTemplate,
    WritePartTemplate,
    keys_slot_specs,
    unique_slot_specs_in_order,
    slot_id_for_reg_key,
    slot_param_name,
)

from node.validation import normalized_choice
from pydantic import field_validator

from typing import Literal
from load.regmodel import RegModelIndex

from pydantic import Field

from node.synthesis import SynthesizedNode


class PllTciNode(SynthesizedNode):
    plan_group = "pll"
    program_variant = "tci"
    function_prefix = "pll_mini_config_pll_"
    configuration_key = "pll_cfg"
    ready_key = "lock"
    frequency_rule = "pll_freq"
    constraint_fields = {"pll_freq": ("freq",), "fixed_freq": ("freq",)}
    reg_keys = frozenset(
        ("bwadj", "bypass", "clkf", "clkod", "clkr", "lock", "pwrdn", "reset")
    )

    kind: Literal["pll_tci"] = "pll_tci"
    pll_kind: Literal["tci"] = Field(default="tci", description="Device variant")

    def coefficient_problem(self, settings):
        return CoefficientProblem(
            {"clkf": Coefficient(1, 0xFFFFFFFF, (("clkf", 0), ("bwadj", 0)))},
            {"": ScaledRate("clkf")},
            dict(clkr=1, clkod=1, bypass=0, pwrdn=0, reset=0),
            exact=True,
        )

    def slot_specs(self, index):
        return (
            *keys_slot_specs(PLL_TCI_CTRL_KEYS, "tci_ctrl", self, index),
            *keys_slot_specs(PLL_TCI_DIV_KEYS, "tci_div", self, index),
        )

    def configuration_keys(self, cfg_by_freq):
        keys = set().union(*(cfg.keys() for cfg in cfg_by_freq.values()))
        return tuple(key for key in PLL_TCI_DIV_KEYS if key in keys)

    def write_templates(self, index):
        return _tci_write_templates(index, self)

    @field_validator("pll_kind", mode="before")
    @classmethod
    def _normalize_variant(cls, value):
        return normalized_choice(value, ("tci",), "pll_kind")


PLL_TCI_CTRL_KEYS = ("bypass", "pwrdn", "reset")

PLL_TCI_DIV_KEYS = ("clkod", "clkf", "clkr", "bwadj")


def _tci_write_templates(
    index: RegModelIndex,
    template_node: SynthesizedNode,
) -> tuple[WriteTemplate, ...]:
    slot_specs = unique_slot_specs_in_order(template_node.slot_specs(index))
    templates: list[WriteTemplate] = []

    def _append_field_write(key: str, value_expr: str, comment: str) -> None:
        sid = slot_id_for_reg_key(key, slot_specs)
        ref = index.resolve(
            template_node.regs[key],
            ctx=f"pll node {template_node.name!r} regs[{key!r}]",
        )
        templates.append(
            WriteTemplate(
                slot_param_name(sid),
                (
                    WritePartTemplate(
                        ref.effective_lsb,
                        ref.effective_width,
                        value_expr,
                        comment,
                    ),
                ),
                ref.reg.path,
                sid,
            )
        )

    for key, val in zip(PLL_TCI_CTRL_KEYS, (1, 0, 1), strict=True):
        comment = "bypass=1 pwrdn=0 reset=1" if key == "bypass" else key
        _append_field_write(key, str(val), comment)
    for key in PLL_TCI_DIV_KEYS:
        _append_field_write(key, reg_key_to_c_ident(key), key)
    _append_field_write("reset", "0", "reset release")
    _append_field_write("bypass", "0", "bypass off")
    return tuple(templates)
