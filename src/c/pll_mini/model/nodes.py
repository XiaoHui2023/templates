from __future__ import annotations

import re
from typing import Any, Dict, List
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializeAsAny,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    computed_field,
    field_validator,
    model_validator,
)
from node.base import NodeBase
from node.registry import node_plugin, parse_node
from model.source_ref import parse_source_endpoint, validate_nodes_source_refs
from reg_paths import validate_reg_path

Node = SerializeAsAny[NodeBase]
_SV_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_EXCLUDE_BOOL = TypeAdapter(bool)


def node_has_upstream_ref(node: NodeBase) -> bool:
    return bool(node.input_refs())


def upstream_peer_names(node: NodeBase) -> List[str]:
    return list(
        dict.fromkeys(
            parse_source_endpoint(raw, ctx=f"nodes[{node.name!r}].source")[0]
            for raw in node.input_refs().values()
        )
    )


def _is_omitted_node(value: Any, *, ctx: str = "nodes") -> bool:
    """Apply the node schema's boolean semantics before building the graph."""
    if value is None:
        return True
    if isinstance(value, NodeBase):
        return value.exclude
    if not isinstance(value, dict) or "exclude" not in value:
        return False
    try:
        return _EXCLUDE_BOOL.validate_python(value["exclude"])
    except ValidationError as exc:
        raise ValueError(f"{ctx}.exclude: expected a boolean value") from exc


def _bind_public_ports(nodes, names_by_plugin):
    """Bind externally named ports to the plugin's channel order."""
    if not names_by_plugin:
        return nodes
    mappings = {}
    for name, item in nodes.items():
        if not isinstance(item, dict) or _is_omitted_node(item, ctx=f"nodes[{name!r}]"):
            continue
        scope, ports = node_plugin(name, item).output_contract(item)
        names = names_by_plugin.get(scope)
        if names is None or not ports:
            continue
        if (len(names) != len(ports) or len(set(names)) != len(names)
                or any(not re.fullmatch(r"[A-Za-z0-9_]+", port) for port in names)):
            raise ValueError(f"settings.plugin.{scope}.outputs: expected {len(ports)} distinct port names")
        mappings[name] = dict(zip(names, ports))
    if not mappings:
        return nodes

    def bind_source(raw, ctx):
        if not isinstance(raw, str) or not raw:
            return raw
        name, port = parse_source_endpoint(raw, ctx=ctx)
        if name not in mappings or not port:
            return raw
        if port not in mappings[name]:
            raise ValueError(f"{ctx}: unknown output {port!r}; expected {list(mappings[name])!r}")
        return f"{name}[{mappings[name][port]}]"

    result = {}
    for name, item in nodes.items():
        if isinstance(item, dict) and not _is_omitted_node(item, ctx=f"nodes[{name!r}]"):
            item = dict(item)
            ctx = f"nodes[{name!r}]"
            source = item.get("source")
            if isinstance(source, dict):
                item["source"] = {key: bind_source(value, f"{ctx}.source") for key, value in source.items()}
            elif source is not None:
                item["source"] = bind_source(source, f"{ctx}.source")
            if name in mappings:
                mapping = mappings[name]
                for field in ("output_config", "output_regs", "freq"):
                    values = item.get(field)
                    if isinstance(values, dict):
                        if values.keys() - mapping.keys():
                            raise ValueError(f"{ctx}.{field}: expected output names {list(mapping)!r}")
                        item[field] = {mapping[key]: value for key, value in values.items()}
        result[name] = item
    return result


def _exclude_unused_ancestors(nodes: dict[str, Any]) -> dict[str, Any]:
    removed = {
        name
        for name, item in nodes.items()
        if _is_omitted_node(item, ctx=f"nodes[{name!r}]")
    }
    explicit = list(removed)
    parents: dict[str, set[str]] = {}
    consumers: dict[str, set[str]] = {name: set() for name in nodes}
    terminal_demand: dict[str, bool] = {}
    standalone_initialization: dict[str, bool] = {}
    independent_targets: dict[str, bool] = {}
    for name, item in nodes.items():
        if isinstance(item, NodeBase):
            refs = item.input_refs()
            standalone_initialization[name] = item.standalone_initialization
            terminal_demand[name] = item.demand_from_config(item)
            independent_targets[name] = item.is_target and terminal_demand[name]
        elif isinstance(item, dict):
            if name not in removed and "frequence" in item:
                raise ValueError(f"nodes[{name!r}].frequence: use 'freq' in Hz")
            plugin = node_plugin(name, item)
            refs = plugin.input_refs_from_config(item)
            standalone_initialization[name] = plugin.standalone_initialization
            terminal_demand[name] = plugin.demand_from_config(item)
            independent_targets[name] = plugin.is_target and terminal_demand[name]
        else:
            refs = {}
            terminal_demand[name] = True
            standalone_initialization[name] = True
            independent_targets[name] = True
        parents[name] = set()
        for raw in refs.values():
            try:
                parent, _ = parse_source_endpoint(raw, ctx=f"nodes[{name!r}].source")
            except ValueError:
                continue
            if parent in consumers:
                parents[name].add(parent)
                consumers[parent].add(name)
    passive = []
    for name, item in nodes.items():
        if (
            name not in removed
            and not consumers[name]
            and not terminal_demand[name]
            and not standalone_initialization[name]
        ):
            # An unused terminal may still contain invalid public input fields.
            if isinstance(item, dict):
                parse_node(name, item)
            removed.add(name)
            passive.append(name)
    # Passive cleanup preserves initialization; explicit exclusion revokes its
    # exclusive producers, but cannot revoke another retained target.
    _prune_ancestors(passive, parents, consumers, removed, terminal_demand)
    _prune_ancestors(explicit, parents, consumers, removed, independent_targets)
    return {name: item for name, item in nodes.items() if name not in removed}


def _prune_ancestors(
    pending: list[str],
    parents: dict[str, set[str]],
    consumers: dict[str, set[str]],
    removed: set[str],
    protected: dict[str, bool],
) -> None:
    while pending:
        child = pending.pop()
        for parent in parents[child]:
            consumers[parent].discard(child)
            if (
                not consumers[parent]
                and parent not in removed
                and not protected[parent]
            ):
                removed.add(parent)
                pending.append(parent)


class ExtraRegEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        ...,
        min_length=1,
        description="寄存器模型路径，按 `.` 分隔，可带比特范围。",
    )
    value: int = Field(..., description="写入该 field 的整数值。")

    @field_validator("path")
    @classmethod
    def _validate_path_syntax(cls, value: str) -> str:
        validate_reg_path(value, ctx="extra_regs.path")
        return value


class Tree(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nodes: Dict[str, Node] = Field(
        ...,
        min_length=1,
        description="节点表，键即节点名；节点体内勿填 name。",
    )
    extra_regs: List[ExtraRegEntry] = Field(
        default_factory=list,
        description="普通器件初始化数组中的附加寄存器 field 列表。",
    )

    @model_validator(mode="before")
    @classmethod
    def _normalize_nodes_input(cls, data: Any, info: ValidationInfo) -> Any:
        if not isinstance(data, dict):
            return data
        nodes = data.get("nodes")
        if nodes is None:
            return data
        if isinstance(nodes, list):
            as_dict: dict[str, Any] = {}
            for index, item in enumerate(nodes):
                if _is_omitted_node(item, ctx=f"nodes[{index}]") and not (
                    isinstance(item, dict) and item.get("name")
                ):
                    continue
                if not isinstance(item, dict):
                    as_dict[str(item)] = item
                    continue
                node_name = item.get("name")
                if not node_name:
                    raise ValueError(
                        "nodes 为列表时每项须含 name；请改用 dict，以键为 name"
                    )
                body = {k: v for k, v in item.items() if k != "name"}
                as_dict[str(node_name)] = body
            nodes = as_dict
        if not isinstance(nodes, dict):
            return data
        nodes = _bind_public_ports(nodes, (info.context or {}).get("output_names", {}))
        nodes = _exclude_unused_ancestors(nodes)
        normalized: dict[str, Any] = {}
        for key, item in nodes.items():
            if _is_omitted_node(item, ctx=f"nodes[{key!r}]"):
                continue
            if not _SV_ID.match(key):
                raise ValueError(f"nodes 键 {key!r} 须为合法 SystemVerilog 名字")
            if isinstance(item, dict):
                if "name" in item:
                    raise ValueError(
                        f"nodes[{key!r}] 体内不可含 name，以字典键 {key!r} 为准"
                    )
                normalized[key] = item
            else:
                normalized[key] = item
        return {**data, "nodes": normalized}

    @field_validator("nodes", mode="before")
    @classmethod
    def _build_nodes_from_keys(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        built: Dict[str, Node] = {}
        for key, item in value.items():
            if _is_omitted_node(item, ctx=f"nodes[{key!r}]"):
                continue
            if isinstance(item, NodeBase):
                object.__setattr__(item, "_name", key)
                built[key] = item
                continue
            node = parse_node(key, item)
            object.__setattr__(node, "_name", key)
            built[key] = node
        return built

    @computed_field(  # type: ignore[prop-decorator]
        description="nodes 值的有序列表；YAML 与 model_validate 不可传入。",
    )
    @property
    def nodes_ordered(self) -> List[Node]:
        return list(self.nodes.values())

    @computed_field(  # type: ignore[prop-decorator]
        description="由各节点 source 反查；键为器件名，值为以其为前级的子节点名列表。",
    )
    @property
    def children_by_node(self) -> Dict[str, List[str]]:
        return build_children_map(self.nodes)

    @model_validator(mode="after")
    def _validate_nodes_graph(self) -> Tree:
        validate_nodes_graph(self.nodes)
        return self


def build_children_map(nodes: Dict[str, Node]) -> Dict[str, List[str]]:
    children: Dict[str, List[str]] = {key: [] for key in nodes}
    for child_name, node in nodes.items():
        for parent_name in upstream_peer_names(node):
            children[parent_name].append(child_name)
    for key in children:
        children[key].sort()
    return children


def validate_nodes_graph(nodes: Dict[str, Node]) -> None:
    """校验 source、mux.source 等前级引用与输出名。

    Raises:
        ValueError: 引用节点不存在或输出名非法时。
    """
    validate_nodes_source_refs(nodes)
    from collections import deque

    children = build_children_map(nodes)
    pending = {name: len(upstream_peer_names(node)) for name, node in nodes.items()}
    queue = deque(name for name, count in pending.items() if count == 0)
    while queue:
        name = queue.popleft()
        for child in children[name]:
            pending[child] -= 1
            if pending[child] == 0:
                queue.append(child)
    remaining = {name for name, count in pending.items() if count > 0}
    if remaining:
        current = next(name for name in nodes if name in remaining)
        chain = []
        while current not in chain:
            chain.append(current)
            current = next(
                peer
                for peer in upstream_peer_names(nodes[current])
                if peer in remaining
            )
        cycle = chain[chain.index(current) :] + [current]
        raise ValueError("nodes.source 存在循环引用: " + " -> ".join(cycle))
