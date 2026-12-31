from __future__ import annotations

from pydantic import Field, model_validator

from ._families import DualPllOutputSettings, PllConfig


class PllDwConfig(PllConfig):
    """DW PLL 配置。"""

    sv_type_parameters = ("pll_dw",)
    register_role_modes = {"lock": "status", **dict.fromkeys(
        ("fbdiv", "prediv", "reset", "pwron", "shift", "bypass", "divvcor", "r", "p", "divvcop", "enr", "enp"),
        "sequence")}
    register_roles = tuple(register_role_modes)
    exclusive_control_roles = ("fbdiv", "lock", "pwron", "reset")


class PllDwSettings(DualPllOutputSettings):
    """项目选用的 DW PLL 能力与求解要求。"""

    vco_min_hz: int | None = Field(default=None, gt=0, le=2**63 - 1)
    vco_max_hz: int | None = Field(default=None, gt=0, le=2**63 - 1)
    fbdiv_max: int | None = Field(default=None, ge=1, le=1023)
    p_max: int | None = Field(default=None, ge=0, le=7)
    freq_tolerance: float | None = Field(default=None, ge=0, lt=1)

    @model_validator(mode="after")
    def validate_vco_bounds(self) -> PllDwSettings:
        low, high = self.vco_min_hz, self.vco_max_hz
        if (low is None) != (high is None) or (low is not None and high is not None and low > high):
            raise ValueError("VCO bounds need both 'vco_min_hz' and 'vco_max_hz' in order")
        return self
