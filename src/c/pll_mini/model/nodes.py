from __future__ import annotations

from typing import Any, Dict, List
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializeAsAny,
    TypeAdapter,
    ValidationError,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic_core import InitErrorDetails, PydanticCustomError
from diagnostics import field_error
from node.base import NodeBase
from node.registry import PLUGIN_TYPES, normalize_node_item, parse_node
from model.graph_rewrite import resolve_virtual_outputs
from model.source_ref import parse_source_endpoint, source_location, validate_node_name, validate_nodes_source_refs
from reg_paths import validate_reg_path

Node = SerializeAsAny[NodeBase]
_EXCLUDE_BOOL = TypeAdapter(bool)
_Vertex = tuple[str, str]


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


def _exclude_unused_ancestors(
    nodes: dict[str, Any],
) -> tuple[dict[str, Any], set[_Vertex], set[str], set[str]]:
    nodes = {
        name: normalize_node_item(item) if isinstance(item, dict) else item
        for name, item in nodes.items()
    }
    omitted = {
        name
        for name, item in nodes.items()
        if _is_omitted_node(item, ctx=f"nodes[{name!r}]")
    }
    sources: dict[_Vertex, dict[str, str]] = {}
    virtual: dict[str, dict[str, str]] = {}
    terminal_demand: dict[_Vertex, bool] = {}
    standalone_initialization: dict[_Vertex, bool] = {}
    independent_targets: dict[_Vertex, bool] = {}
    for name, item in nodes.items():
        if isinstance(item, NodeBase):
            plugin = type(item)
        elif isinstance(item, dict):
            kind = item.get("kind")
            plugin = (
                PLUGIN_TYPES.get(kind, NodeBase) if isinstance(kind, str) else NodeBase
            )
        else:
            plugin = None
        outputs = plugin.virtual_outputs_from_config(item) if plugin else None
        if outputs is not None:
            virtual[name] = outputs
            for port, raw in outputs.items():
                sources[name, port] = {"": raw}
            continue
        key = (name, "")
        sources[key] = plugin.input_refs_from_config(item) if plugin else {}
        terminal_demand[key] = plugin.demand_from_config(item) if plugin else True
        standalone_initialization[key] = plugin.standalone_initialization if plugin else True
        independent_targets[key] = plugin.is_target and terminal_demand[key] if plugin else True

    parents: dict[_Vertex, set[_Vertex]] = {key: set() for key in sources}
    consumers: dict[_Vertex, set[_Vertex]] = {key: set() for key in sources}
    removed = {key for key in sources if key[0] in omitted}
    explicit = list(removed)
    # An unreferenced virtual port must not keep its producer alive.
    pending = list(terminal_demand) + [key for key in explicit if key[0] in virtual]
    visited: set[_Vertex] = set()
    while pending:
        key = pending.pop()
        if key in visited:
            continue
        visited.add(key)
        for raw in sources[key].values():
            try:
                parent, port = parse_source_endpoint(raw, ctx=f"nodes[{key[0]!r}].source")
            except ValueError:
                continue
            peer = (parent, port if parent in virtual else "")
            if peer in sources:
                parents[key].add(peer)
                consumers[peer].add(key)
                if parent in virtual:
                    pending.append(peer)
    passive = []
    for key, demand in terminal_demand.items():
        if (
            key not in removed
            and not consumers[key]
            and not demand
            and not standalone_initialization[key]
        ):
            removed.add(key)
            passive.append(key)
    check_passive = {name for name, _ in passive}
    # Passive cleanup preserves initialization; explicit exclusion revokes its
    # exclusive producers, but cannot revoke another retained target.
    _prune_ancestors(passive, parents, consumers, removed, terminal_demand)
    _prune_ancestors(explicit, parents, consumers, removed, independent_targets)
    for name in nodes:
        if name in virtual:
            outputs = virtual[name]
            if outputs and all((name, port) in removed for port in outputs):
                omitted.add(name)
        elif (name, "") in removed:
            omitted.add(name)
    return (
        nodes,
        {key for key in removed if key[0] in virtual},
        omitted,
        check_passive,
    )


def _prune_ancestors(
    pending: list[_Vertex],
    parents: dict[_Vertex, set[_Vertex]],
    consumers: dict[_Vertex, set[_Vertex]],
    removed: set[_Vertex],
    protected: dict[_Vertex, bool],
) -> None:
    while pending:
        child = pending.pop()
        for parent in parents[child]:
            consumers[parent].discard(child)
            if (
                not consumers[parent]
                and parent not in removed
                and not protected.get(parent, False)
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
        description="节点表，键即节点名。",
    )
    extra_regs: List[ExtraRegEntry] = Field(
        default_factory=list,
        description="普通器件初始化数组中的附加寄存器 field 列表。",
    )

    @model_validator(mode="before")
    @classmethod
    def _normalize_nodes_input(cls, data: Any) -> Any:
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
        nodes, removed_ports, omitted, check_passive = _exclude_unused_ancestors(nodes)
        built: Dict[str, Node] = {}
        issues: list[InitErrorDetails] = []
        for key, item in nodes.items():
            if key in omitted and key not in check_passive:
                continue
            if key not in omitted:
                try:
                    validate_node_name(key)
                except ValueError as exc:
                    issues.append(InitErrorDetails(
                        type=PydanticCustomError("node_name", "{message}", {"message": str(exc)}),
                        loc=("nodes", key), input=key,
                    ))
                    continue
            try:
                node = item if isinstance(item, NodeBase) else parse_node(key, item, normalized=True)
            except ValidationError as exc:
                issues.extend(InitErrorDetails(
                    type=PydanticCustomError(error["type"], "{message}", {"message": error["msg"]}),
                    loc=("nodes", key, *error["loc"]),
                    input=error["input"],
                ) for error in exc.errors(include_url=False))
                continue
            if key not in omitted:
                object.__setattr__(node, "_name", key)
                built[key] = node
        if issues:
            raise ValidationError.from_exception_data(cls.__name__, issues)
        return {**data, "nodes": resolve_virtual_outputs(built, removed_ports, omitted)}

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
        node = nodes[cycle[0]]
        key, raw = next((key, raw) for key, raw in node.input_refs().items()
                        if parse_source_endpoint(raw, ctx="source")[0] == cycle[1])
        raise field_error(source_location(node, key), "clock_topology",
                          "循环引用: " + " -> ".join(cycle), raw)
