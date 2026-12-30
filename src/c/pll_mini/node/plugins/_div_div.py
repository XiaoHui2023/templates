from __future__ import annotations

from node.ratio import QuotientNode
from ._startup import apply_startup_value


class IntegerDivider(QuotientNode):
    minimum_ratio = 1
    maximum_ratio = 64
    configured_maximum = None
    reg_keys = frozenset(("rst", "div"))
    optional_reg_keys = frozenset(("load",))

    def intrinsic_ratio_limit(self) -> int | None:
        return None if self.regs else super().intrinsic_ratio_limit()

    def control_encodings(self, builder):
        if self.ratio is not None or not self.regs:
            return {}
        ratio = builder.variable(self.name, "ratio")
        return {"div": (self.regs["div"], f"(- {ratio} 1)")}

    def control_domain(self, builder, role, encoding, maximum):
        if role == "div":
            if not 1 <= maximum.bit_length() <= 30:
                raise ValueError(f"regs.div field width must be in 1..30, got {maximum.bit_length()}")
            return f"(<= {builder.variable(self.name, 'ratio')} {maximum + 1})"
        return super().control_domain(builder, role, encoding, maximum)

    def plan_patches(self, index, settings, resolved):
        from registers.plan import _patch

        if not self.regs:
            return []
        patches = [
            _patch(
                index,
                node_name=self.name,
                raw_path=self.regs["rst"],
                value=0 if settings.div_reg_high_means_reset else 1,
                note=f"{self.name} rst release",
            )
        ]
        value = max(0, resolved.ratio - 1)
        patches.append(
            _patch(
                index,
                node_name=self.name,
                raw_path=self.regs["div"],
                value=value,
                note=f"{self.name} ratio={resolved.ratio} div={value}",
            )
        )
        if "load" in self.regs:
            patches.append(
                _patch(
                    index,
                    node_name=self.name,
                    raw_path=self.regs["load"],
                    value=1,
                    note=f"{self.name} load",
                )
            )
        return patches


class StartupIntegerDivider(IntegerDivider):
    @classmethod
    def prepare_input(cls, values, plugins):
        if not values.get("regs") and values.get("ratio") is None:
            raise ValueError("DIV_RATIO_MISSING: provide a fixed ratio or register bindings")
        return cls, apply_startup_value(values, "ratio", "regs")
