from __future__ import annotations

from model.coefficient_search import Coefficient, CoefficientProblem, ScaledRate
from reg_paths import reg_key_to_c_ident
from registers.program import (
    WriteTemplate,
    keys_slot_specs,
    group_reg_write_templates,
)

from node.validation import normalized_choice
from pydantic import field_validator

from typing import Literal
from load.regmodel import RegModelIndex

from pydantic import BaseModel, ConfigDict, Field, model_validator

from node.synthesis import SynthesizedNode


class PllScNode(SynthesizedNode):
    plan_group = "pll"
    program_variant = "sc"
    function_prefix = "pll_mini_config_pll_"
    configuration_key = "pll_cfg"
    ready_key = "lock"
    frequency_rule = "pll_freq"
    constraint_fields = {"pll_freq": ("freq",), "fixed_freq": ("freq",)}
    reg_keys = frozenset(
        (
            "bypass",
            "dsmpd",
            "fbdiv",
            "lock",
            "pd",
            "postdiv1",
            "postdiv2",
            "postdivpd",
            "refdiv",
            "vocpd",
        )
    )

    kind: Literal["pll_sc"] = "pll_sc"
    pll_kind: Literal["sc"] = Field(default="sc", description="Device variant")

    def coefficient_problem(self, settings):
        coefficients = {
            "refdiv": Coefficient(1, 63, (("refdiv", 0),)),
            "postdiv1": Coefficient(1, 7, (("postdiv1", 0),)),
            "postdiv2": Coefficient(1, 7, (("postdiv2", 0),)),
            "fbdiv": Coefficient(settings.pll_sc_fbdiv_min, settings.pll_sc_fbdiv_max, (("fbdiv", 0),)),
        }
        rate = ScaledRate("fbdiv", (("refdiv", 0), ("postdiv1", 0), ("postdiv2", 0)))
        return CoefficientProblem(coefficients, {"": rate}, dict.fromkeys(PLL_SC_PD_KEYS, 0))

    def slot_specs(self, index):
        return (
            *keys_slot_specs(PLL_SC_PD_KEYS, "sc_pd", self, index),
            *keys_slot_specs(PLL_SC_DIV_KEYS, "sc_div", self, index),
        )

    def configuration_keys(self, cfg_by_freq):
        keys = set().union(*(cfg.keys() for cfg in cfg_by_freq.values()))
        return tuple(key for key in PLL_SC_DIV_KEYS if key in keys)

    def write_templates(self, index):
        return _sc_write_templates(index, self)

    @field_validator("pll_kind", mode="before")
    @classmethod
    def _normalize_variant(cls, value):
        return normalized_choice(value, ("sc",), "pll_kind")


class PllScSettings(BaseModel):
    """Plugin-owned configuration defaults."""

    model_config = ConfigDict(extra="forbid")

    pll_sc_fbdiv_min: int = Field(
        16,
        ge=1,
        le=4095,
        description="允许 PLL SC FBDIV 下限。",
    )

    pll_sc_fbdiv_max: int = Field(
        84,
        ge=1,
        le=4095,
        description="允许 PLL SC FBDIV 上限。",
    )

    @model_validator(mode="after")
    def _validate_pll_sc_fbdiv_range(self) -> PllScSettings:
        if self.pll_sc_fbdiv_min > self.pll_sc_fbdiv_max:
            raise ValueError(
                f"pll_sc_fbdiv_min ({self.pll_sc_fbdiv_min}) 须不大于 "
                f"pll_sc_fbdiv_max ({self.pll_sc_fbdiv_max})"
            )
        return self


SETTINGS = (PllScSettings,)


PLL_SC_PD_KEYS = ("vocpd", "postdivpd", "dsmpd", "pd", "bypass")

PLL_SC_DIV_KEYS = ("refdiv", "postdiv2", "postdiv1", "fbdiv")


def _sc_write_templates(
    index: RegModelIndex,
    template_node: SynthesizedNode,
) -> tuple[WriteTemplate, ...]:
    pd_down = group_reg_write_templates(
        index,
        template_node,
        PLL_SC_PD_KEYS,
        slot_id="sc_pd",
        value_expr_for_key=lambda _key: "1",
        comment_for_key=lambda key: "power-down" if key == "vocpd" else key,
    )
    div_cfg = group_reg_write_templates(
        index,
        template_node,
        PLL_SC_DIV_KEYS,
        slot_id="sc_div",
        value_expr_for_key=reg_key_to_c_ident,
        comment_for_key=lambda key: key,
    )
    pd_en = group_reg_write_templates(
        index,
        template_node,
        PLL_SC_PD_KEYS,
        slot_id="sc_pd",
        value_expr_for_key=lambda _key: "0",
        comment_for_key=lambda key: "enable" if key == "vocpd" else key,
    )
    return pd_down + div_cfg + pd_en
