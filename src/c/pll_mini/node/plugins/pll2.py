from typing import ClassVar, Literal

from node.base import NodeBase
from node.registry import specialize_schema


class Pll2Node(NodeBase):
    kind: Literal["pll2"] = "pll2"
    source: str = ""
    ports: ClassVar[tuple[str, ...]] = ("0", "1")
    accepts_output_overrides = True

    @classmethod
    def output_contract(cls, values):
        variant = str(values.get("pll_kind", "")).lower()
        return (f"pll_{variant}", cls.ports) if variant in {"dw", "inno"} else ("", ())

    @classmethod
    def prepare_input(cls, values, plugins):
        raw_variant = values.get("pll_kind")
        variant = raw_variant.upper() if isinstance(raw_variant, str) else ""
        backend = {"DW": "pll_dw", "INNO": "pll_inno"}.get(variant)
        if backend is None:
            raise ValueError("pll_kind must be DW or INNO")
        if values.get("reg"):
            raise ValueError("pll2 uses named register roles, not reg")
        configs = values.get("output_config", {})
        groups = values.get("output_regs", {})
        for field, mapping in (("output_config", configs), ("output_regs", groups)):
            if (not isinstance(mapping, dict) or mapping.keys() - set(cls.ports)
                    or any(not isinstance(item, dict) for item in mapping.values())):
                raise ValueError(f"{field} must map outputs '0' and '1' to objects")
        targets = values.get("freq")
        if isinstance(targets, dict) and targets.keys() != set(cls.ports):
            raise ValueError("freq must specify both outputs '0' and '1'")
        frequencies = {}
        for port in cls.ports:
            config = configs.get(port, {})
            if config.keys() - {"freq", "enabled", "group_id"}:
                raise ValueError(f"unsupported output_config fields for output {port!r}")
            if config.get("enabled", values.get("enabled")) not in (None, 1):
                raise ValueError("pll_mini only models enabled PLL outputs")
            frequencies[port] = config.get("freq", targets.get(port) if isinstance(targets, dict) else targets)
        if any(freq is None for freq in frequencies.values()):
            raise ValueError("pll2 requires a positive freq for both outputs")
        regs = values.get("regs", {})
        if not isinstance(regs, dict):
            raise ValueError("regs must be a mapping of register roles")
        if variant == "DW" and (regs or groups):
            raise ValueError("unsupported_startup: programmable DW pll2 requires staged waits not provided by pll_mini")
        if groups:
            output_regs = [regs | groups.get(port, {}) for port in cls.ports]
            shared = ("lock", "pd", "refdiv", "fbdiv")
            separate = ("postdiv1", "postdiv2")
            if any(set(regs) != set(shared + separate) for regs in output_regs):
                raise ValueError("programmable INNO requires complete bindings for both outputs")
            if any(output_regs[0][role] != output_regs[1][role] for role in shared):
                raise ValueError("INNO outputs must share lock, pd, refdiv and fbdiv")
            output_ids = [configs.get(port, {}).get("group_id", values.get("group_id")) for port in cls.ports]
            if (not all(isinstance(group, str) and group for group in output_ids)
                    or output_ids[0] == output_ids[1]):
                raise ValueError("programmable INNO requires distinct output group IDs")
            regs = {role: output_regs[0][role] for role in shared}
            regs.update({f"{role}[{port}]": bindings[role]
                         for port, bindings in zip(cls.ports, output_regs) for role in separate})
            if len(set(regs.values())) != len(regs):
                raise ValueError("each INNO register role must have a distinct field binding")
        schema = specialize_schema(cls.model_fields["kind"].default, plugins[backend], cls.ports)
        return schema, values | {"freq": frequencies, "regs": regs}
