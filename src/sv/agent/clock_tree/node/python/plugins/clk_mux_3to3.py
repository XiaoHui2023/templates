from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from ..config import ExternalKey, NodePluginConfig, OutputSettings, RegisterRole, require_registers

if TYPE_CHECKING:
    from ..base import Node

OUTPUTS = ("0", "1", "2")
INPUTS = {"0", "1", "2"}


class ClkMux3To3Settings(OutputSettings):
    output_ports = OUTPUTS


class ClkMux3To3Config(NodePluginConfig):
    output_ports = OUTPUTS
    sel: int | None = Field(default=None, ge=0, le=63)
    scan_sel: int | None = Field(default=None, ge=0, le=63)
    external_sel: ExternalKey | None = None
    external_scan: ExternalKey | None = None
    profile_defaults = {"sel": -1, "scan_sel": -1,
                        "external_sel": "", "external_scan": ""}

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        if input_keys != INPUTS:
            raise ValueError("'clk_mux_3to3' requires 'source' keys '0', '1', '2'")
        if any(node.output_config.values()) or node.output_regs:
            raise ValueError("'clk_mux_3to3' selector and register are shared, not per-output")

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        if self.external_sel is not None and (registers or self.sel is not None):
            raise ValueError("'external_sel' cannot be combined with 'sel' or a register")
        if self.external_scan is not None and self.scan_sel is None:
            raise ValueError("'external_scan' requires 'scan_sel'")
        scan_only = self.scan_sel is not None and self.external_scan is None
        if registers:
            require_registers(registers, ("reg",))
            if scan_only:
                raise ValueError("'scan_sel' describes an external scan scenario; omit the programming binding")
        elif self.sel is None and self.external_sel is None and not scan_only:
            raise ValueError("provide fixed 'sel' or 'scan_sel', or bind 'reg'")
        if scan_only and (self.sel is not None or self.external_sel is not None):
            raise ValueError("'sel' and 'scan_sel' describe different scenarios")
        return [("_hardwired", "1'b0" if registers else "1'b1")]

    def register_role(self, role: str, access: str) -> RegisterRole | None:
        if role == "reg":
            return RegisterRole("steady", "owner", f"{access}._resolved_sel", f"!{access}.sampled_scan")
        return super().register_role(role, access)

    def owns_register_bindings(self, output: str) -> bool:
        return output == OUTPUTS[0]

    def port_paths_for_output(
        self, output: str, ports: list[tuple[str, str, str]]
    ) -> list[tuple[str, str, str]]:
        result = []
        for role, key, path in ports:
            if role == "in" and key in INPUTS:
                result.append((role, key, path))
            elif role == "out" and key != "default":
                if key == output:
                    result.append((role, "default", path))
            else:
                raise ValueError("'clk_mux_3to3' uses numbered 'in_paths' and named 'out_paths'")
        return result
