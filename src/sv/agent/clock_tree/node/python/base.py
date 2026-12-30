from __future__ import annotations

import re
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, ModelWrapValidatorHandler, PrivateAttr, ValidationInfo, computed_field, field_validator, model_validator

from reg_paths import parse_reg_path
from schema_error import ERR

from .config import NodePluginConfig
from .registry import parse_plugin_config, plugin_for_kind, reject_retired_fields

_SV_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_PORT_KEY = re.compile(r"^[A-Za-z0-9_]+$")
_NODE_PATH = r"[A-Za-z_][A-Za-z0-9_$]*(?:/[A-Za-z_][A-Za-z0-9_$]*)*"
_NODE_NAME = re.compile(_NODE_PATH)
_ENDPOINT = re.compile(rf"(?P<name>{_NODE_PATH})(?:\[(?P<output>[^\]]+)\])?")


def require_sv_id(value: str, *, field: str) -> str:
    """验证一个 SystemVerilog 标识符。

    Args:
        value: 用户提供的名称
        field: 报错中显示的配置字段

    Returns:
        str: 原始名称

    Raises:
        ValueError: 名称不是合法标识符
    """
    if not _SV_ID.match(value):
        raise ValueError(f"{ERR.field(field)} {value!r} 须为合法 SystemVerilog 名字")
    return value


def require_port_key(value: str, *, field: str) -> str:
    """验证端口键。

    Args:
        value: 端口键
        field: 报错中显示的配置字段

    Returns:
        str: 原始端口键

    Raises:
        ValueError: 端口键为空或包含不支持的字符
    """
    if not _PORT_KEY.match(value):
        raise ValueError(f"{ERR.field(field)} {value!r} 须为非空字母数字端口键")
    return value


def validate_dot_path(value: str, *, field: str) -> str:
    """验证层次 SystemVerilog 路径。

    Args:
        value: 点分层次路径
        field: 报错中显示的配置字段

    Returns:
        str: 原始路径

    Raises:
        ValueError: 路径为空或含非法层级名
    """
    if not value:
        raise ValueError(f"{ERR.field(field)} 不得为空")
    for part in value.split("."):
        require_sv_id(part, field=field)
    return value


@dataclass(frozen=True)
class SourceRef:
    """上游节点、输出组和下游输入键。"""

    name: str
    output: str = ""
    input_key: str = ""

    @property
    def endpoint(self) -> str:
        return f"{self.name}[{self.output}]" if self.output else self.name


@dataclass(frozen=True)
class SvPortSlot:
    """一个需要生成 interface 绑定的端口。"""

    access: str
    role: str
    port_key: str
    path: str
    instance_name: str
    path_macro: str
    disable_macro_suffix: str


SourceValue = Optional[Union[str, Dict[str, str]]]


class Node(BaseModel):
    """插件无关的图、端口与寄存器声明。"""

    model_config = ConfigDict(extra="ignore")

    kind: str = Field(..., min_length=1, description="对应的 SystemVerilog 节点插件名")
    exclude: bool = Field(default=False, description="排除该节点，不生成实例、接口和寄存器绑定")
    source: SourceValue = Field(default=None, description="默认或具名上游节点引用")
    output_aliases: Dict[str, str] = Field(default_factory=dict, description="上游输出引用别名到正式输出组")
    path: Optional[str] = Field(default=None, description="无功能端点的观测路径")
    in_path: Optional[str] = Field(default=None, description="默认输入端口路径")
    out_path: Optional[str] = Field(default=None, description="默认输出端口路径")
    in_paths: Dict[str, str] = Field(default_factory=dict, description="具名输入端口路径")
    out_paths: Dict[str, str] = Field(default_factory=dict, description="具名输出端口路径")
    reg: Optional[str] = Field(default=None, description="默认寄存器字段路径")
    regs: Dict[str, str] = Field(default_factory=dict, description="具名寄存器字段路径")
    output_regs: Dict[str, Dict[str, str]] = Field(default_factory=dict, description="按输出组覆盖的寄存器字段")
    output_config: Dict[str, Dict[str, object]] = Field(default_factory=dict, description="按输出组声明插件结构属性")

    _name: str = PrivateAttr(default="")
    _plugin_config: NodePluginConfig = PrivateAttr()
    _output_names: tuple[str, ...] = PrivateAttr(default=())
    _output_plugin_configs: Dict[str, NodePluginConfig] = PrivateAttr(default_factory=dict)
    _binding_assignments: Dict[str, List[tuple[str, str]]] = PrivateAttr(default_factory=dict)

    @field_validator("kind")
    @classmethod
    def _kind_is_sv_type(cls, value: str) -> str:
        return require_sv_id(value, field="kind")

    @field_validator("path", "in_path", "out_path")
    @classmethod
    def _path_is_dot_path(cls, value: Optional[str], info: ValidationInfo) -> Optional[str]:
        return None if value is None else validate_dot_path(value, field=info.field_name)

    @field_validator("in_paths", "out_paths")
    @classmethod
    def _path_map_is_valid(cls, value: Dict[str, str], info: ValidationInfo) -> Dict[str, str]:
        for key, path in value.items():
            require_port_key(str(key), field=info.field_name)
            validate_dot_path(path, field=info.field_name)
        return {str(key): path for key, path in value.items()}

    @field_validator("source")
    @classmethod
    def _source_is_valid(cls, value: SourceValue) -> SourceValue:
        if value is None or value == "":
            return None
        items = value.items() if isinstance(value, dict) else [("", value)]
        for key, endpoint in items:
            if key:
                require_port_key(str(key), field="source")
            if not isinstance(endpoint, str) or not _ENDPOINT.fullmatch(endpoint.strip()):
                raise ValueError(f"{ERR.field('source')} 前级引用 {endpoint!r} 须为器件名或器件名[输出名]")
        return value

    @model_validator(mode="wrap")
    @classmethod
    def _parse_plugin_configs(cls, values: Any, handler: ModelWrapValidatorHandler[Node]) -> Node:
        if not isinstance(values, dict):
            return handler(values)
        if {"outputs", "output"} & values.keys():
            raise ValueError("node 'outputs'/'output' are not allowed; use 'settings.plugin.<plugin>.outputs'")
        reject_retired_fields(values)
        # Only plugin-owned structural fields may affect the topology.
        node = handler({key: value for key, value in values.items() if key != "output_config"})
        config_type = plugin_for_kind(node.kind).configuration_type(values)
        if node.reg is not None and "reg" in node.regs:
            shorthand = parse_reg_path(node.reg, ctx="'reg'")
            named = parse_reg_path(node.regs["reg"], ctx="'regs.reg'")
            if shorthand != named:
                raise ValueError(f"REG_BINDING_CONFLICT: 'reg' {node.reg!r} differs from 'regs.reg' {node.regs['reg']!r}; keep one")
        topology = {key: values[key] for key in config_type.topology_fields if key in values}
        raw_outputs = values.get("output_config")
        if isinstance(raw_outputs, dict):
            for output, fields in raw_outputs.items():
                if isinstance(fields, dict):
                    reject_retired_fields(fields, f"output_config.{output}.")
                    structural = {key: fields[key] for key in config_type.topology_fields if key in fields}
                    if structural:
                        if not isinstance(output, str):
                            raise ValueError("'output_config' names must be strings")
                        node.output_config[output] = structural
        node._plugin_config = parse_plugin_config(config_type, topology)
        node._output_names = node._plugin_config.output_ports
        for output, overrides in node.output_config.items():
            node._output_plugin_configs[output] = parse_plugin_config(config_type, topology, overrides)
        return node

    def configured(self, values: dict[str, object]) -> Node:
        """Return an independent, strictly validated snapshot of plugin parameters."""
        config_type = type(self._plugin_config)
        topology = self._plugin_config.model_dump(exclude_unset=True)
        shared = {key: value for key, value in values.items() if key != "output_config"}
        fields = config_type.model_fields.keys() - config_type.topology_fields

        def parse(base: dict[str, object], settings: dict[str, object], output: str = "") -> NodePluginConfig:
            # Run plugin-specific checks as well as rejecting undeclared or structural keys.
            config = parse_plugin_config(config_type, base, settings, strict=True)
            if unknown := settings.keys() - fields:
                where = f" output_config.{output}" if output else ""
                raise ValueError(f"CONFIG_FIELD: unknown fields{where}: {sorted(unknown)!r}")
            return config

        outputs = values.get("output_config", {})
        if not isinstance(outputs, dict):
            raise ValueError("'output_config' must be a mapping")
        if unknown := outputs.keys() - set(self.outputs):
            raise ValueError(f"CONFIG_OUTPUT: unknown output names: {sorted(unknown, key=str)!r}")
        node = self.model_copy(update={"output_config": dict(self.output_config)})
        node._plugin_config = parse(topology, shared)
        node._output_plugin_configs = {}
        node._binding_assignments = {}
        for output in node.output_config.keys() | outputs.keys():
            extra = outputs.get(output, {})
            if not isinstance(extra, dict):
                raise ValueError(f"output_config.{output} must be a mapping")
            structural = self.output_config.get(output, {})
            node._output_plugin_configs[output] = parse(topology | shared | structural, extra, output)
            node.output_config[output] = structural | extra
        return node

    def validate_configuration(self, input_keys: set[str]) -> None:
        self._plugin_config.validate_node(self, input_keys)
        self._prepare_bindings()

    def configuration_default(self, field: str) -> str:
        return self._plugin_config.profile_default(field)

    def _bind_output_names(self, settings: dict[str, Any]) -> None:
        roles = self._plugin_config.output_ports
        self._output_names = tuple(settings.get("outputs", roles)) if roles else ()
        names = set(self._output_names)
        for alias, target in self.output_aliases.items():
            require_port_key(alias, field="output_aliases")
            if alias in names or target not in names:
                raise ValueError(f"'output_aliases' {alias!r} -> {target!r} must reference a declared output without shadowing it")
        keys = self.output_config.keys() | self.output_regs.keys()
        if names:
            keys |= self.out_paths.keys()
        if unknown := keys - names:
            raise ValueError(f"unknown output names: {sorted(unknown)!r}")

    @property
    def outputs(self) -> tuple[str, ...]:
        return self._output_names

    @computed_field
    @property
    def output_roles(self) -> dict[str, str]:
        return dict(zip(self.outputs, self._plugin_config.output_ports, strict=True))

    @computed_field
    @property
    def sv_type_parameters(self) -> tuple[str, ...]:
        return self._plugin_config.sv_type_parameters

    @property
    def output_settings_scope(self) -> str:
        return self._plugin_config.output_settings_scope or self.kind

    @computed_field
    @property
    def name(self) -> str:
        """返回由父级节点字典键绑定的名称。"""
        return self._name

    @computed_field
    @property
    def sv_name(self) -> str:
        return self.name.replace("/", "_")

    def sv_access(self, output: str = "") -> str:
        return f'{self.sv_name}["{output}"]' if output else self.sv_name

    @computed_field
    @property
    def sv_access_by_output(self) -> dict[str, str]:
        return {output: self.sv_access(output) for output in self.output_groups or [""]}

    @computed_field
    @computed_field
    @property
    def output_groups(self) -> List[str]:
        """返回输出组名称。"""
        return list(self.outputs)

    @computed_field
    @property
    def sources(self) -> List[SourceRef]:
        """将输入 source 归一为上游引用列表。"""
        if self.source is None:
            return []
        entries = self.source.items() if isinstance(self.source, dict) else [("", self.source)]
        result: List[SourceRef] = []
        for key, raw in entries:
            match = _ENDPOINT.fullmatch(str(raw).strip())
            assert match is not None
            result.append(SourceRef(match.group("name"), match.group("output") or "", str(key)))
        return result

    def assignments_for_output(self, output: str) -> List[tuple[str, str]]:
        """合并节点公共配置与输出组覆盖配置。

        Args:
            output: 输出组名称；非数组节点传空字符串

        Returns:
            list[tuple[str, str]]: 按成员名排序的 SystemVerilog 赋值
        """
        values = dict(self._plugin_config.sv_assignments())
        if output in self._output_plugin_configs:
            values.update(self._output_plugin_configs[output].sv_assignments())
        values.update(self._binding_assignments.get(output, []))
        return sorted(values.items())

    def _prepare_bindings(self) -> None:
        """按输出组检查插件绑定并保存补充赋值。"""
        self._binding_assignments.clear()
        if self.exclude:
            return
        for output in self.output_groups or [""]:
            config = self._output_plugin_configs.get(output, self._plugin_config)
            try:
                self._binding_assignments[output] = config.binding_assignments(self.regs_for_output(output))
            except ValueError as exc:
                name = f"{self.name}[{output}]" if output else self.name
                raise ValueError(f"节点 {name!r}: {exc}") from exc

    @computed_field
    @property
    def topology_assignments_by_output(self) -> Dict[str, List[tuple[str, str]]]:
        """Export structural plugin members, never scenario targets."""
        outputs = self.output_groups or [""]
        return {output: self.assignments_for_output(output) for output in outputs}

    def regs_for_output(self, output: str) -> Dict[str, str]:
        """返回一个输出实例使用的寄存器字段。

        Args:
            output: 输出组名称；非数组节点传空字符串

        Returns:
            Dict[str, str]: 按输出组覆盖后的寄存器字段
        """
        values = dict(self.regs)
        if self.reg:
            values.setdefault("reg", self.reg)
        values.update(self.output_regs.get(output, {}))
        return values

    def emitted_regs_for_output(self, output: str) -> Dict[str, str]:
        if not self._plugin_config.owns_register_bindings(self.output_roles.get(output, output)):
            return {}
        return self.regs_for_output(output)

    @property
    def exclusive_control_roles(self) -> tuple[str, ...]:
        return self._plugin_config.exclusive_control_roles

    def register_encoding(self, output: str, role: str, access: str) -> str | None:
        """由对应输出组的插件提供共享配置位编码。

        Args:
            output: 输出组名字，单输出为空字符串
            role: 寄存器字段名字
            access: 节点实例的 SV 访问表达式

        Returns:
            str | None: 插件提供的编码表达式
        """
        return self.config_for_output(output).register_encoding(role, access)

    def config_for_output(self, output: str) -> NodePluginConfig:
        return self._output_plugin_configs.get(output, self._plugin_config)

    @computed_field
    @property
    def port_paths(self) -> List[tuple[str, str, str]]:
        """返回所有声明了 RTL 路径的端口。"""
        ports: List[tuple[str, str, str]] = []
        if self.path:
            ports.append(("tap", "default", self.path))
        if self.in_path:
            ports.append(("in", "default", self.in_path))
        if self.out_path:
            ports.append(("out", "default", self.out_path))
        ports.extend(("in", key, path) for key, path in self.in_paths.items())
        ports.extend(("out", key, path) for key, path in self.out_paths.items())
        return ports


class Tree(BaseModel):
    """按输入顺序管理节点图与可复用的 SV 展开数据。"""

    model_config = ConfigDict(extra="forbid")

    nodes: Dict[str, Node] = Field(description="按输入顺序保存的通用节点声明")

    @model_validator(mode="after")
    def _validate_topology(self, info: ValidationInfo) -> "Tree":
        settings = (info.context or {}).get("plugin", {})
        sv_names = {}
        for name, node in self.nodes.items():
            if not _NODE_NAME.fullmatch(name):
                raise ValueError(f"'nodes' {name!r} 须为 SystemVerilog 名字或由 '/' 分隔的多个名字")
            node._name = name
            try:
                node._bind_output_names(settings.get(node.output_settings_scope, {}))
            except ValueError as exc:
                raise ValueError(f"node {name!r}: {exc}") from exc
            if not node.exclude:
                previous = sv_names.setdefault(node.sv_name, name)
                if previous != name:
                    raise ValueError(f"节点 {previous!r} 和 {name!r} 生成相同的 SV 名字 {node.sv_name!r}")
        dependencies = TopologicalSorter()
        for name, sources in self.sv_sources_by_node.items():
            for source in sources:
                peer = self.nodes.get(source.name)
                if peer is None:
                    raise ValueError(f"节点 {name!r} 的 source 引用不存在: {source.name!r}")
                outputs = peer.outputs
                if not source.output and outputs:
                    choices = ", ".join(repr(output) for output in outputs)
                    raise ValueError(f"节点 {name!r} 的 'source' {source.name!r} 必须指定输出组: {choices}")
                if source.output and source.output not in outputs:
                    raise ValueError(f"节点 {name!r} 的 source 输出不存在: {source.endpoint}；可选输出: {list(outputs) + list(peer.output_aliases)}")
            dependencies.add(name, *(source.name for source in sources))
        try:
            dependencies.prepare()
        except CycleError as exc:
            raise ValueError(f"'source' 成环: {' -> '.join(exc.args[1])}") from exc
        return self

    @computed_field
    @property
    def nodes_ordered(self) -> List[Node]:
        """返回需要生成的节点，顺序与输入一致。"""
        return [node for node in self.nodes.values() if not node.exclude]

    @computed_field
    @property
    def sv_instance_accesses(self) -> List[str]:
        """展开所有节点实例访问表达式。"""
        return [node.sv_access(output) for node in self.nodes_ordered for output in node.output_groups or [""]]

    @computed_field
    @property
    def sv_sources_by_node(self) -> Dict[str, List[SourceRef]]:
        """返回各节点的连接，忽略指向排除节点的引用。"""
        result = {}
        for node in self.nodes_ordered:
            sources = []
            for source in node.sources:
                upstream = self.nodes.get(source.name)
                if upstream is not None:
                    if upstream.exclude:
                        continue
                    output = upstream.output_aliases.get(source.output, source.output)
                    source = SourceRef(source.name, output, source.input_key)
                sources.append(source)
            result[node.name] = sources
        return result

    @computed_field
    @property
    def connectable_slots(self) -> List[SvPortSlot]:
        """展开所有需要 RTL interface 的端口。"""
        slots: List[SvPortSlot] = []
        macros = {}
        for node in self.nodes_ordered:
            for output in node.output_groups or [""]:
                access = node.sv_access(output)
                for role, port_key, path in node._plugin_config.port_paths_for_output(output, node.port_paths):
                    instance = "_".join(item for item in (node.sv_name, output, role, port_key) if item)
                    suffix = instance.upper()
                    identity = (node.name, output, role, port_key)
                    if suffix in macros:
                        raise ValueError(f"端口 {macros[suffix]!r} 和 {identity!r} 生成相同的路径宏 {suffix!r}")
                    macros[suffix] = identity
                    slots.append(SvPortSlot(access, role, port_key, path, instance, suffix, f"_PATH_DISABLE_{suffix}"))
        return slots
