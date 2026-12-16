from __future__ import annotations

from diagnostics import InputLocation, field_error
from node.base import NodeBase

from .source_ref import checked_source_endpoint, source_location, validate_source_ref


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

    def resolve(name: str, output: str, location: InputLocation, reference: str, *, required: bool) -> str | None:
        key = (name, output)
        chain: set[tuple[str, str]] = set()
        while key not in resolved:
            alias, port = key
            alias_location = source_location(nodes[alias], port)
            if key in chain:
                raise field_error(location, "clock_topology", "virtual source cycle", reference)
            chain.add(key)
            if key in removed_ports:
                if not required:
                    endpoint = None
                    break
                raise field_error(location, "clock_topology",
                                  f"virtual node {alias!r} output {port!r} was excluded", reference)
            raw = redirects[alias].get(port)
            if raw is None:
                raise field_error(location, "clock_topology",
                                  f"virtual node {alias!r} has no output {port!r}", reference)
            peer, group = checked_source_endpoint(raw, alias_location)
            if peer not in redirects:
                if peer in omitted and not required:
                    endpoint = None
                    break
                validate_source_ref(raw, physical, location=alias_location)
                endpoint = f"{peer}[{group}]" if group else peer
                break
            location, reference = alias_location, raw
            key = (peer, group)
        else:
            endpoint = resolved[key]
        resolved.update(dict.fromkeys(chain, endpoint))
        return endpoint

    for name, node in physical.items():
        refs = node.input_refs()
        replacements = {}
        for key, raw in refs.items():
            location = source_location(node, key)
            peer, port = checked_source_endpoint(raw, location)
            if peer in redirects:
                replacement = resolve(peer, port, location, raw, required=True)
                assert replacement is not None
                replacements[key] = replacement
        if replacements:
            physical[name] = node.replace_input_refs(refs | replacements)

    # Still diagnose malformed dormant links, except those cut by exclusion.
    for name, outputs in redirects.items():
        for output, raw in outputs.items():
            if (name, output) not in resolved:
                resolve(name, output, source_location(nodes[name], output), raw, required=False)
    return physical
