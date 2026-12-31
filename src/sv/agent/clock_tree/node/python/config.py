from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

if TYPE_CHECKING:
    from .base import Node

ExternalKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]

RegisterRoleMode = Literal["steady", "status", "trigger", "sequence"]
RegisterSharing = Literal["read", "merge", "ordered", "owner"]


@dataclass(frozen=True)
class RegisterRole:
    """Plugin-owned field semantics and optional solve-time write condition."""

    mode: RegisterRoleMode
    sharing: RegisterSharing
    encoding: str | None = None
    when: str | None = None
    merge_group: str = ""

    def __post_init__(self) -> None:
        if self.merge_group and self.sharing != "merge":
            raise ValueError("only merge writers can declare a merge group")
        if self.mode not in {"steady", "status", "trigger", "sequence"}:
            raise ValueError(f"unknown register role mode: {self.mode!r}")
        if self.mode == "steady":
            if self.sharing not in {"merge", "ordered", "owner"}:
                raise ValueError("steady register role requires an explicit write-sharing policy")
            if not self.encoding or not self.encoding.strip() or self.when is not None and not self.when.strip():
                raise ValueError("steady register role requires an encoding and a nonempty condition if supplied")
        elif self.encoding is not None or self.when is not None:
            raise ValueError("only steady register roles can supply a solve-time encoding or condition")
        elif self.sharing != ("read" if self.mode == "status" else "owner"):
            raise ValueError("status is read-only; triggers and sequences require one owner")


def require_registers(registers: dict[str, str], required: tuple[str, ...], optional: tuple[str, ...] = ()) -> None:
    """检查寄存器角色是否完整。

    Args:
        registers: 已合并的寄存器路径
        required: 必需角色
        optional: 可选角色

    Raises:
        ValueError: 缺少必需角色或存在未知角色
    """
    missing = sorted(set(required) - registers.keys())
    unknown = sorted(registers.keys() - set(required) - set(optional))
    if missing or unknown:
        parts = []
        if missing:
            parts.append(f"缺少寄存器字段 {missing!r}")
        if unknown:
            parts.append(f"不支持寄存器字段 {unknown!r}")
        raise ValueError("；".join(parts))


def sv_literal(value: object) -> str:
    """将一个插件配置值转换为 SystemVerilog 字面量。

    Args:
        value: 已由插件模型校验的标量值

    Returns:
        str: 可直接写入节点成员的字面量

    Raises:
        ValueError: 值不是支持的标量类型
    """
    if isinstance(value, bool):
        return "1'b1" if value else "1'b0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    raise ValueError(f"属性值 {value!r} 须为 bool、int、float 或 str")


class NodePluginConfig(BaseModel):
    """节点插件声明的显式配置字段。"""

    model_config = ConfigDict(extra="ignore")
    exclusive_control_roles: ClassVar[tuple[str, ...]] = ()
    register_role_modes: ClassVar[dict[str, RegisterRoleMode]] = {}
    internal_shared_writer_roles: ClassVar[frozenset[str]] = frozenset()
    output_ports: ClassVar[tuple[str, ...]] = ()
    output_settings_scope: ClassVar[str | None] = None
    sv_type_parameters: ClassVar[tuple[str, ...]] = ()
    topology_fields: ClassVar[frozenset[str]] = frozenset()
    profile_defaults: ClassVar[dict[str, object]] = {"_hardwired": False}

    @classmethod
    def configuration_type(cls, values: dict[str, object]) -> type[NodePluginConfig]:
        """Select an internal configuration schema without changing the node kind."""
        return cls

    def validate_node(self, node: Node, input_keys: set[str]) -> None:
        """Check plugin-specific topology and output override rules."""

    def owns_register_bindings(self, output: str) -> bool:
        """Indicate which output instances physically own the declared bindings."""
        return True

    def binding_assignments(self, registers: dict[str, str]) -> list[tuple[str, str]]:
        """检查绑定要求并返回由绑定方式决定的成员值。

        Args:
            registers: 当前输出组的寄存器路径

        Returns:
            list[tuple[str, str]]: 需要补充的成员赋值
        """
        return []

    def port_paths_for_output(
            self, output: str, ports: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
        """返回一个输出组的端口路径。

        Args:
            output: 输出组名字
            ports: 节点声明的端口路径

        Returns:
            list[tuple[str, str, str]]: 角色、端口键和路径
        """
        return ports

    def sv_assignments(self) -> list[tuple[str, str]]:
        """导出用户明确填写的成员赋值。"""
        return [
            (field, sv_literal(value))
            for field, value in sorted(self.model_dump(exclude_unset=True, exclude_none=True).items())
        ]

    @classmethod
    def profile_default(cls, field: str) -> str:
        for owner in cls.__mro__:
            defaults = vars(owner).get("profile_defaults", {})
            if field in defaults:
                return sv_literal(defaults[field])
        raise ValueError(f"{cls.__name__} must declare the reset value of {field!r}")

    def register_role(self, role: str, access: str) -> RegisterRole | None:
        """Classify a bound field. None means the plugin has not declared the role."""
        mode = self.register_role_modes.get(role)
        return RegisterRole(mode, "read" if mode == "status" else "owner") if mode is not None else None

    def fixed_register_value(self, role: str) -> int | None:
        """Return a field encoding only when it is independent of SV solving."""
        return None


class NodePluginSettings(BaseModel):
    """节点插件声明的全局设置字段。"""

    model_config = ConfigDict(extra="ignore")


class OutputSettings(NodePluginSettings):
    """Project-wide port names, in fixed hardware channel order."""

    output_ports: ClassVar[tuple[str, ...]]
    outputs: tuple[ExternalKey, ...] | None = None

    @field_validator("outputs")
    @classmethod
    def validate_output_names(cls, names: tuple[str, ...] | None) -> tuple[str, ...]:
        if names is None or len(names) != len(cls.output_ports) or len(set(names)) != len(names):
            raise ValueError(f"'outputs' requires {len(cls.output_ports)} distinct names in channel order")
        if "default" in names:
            raise ValueError("'default' is reserved for the unnamed port")
        return names
