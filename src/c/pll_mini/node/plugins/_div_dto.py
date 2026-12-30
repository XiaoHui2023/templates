from __future__ import annotations

from node.ratio import QuotientNode


class DtoDivider(QuotientNode):
    configured_maximum = 64
    reg_keys = frozenset(("rst", "bypass", "step"))
    optional_reg_keys = frozenset(("load",))
    minimum_ratio = 2
    maximum_ratio = 1 << 25

    def control_encodings(self, builder):
        if self.ratio is not None or not self.regs:
            return {}
        ratio = builder.variable(self.name, "ratio")
        step = f"(div {self.maximum_ratio} {ratio})"
        if self.minimum_ratio == 1:
            bypass = f"(= {ratio} 1)"
            return {"step": (self.regs["step"], f"(ite {bypass} 0 {step})"),
                    "bypass": (self.regs["bypass"], f"(ite {bypass} 1 0)")}
        return {"step": (self.regs["step"], step)}

    def control_domain(self, builder, role, encoding, maximum):
        if role == "step":
            minimum = self.maximum_ratio // (maximum + 1) + 1
            if minimum <= 2:
                return "true"
            ratio = builder.variable(self.name, "ratio")
            bound = f"(>= {ratio} {minimum})"
            return f"(or (= {ratio} 1) {bound})" if self.minimum_ratio == 1 else bound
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
                value=0 if settings.dto_reg_high_means_reset else 1,
                note=f"{self.name} rst release",
            )
        ]
        bypass = int(resolved.ratio == 1)
        step = 0 if bypass else self.maximum_ratio // resolved.ratio
        has_load = "load" in self.regs
        load_note = " load=1" if has_load else ""
        note = f"{self.name} ratio={resolved.ratio}{load_note} bypass={bypass} step={step}"
        for key, value in (("load", 1), ("bypass", bypass), ("step", step)):
            if key == "load" and not has_load:
                continue
            patches.append(
                _patch(
                    index,
                    node_name=self.name,
                    raw_path=self.regs[key],
                    value=value,
                    note=note if key == ("load" if has_load else "step") else "",
                )
            )
        return patches
