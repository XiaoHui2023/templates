from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar

from pydantic import Field

from ..config import ExternalKey, NodePluginConfig, NodePluginSettings, RegisterRole, require_registers

if TYPE_CHECKING:
    from ..base import Node


class MuxSettings(NodePluginSettings):
    """无毛刺切换等待设置。"""

    switch_cycles: int = Field(default=8, ge=1, le=1_000_000, description="切换后等待最慢输入的周期数")
    switch_timeout_ns: int = Field(default=1_000_000, ge=1, le=1_000_000_000, description="单次切换等待预算上限，单位 ns")


class MuxConfig(NodePluginConfig):
    """多路选择器配置。"""

    sel: int | None = Field(default=None, ge=0, description="目标输入选择值")
    external_sel: ExternalKey | None = None
    external_scan: ExternalKey | None = None
    scan_sel: int | None = Field(default=None, ge=0)
    profile_defaults = {"sel": -1, "unfix_sel": True, "scan_sel": -1,
                        "external_sel": "", "external_scan": ""}

    def register_role(self, role: str, access: str) -> RegisterRole | None:
        if role == "reg":
            return RegisterRole("steady", "merge", f"{access}._resolved_sel",
                                f"!{access}.sampled_scan", merge_group="stable_readback")
        return super().register_role(role, access)

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if any(key and not re.fullmatch(r"[0-9]+", key) for key in input_keys):
            raise ValueError(f"MUX_SOURCE_KEYS: {node.kind!r} requires numeric source keys")
        keys = {int(key or "0") for key in input_keys}
        if not keys or (self.sel is not None and self.sel not in keys):
            raise ValueError(f"MUX_SEL_MISSING: {node.kind!r} has no selectable source for 'sel' {self.sel!r}")
        if self.scan_sel is not None and self.scan_sel not in keys:
            raise ValueError(f"'scan_sel' {self.scan_sel} has no selectable source on node {node.name!r}")

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        """检查可编程选择或固定选择的配置。"""
        if self.external_sel is not None and (registers or self.sel is not None):
            raise ValueError("'external_sel' cannot be combined with 'sel' or a register")
        if (self.external_scan is None) != (self.scan_sel is None):
            raise ValueError("'external_scan' and 'scan_sel' must be supplied together")
        if registers:
            require_registers(registers, ("reg",))
            return [("unfix_sel", "1'b0")] if self.sel is not None else []
        if self.sel is None and self.external_sel is None:
            raise ValueError("缺少 'reg'；固定选择需要填写 'sel' 或 'external_sel'")
        values = [("_hardwired", "1'b1")]
        if self.sel is not None:
            values.append(("unfix_sel", "1'b0"))
        return values


class BoundedMuxConfig(MuxConfig):
    """Validate physical selector codes before using the generic mux implementation."""

    channel_count: ClassVar[int]
    minimum_sources: ClassVar[int]

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        keys = {"0" if key == "" else key for key in input_keys}
        legal = {str(key) for key in range(self.channel_count)}
        if (len(keys) < self.minimum_sources or not keys <= legal
                or (len(keys) == 1 and keys != {"0"})):
            raise ValueError(f"MUX_SOURCE_KEYS: {node.kind!r} has invalid source keys {sorted(keys)!r}")
        super().validate_node(node, input_keys)
