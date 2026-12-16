from __future__ import annotations

from typing import TYPE_CHECKING

from schema_error import field_error

from ..config import GraphOnlyPluginConfig

if TYPE_CHECKING:
    from ..base import Node
    from ..graph import GraphEdit


class FromConfig(GraphOnlyPluginConfig):
    """A virtual connection, removed before SystemVerilog generation."""

    def rewrite_graph(self, node: Node, graph: GraphEdit) -> None:
        sources = node.sources
        location = ("nodes", node.name, "source")
        if node.outputs:
            outputs = {source.input_key: source for source in sources}
            if outputs.keys() != set(node.outputs):
                raise field_error(location, "clock_topology", "'from' 要求 'source' 键与 'outputs' 一致", node.source)
        else:
            if len(sources) != 1:
                raise field_error(location, "clock_topology", "'from' 需要一个 'source'", node.source)
            outputs = {"": sources[0]}
        for output in outputs:
            binding = next(iter(node.register_inputs(output).values()), None)
            if binding is not None:
                raise field_error(binding.location, "register_binding", "'from' 不绑定寄存器字段", binding.path)
        graph.redirect(node.name, outputs)
