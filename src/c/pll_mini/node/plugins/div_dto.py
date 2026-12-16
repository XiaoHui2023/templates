from __future__ import annotations

from node.discovery import InputForm
from node.validation import normalized_choice
from pydantic import field_validator

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from model.arithmetic import freq_tolerance_bounds
from model.freq_graph import Port, parent_port_for_child
from model.smt import freq
from node.ratio import QuotientNode


class DivDtoNode(QuotientNode):
    configured_maximum = 64
    reg_keys = frozenset(("rst", "bypass", "step"))
    optional_reg_keys = frozenset(("load",))
    minimum_ratio = 2
    maximum_ratio = 1 << 25
    input_forms = (
        InputForm("div", "div_kind", ("dto", "dto_n")),
        InputForm("dto", defaults=(("div_kind", "dto"),), target_kind="div"),
        InputForm("dto_n", defaults=(("div_kind", "dto_n"),), target_kind="div"),
    )
    """Concrete div_dto node plugin."""

    kind: Literal["div_dto"] = "div_dto"
    div_kind: Literal["dto", "dto_n"] = Field(
        default="dto", description="Device variant"
    )

    def _step(self, ratio: int) -> int:
        return self.maximum_ratio // ratio

    def _step_expression(self, ratio: str) -> str:
        if self.init_ratio is not None:
            return str(self._step(self.init_ratio))
        return f"(div {self.maximum_ratio} {ratio})"

    def add_rate_constraints(self, builder, parent: Port, ratio: str, active: str) -> None:
        if not self.regs or not builder.refine_rates:
            super().add_rate_constraints(builder, parent, ratio, active)
            return
        output = freq(Port(self.name))
        step = self._step_expression(ratio)
        fixed_input = builder.tree.nodes[parent.node].fixed_hz(parent.group)
        input_expr = fixed_input if fixed_input is not None else freq(parent)
        actual = f"(* {input_expr} {step} {builder.tol_den})"
        target = self.fixed_hz() or builder.required_freqs.get(Port(self.name))
        if fixed_input and target:
            scale = fixed_input * builder.tol_den
            low = (target * builder.tol_lo * self.maximum_ratio + scale - 1) // scale
            high = target * builder.tol_hi * self.maximum_ratio // scale
            interval = f"(and (>= {step} {low}) (<= {step} {high}))" if low <= high else "false"
            builder._add(f"{self.name}__freq_div_interval", f"(=> {active} {interval})")
        builder._add(
            f"{self.name}__freq_div",
            f"(=> {active} (and (<= (* {output} {builder.tol_lo} {self.maximum_ratio}) {actual}) "
            f"(>= (* {output} {builder.tol_hi} {self.maximum_ratio}) {actual})))",
        )

    def static_hz(self, tree, model, group: str, upstream) -> int:
        if not self.regs:
            return super().static_hz(tree, model, group, upstream)
        ratio = model.values(self.name).get("ratio", 0)
        return (upstream(self.source) * self._step(ratio) // self.maximum_ratio
                if self.source and ratio else 0)

    def _rate_mismatch(self, tree, model, tolerance: float) -> tuple[int, int, int, int] | None:
        if not self.regs or not self.source or not model.active[self.name]:
            return None
        ratio = model.values(self.name).get("ratio", 0)
        if not ratio:
            return None
        input_hz = model.port_hz(parent_port_for_child(tree, self.name))
        output_hz = model.port_hz(Port(self.name))
        step = self._step(ratio)
        low, high, scale = freq_tolerance_bounds(tolerance)
        actual = input_hz * step * scale
        if output_hz * low * self.maximum_ratio <= actual <= output_hz * high * self.maximum_ratio:
            return None
        return input_hz, output_hz, ratio, step

    def needs_rate_refinement(self, tree, model, tolerance: float) -> bool:
        return bool(self.regs) and (model is None or self._rate_mismatch(tree, model, tolerance) is not None)

    def verify(self, tree, model, tolerance: float) -> list:
        from model.verify import VerifyIssue, _path_for_node

        if not self.regs:
            return super().verify(tree, model, tolerance)
        mismatch = self._rate_mismatch(tree, model, tolerance)
        if mismatch is None:
            return []
        input_hz, output_hz, ratio, step = mismatch
        return [VerifyIssue(
            headline=f"DTO {self.name} 输出超出容差",
            formula="f_hw = f_ref × step / 2^25",
            detail=f"f_ref={input_hz} Hz, ratio={ratio}, step={step}, f_out={output_hz} Hz",
            path_nodes=_path_for_node(tree, self.name, model),
        )]

    def control_encodings(self, builder):
        if self.ratio is not None or not self.regs:
            return {}
        ratio = builder.variable(self.name, "ratio")
        return {"step": (self.regs["step"], f"(div {self.maximum_ratio} {ratio})")}

    def control_domain(self, builder, role, encoding, maximum):
        if role == "step":
            minimum = self.maximum_ratio // (maximum + 1) + 1
            return (
                "true"
                if minimum <= 2
                else f"(>= {builder.variable(self.name, 'ratio')} {minimum})"
            )
        return super().control_domain(builder, role, encoding, maximum)

    def fixed_controls(self, settings) -> dict[str, tuple[str, int]]:
        if not self.regs:
            return {}
        assignments = {
            "rst": (self.regs["rst"], int(not settings.dto_reg_high_means_reset)),
            "bypass": (self.regs["bypass"], 0),
        }
        if "load" in self.regs:
            assignments["load"] = (self.regs["load"], 1)
        return assignments

    def plan_patches(self, index, settings, resolved):
        from registers.plan import _patch

        if not self.regs:
            return []
        fixed = self.fixed_controls(settings)
        rst_path, rst_value = fixed["rst"]
        patches = [
            _patch(
                index,
                node_name=self.name,
                raw_path=rst_path,
                reg_key="rst",
                value=rst_value,
                note=f"{self.name} rst release",
            )
        ]
        step = self._step(resolved.ratio)
        has_load = "load" in fixed
        load_note = " load=1" if has_load else ""
        note = f"{self.name} ratio={resolved.ratio}{load_note} bypass={fixed['bypass'][1]} step={step}"
        writes = {key: fixed[key] for key in ("load", "bypass") if key in fixed}
        writes["step"] = (self.regs["step"], step)
        for key, (path, value) in writes.items():
            patches.append(
                _patch(
                    index,
                    node_name=self.name,
                    raw_path=path,
                    reg_key=key,
                    value=value,
                    note=note if key == ("load" if has_load else "step") else "",
                )
            )
        return patches

    @field_validator("div_kind", mode="before")
    @classmethod
    def _normalize_variant(cls, value):
        return normalized_choice(value, ("dto", "dto_n"), "div_kind")


class DtoSettings(BaseModel):
    """Plugin-owned configuration defaults."""

    model_config = ConfigDict(extra="forbid")

    dto_reg_high_means_reset: bool = Field(
        False,
        description="为真时 dto 的 rst 写 1 表示复位；为假时写 0 表示复位。",
    )


SETTINGS = (DtoSettings,)
