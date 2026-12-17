from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from schema_error import field_error

if TYPE_CHECKING:
    from pydantic import ValidationError

    from .base import Node


@dataclass(frozen=True)
class SourceRef:
    name: str
    output: str = ""
    input_key: str = ""

    @property
    def endpoint(self) -> str:
        return f"{self.name}[{self.output}]" if self.output else self.name

    def validate_target(self, owner: Node, nodes: dict[str, Node]) -> None:
        target = nodes.get(self.name)
        if target is None:
            message = f"引用节点 {self.name!r} 不存在"
        elif target.exclude or self.output in (target.outputs or ("",)):
            return
        elif not self.output:
            message = f"引用节点 {self.name!r} 须指定输出；可选输出为 {target.outputs!r}"
        elif not target.outputs:
            message = f"引用节点 {self.name!r} 没有具名输出；请使用 {self.name!r}"
        else:
            message = f"引用节点 {self.name!r} 的输出 {self.output!r} 不存在；可选输出为 {target.outputs!r}"
        raise self.topology_error(owner, message)

    def topology_error(self, owner: Node, message: str) -> ValidationError:
        location = ("nodes", owner.name, "source")
        if isinstance(owner.source, dict):
            location += (self.input_key,)
        return field_error(location, "clock_topology", message, self.endpoint)


def validate_sources(nodes: dict[str, Node], sources_by_node: dict[str, list[SourceRef]]) -> None:
    done: set[str] = set()
    for start, sources in sources_by_node.items():
        if start in done:
            continue
        active = {start: 0}
        stack = [(start, iter(sources))]
        while stack:
            owner, inputs = stack[-1]
            source = next(inputs, None)
            if source is None:
                stack.pop()
                del active[owner]
                done.add(owner)
                continue
            source.validate_target(nodes[owner], nodes)
            upstream = source.name
            if upstream in active:
                cycle = list(active)[active[upstream]:] + [upstream]
                raise source.topology_error(nodes[owner], "source cycle: " + " -> ".join(cycle))
            if upstream not in done:
                active[upstream] = len(stack)
                stack.append((upstream, iter(sources_by_node[upstream])))


class GraphEdit:
    """Apply plugin graph edits before validating the generated topology."""

    def __init__(self, nodes: dict[str, Node]):
        self._input_nodes = nodes
        self.nodes = dict(nodes)
        self._redirects: dict[str, dict[str, SourceRef]] = {}
        self._resolved: dict[tuple[str, str], SourceRef] = {}

    def redirect(self, name: str, outputs: dict[str, SourceRef]) -> None:
        """Replace a node's outputs with upstream references and remove the node."""
        del self.nodes[name]
        self._redirects[name] = outputs

    def finish(self) -> dict[str, Node]:
        if not self._redirects:
            return self.nodes
        for name, outputs in self._redirects.items():
            for output in outputs:
                self._resolve(name, output)
        for node in self.nodes.values():
            if node.exclude:
                continue
            sources = node.sources
            if not any(source.name in self._redirects for source in sources):
                continue
            rewritten = {
                source.input_key: (
                    self._resolve(source.name, source.output, (node, source)).endpoint
                    if source.name in self._redirects else source.endpoint
                )
                for source in sources
            }
            node.source = rewritten if isinstance(node.source, dict) else rewritten[""]
        return self.nodes

    def _resolve(self, name: str, output: str, edge: tuple[Node, SourceRef] | None = None) -> SourceRef:
        key = (name, output)
        chain: dict[tuple[str, str], None] = {}
        while key not in self._resolved:
            if key in chain:
                path = " -> ".join(SourceRef(*item).endpoint for item in (*chain, key))
                assert edge is not None
                raise edge[1].topology_error(edge[0], f"source 重定向成环: {path}")
            chain[key] = None
            upstream = self._redirects[key[0]].get(key[1])
            if upstream is None:
                assert edge is not None
                raise edge[1].topology_error(
                    edge[0], f"source 重定向引用的输出不存在: 节点 {key[0]!r}，输出 {key[1]!r}",
                )
            owner = self._input_nodes[key[0]]
            if upstream.name not in self._redirects:
                upstream.validate_target(owner, self.nodes)
                break
            edge = owner, upstream
            key = (upstream.name, upstream.output)
        else:
            upstream = self._resolved[key]
        self._resolved.update(dict.fromkeys(chain, upstream))
        return upstream
