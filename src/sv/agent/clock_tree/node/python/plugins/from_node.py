from __future__ import annotations

from typing import TYPE_CHECKING

from ..config import GraphOnlyPluginConfig

if TYPE_CHECKING:
    from ..base import Node
    from ..graph import GraphEdit


class FromConfig(GraphOnlyPluginConfig):
    """A virtual connection, removed before SystemVerilog generation."""

    def rewrite_graph(self, node: Node, graph: GraphEdit) -> None:
        sources = node.sources
        if node.outputs:
            outputs = {source.input_key: source for source in sources}
            if outputs.keys() != set(node.outputs):
                raise ValueError(f"节点 {node.name!r} 的 'from' 要求 'source' 键与 'outputs' 一致")
        else:
            if len(sources) != 1:
                raise ValueError(f"节点 {node.name!r} 的 'from' 需要一个 'source'")
            outputs = {"": sources[0]}
        graph.redirect(node.name, outputs)
