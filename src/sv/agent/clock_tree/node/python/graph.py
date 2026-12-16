from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .base import Node


@dataclass(frozen=True)
class SourceRef:
    name: str
    output: str = ""
    input_key: str = ""

    @property
    def endpoint(self) -> str:
        return f"{self.name}[{self.output}]" if self.output else self.name


class GraphEdit:
    """Apply plugin graph edits before validating the generated topology."""

    def __init__(self, nodes: dict[str, Node]):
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
                    self._resolve(source.name, source.output).endpoint
                    if source.name in self._redirects else source.endpoint
                )
                for source in sources
            }
            node.source = rewritten if isinstance(node.source, dict) else rewritten[""]
        return self.nodes

    def _resolve(self, name: str, output: str) -> SourceRef:
        key = (name, output)
        chain: dict[tuple[str, str], None] = {}
        while key not in self._resolved:
            if key in chain:
                path = " -> ".join(SourceRef(*item).endpoint for item in (*chain, key))
                raise ValueError(f"source 重定向成环: {path}")
            chain[key] = None
            upstream = self._redirects[key[0]].get(key[1])
            if upstream is None:
                raise ValueError(f"source 重定向引用的输出不存在: 节点 {key[0]!r}，输出 {key[1]!r}")
            if upstream.name not in self._redirects:
                original = SourceRef(name, output).endpoint
                target = self.nodes.get(upstream.name)
                if target is None:
                    raise ValueError(f"source 重定向 {original!r} 引用不存在: {upstream.endpoint!r}")
                if (not target.exclude and (target.outputs or upstream.output)
                        and upstream.output not in target.outputs):
                    raise ValueError(f"source 重定向 {original!r} 引用的输出不存在: "
                                     f"节点 {upstream.name!r}，输出 {upstream.output!r}")
                break
            key = (upstream.name, upstream.output)
        else:
            upstream = self._resolved[key]
        self._resolved.update(dict.fromkeys(chain, upstream))
        return upstream
