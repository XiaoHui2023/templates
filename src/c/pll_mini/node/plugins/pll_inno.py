from __future__ import annotations

from model.coefficient_search import Coefficient, CoefficientProblem, ScaledRate
from reg_paths import reg_key_to_c_ident
from registers.program import (
    WriteTemplate,
    WritePartTemplate,
    keys_slot_specs,
    group_reg_write_templates,
    slot_param_name,
)

from node.validation import normalized_choice
from pydantic import field_validator

from typing import Literal
from load.regmodel import RegModelIndex

from pydantic import Field

from node.synthesis import SynthesizedNode


class PllInnoNode(SynthesizedNode):
    plan_group = "pll"
    program_variant = "inno"
    function_prefix = "pll_mini_config_pll_"
    configuration_key = "pll_cfg"
    ready_key = "lock"
    frequency_rule = "pll_freq"
    constraint_fields = {"pll_freq": ("freq",), "fixed_freq": ("freq",)}
    output_names = ("0", "1")
    published_ports = output_names
    reg_keys = frozenset(
        (
            "fbdiv",
            "lock",
            "pd",
            "postdiv1[0]",
            "postdiv1[1]",
            "postdiv2[0]",
            "postdiv2[1]",
            "refdiv",
        )
    )

    kind: Literal["pll_inno"] = "pll_inno"
    pll_kind: Literal["inno"] = Field(default="inno", description="Device variant")

    def coefficient_problem(self, settings):
        coefficients = {
            "refdiv": Coefficient(1, 63, (("refdiv", 0),)),
            "fbdiv": Coefficient(8, 4095, (("fbdiv", 0),), frozenset({11})),
        }
        rates = {}
        for group in self.output_groups:
            p1, p2 = f"postdiv1_{group}", f"postdiv2_{group}"
            p1_role, p2_role = inno_postdiv_reg_keys(group)
            coefficients[p1] = Coefficient(1, 7, ((p1_role, -1),))
            coefficients[p2] = Coefficient(1, 7, ((p2_role, -1),))
            rates[group] = ScaledRate("fbdiv", (("refdiv", 0), (p1, 0), (p2, 0)))
        return CoefficientProblem(coefficients, rates, {"pd": 0}, shared=("refdiv", "fbdiv"))

    def slot_specs(self, index):
        specs: list[tuple[str, tuple[str, ...]]] = [
            ("inno_pd", ("pd",)),
            *keys_slot_specs(("refdiv", "fbdiv"), "inno_div", self, index),
        ]
        for group_id in self.output_groups:
            p1_key, p2_key = inno_postdiv_reg_keys(group_id)
            specs.extend(
                keys_slot_specs(
                    (p1_key, p2_key), f"inno_postdiv_{group_id}", self, index
                )
            )
        return tuple(specs)

    def configuration_keys(self, cfg_by_freq):
        keys = set().union(*(cfg.keys() for cfg in cfg_by_freq.values()))
        return tuple(
            key
            for key in (
                "refdiv",
                "fbdiv",
                *(
                    key
                    for group in self.output_groups
                    for key in inno_postdiv_reg_keys(group)
                ),
            )
            if key in keys
        )

    def write_templates(self, index):
        return _inno_write_templates(self.output_groups, index, self)

    @field_validator("pll_kind", mode="before")
    @classmethod
    def _normalize_variant(cls, value):
        return normalized_choice(value, ("inno",), "pll_kind")


def inno_postdiv_reg_keys(group_id: str) -> tuple[str, str]:
    return f"postdiv1[{group_id}]", f"postdiv2[{group_id}]"


def _inno_write_templates(
    output_groups: list[str],
    index: RegModelIndex,
    template_node: SynthesizedNode,
) -> tuple[WriteTemplate, ...]:

    templates: list[WriteTemplate] = []
    pd_ref = index.resolve(
        template_node.regs["pd"],
        ctx=f"pll node {template_node.name!r} regs.pd",
    )
    templates.append(
        WriteTemplate(
            slot_param_name("inno_pd"),
            (
                WritePartTemplate(
                    pd_ref.effective_lsb,
                    pd_ref.effective_width,
                    "1",
                    "pd assert",
                ),
            ),
            pd_ref.reg.path,
            "inno_pd",
        )
    )
    templates.extend(
        group_reg_write_templates(
            index,
            template_node,
            ("refdiv", "fbdiv"),
            slot_id="inno_div",
            value_expr_for_key=reg_key_to_c_ident,
            comment_for_key=lambda key: key,
        )
    )
    templates.append(
        WriteTemplate(
            slot_param_name("inno_pd"),
            (
                WritePartTemplate(
                    pd_ref.effective_lsb,
                    pd_ref.effective_width,
                    "0",
                    "pd release",
                ),
            ),
            pd_ref.reg.path,
            "inno_pd",
        )
    )
    if not output_groups:
        raise ValueError("pll_kind inno 须有两路输出，output_groups 为空")
    for group_id in output_groups:
        p1_key, p2_key = inno_postdiv_reg_keys(group_id)
        templates.extend(
            group_reg_write_templates(
                index,
                template_node,
                (p1_key, p2_key),
                slot_id=f"inno_postdiv_{group_id}",
                value_expr_for_key=reg_key_to_c_ident,
                comment_for_key=lambda key, p1=p1_key, gid=group_id: (
                    f"out[{gid}] {key}" if key == p1 else key
                ),
            )
        )
    return tuple(templates)
