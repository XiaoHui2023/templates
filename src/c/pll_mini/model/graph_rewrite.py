from __future__ import annotations

from node.base import NodeBase

from .source_ref import parse_source_endpoint, validate_source_ref


def resolve_virtual_outputs(
    nodes: dict[str, NodeBase],
    removed_ports: set[tuple[str, str]],
    omitted: set[str],
) -> dict[str, NodeBase]:
    redirects = {
        name: outputs
        for name, node in nodes.items()
        if (outputs := node.virtual_outputs()) is not None
    }
    if not redirects:
        return nodes

    physical = {name: node for name, node in nodes.items() if name not in redirects}
    resolved: dict[tuple[str, str], str | None] = {}

    def resolve(name: str, output: str, context: str, *, required: bool) -> str | None:
        key = (name, output)
        chain: set[tuple[str, str]] = set()
        while key not in resolved:
            alias, port = key
            alias_context = f"nodes[{alias!r}].source[{port!r}]"
            if key in chain:
                raise ValueError(f"{alias_context}: virtual source cycle (from {context})")
            chain.add(key)
            if key in removed_ports:
                if not required:
                    endpoint = None
                    break
                raise ValueError(f"{context}: virtual node {alias!r} output {port!r} was excluded")
            raw = redirects[alias].get(port)
            if raw is None:
                raise ValueError(f"{context}: virtual node {alias!r} has no output {port!r}")
            peer, group = parse_source_endpoint(raw, ctx=alias_context)
            if peer not in redirects:
                if peer in omitted and not required:
                    endpoint = None
                    break
                validate_source_ref(raw, physical, ctx=alias_context)
                endpoint = f"{peer}[{group}]" if group else peer
                break
            key = (peer, group)
        else:
            endpoint = resolved[key]
        resolved.update(dict.fromkeys(chain, endpoint))
        return endpoint

    for name, node in physical.items():
        refs = node.input_refs()
        replacements = {}
        for key, raw in refs.items():
            context = f"nodes[{name!r}].source[{key!r}]"
            peer, port = parse_source_endpoint(raw, ctx=context)
            if peer in redirects:
                replacement = resolve(peer, port, context, required=True)
                assert replacement is not None
                replacements[key] = replacement
        if replacements:
            physical[name] = node.replace_input_refs(refs | replacements)

    # Still diagnose malformed dormant links, except those cut by exclusion.
    for name, outputs in redirects.items():
        for output in outputs:
            if (name, output) not in resolved:
                resolve(name, output, f"nodes[{name!r}].source[{output!r}]", required=False)
    return physical
