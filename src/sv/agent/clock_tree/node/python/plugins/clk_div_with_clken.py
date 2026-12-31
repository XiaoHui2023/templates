from __future__ import annotations

from typing import TYPE_CHECKING, Literal, cast

from pydantic import Field

from schema_error import ERR

from ..config import OutputSettings, RegisterRole
from ._families import DividerConfig

if TYPE_CHECKING:
    from ..base import Node


OUTPUTS = ("clk_arm_core", "hclk", "hclken")


class ClkDivWithClkenConfig(DividerConfig):
    """直通核心时钟及共享分频的两个输出。"""

    ratio: Literal[2, 3, 4, 6] | None = Field(default=None, description="分频比，2、3、4 或 6")
    output_ports = OUTPUTS
    register_roles = ("div",)
    optional_register_roles = ("rst", "load")
    register_role_modes = {"rst": "sequence", "load": "trigger"}
    internal_shared_writer_roles = frozenset({"reg", "div", "rst", "load"})

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        targets = set()
        for output in node.outputs:
            config = cast(ClkDivWithClkenConfig, node.config_for_output(output))
            if config.ratio is not None:
                targets.add(config.ratio)
        if len(targets) > 1:
            raise ValueError("SHARED_DIV_TARGET: all outputs share one divider ratio")

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        """检查共享分频字段，默认字段与分频字段等价。"""
        roles = dict(registers)
        if "reg" in roles:
            if "div" in roles and roles["reg"] != roles["div"]:
                raise ValueError("'reg' 与 'div' 必须绑定同一字段")
            roles["div"] = roles.pop("reg")
        return super().binding_assignments(roles)

    def register_role(self, role: str, access: str) -> RegisterRole | None:
        """返回分频字段的规范编码，默认 reg 与 div 指向同一字段。"""
        if role not in {"reg", "div"}:
            return super().register_role(role, access)
        ratio = f"{access}._resolved_ratio"
        return RegisterRole("steady", "ordered", f"({ratio} == 2 ? 0 : {ratio} == 3 ? 2 : {ratio} == 4 ? 4 : 8)")

    def port_paths_for_output(
            self, output: str, ports: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
        """将具名输出路径分配给对应输出组。

        Args:
            output: 输出组名字
            ports: 节点声明的输入和输出路径

        Returns:
            list[tuple[str, str, str]]: 当前输出组的默认输入、输出路径

        Raises:
            ValueError: 使用默认输出路径或未知输出名
        """
        result = []
        for role, key, path in ports:
            if role == "out":
                if key == "default":
                    raise ValueError("use out_paths for the named outputs")
                if key == output:
                    result.append((role, "default", path))
            elif role == "in" and key == "default":
                result.append((role, key, path))
            else:
                raise ValueError(f"该节点使用 {ERR.fields('in_path', 'out_paths')}")
        return result


class ClkDivWithClkenSettings(OutputSettings):
    """分频配置的复位、load 和等待设置。"""

    output_ports = OUTPUTS
    reg_high_means_reset: bool = Field(default=False, description="复位高有效")
    settle_ns: int = Field(default=200, ge=0, description="配置后测量前等待时间，ns")
