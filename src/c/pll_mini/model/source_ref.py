from __future__ import annotations

import re
from typing import Any, Mapping, Protocol

from diagnostics import InputLocation, field_error
from reg_paths import node_output_groups

_NODE_PART = r"[A-Za-z_][A-Za-z0-9_$]*"
_NODE_PATH = rf"{_NODE_PART}(?:(?:/|\r?\n){_NODE_PART})*"
_NODE_NAME = re.compile(_NODE_PATH)
_SOURCE_ENDPOINT = re.compile(rf"(?P<device>{_NODE_PATH})(?:\[(?P<group>[^\]]+)\])?")
_GROUP_KEY_RE = re.compile(r"^[A-Za-z0-9_]+$")


class _PeerNode(Protocol):
    kind: str

    is_target: bool


def normalize_source_endpoint_input(raw: Any, *, ctx: str) -> str:
    if isinstance(raw, str):
        return raw.strip()
    raise ValueError(f"{ctx} 前级引用 {raw!r} 应为字符串")


def validate_node_name(name: str) -> None:
    if not _NODE_NAME.fullmatch(name):
        raise ValueError(
            f"nodes[{name!r}]: invalid node name; expected identifier segments separated by '/' or a line break"
        )


def parse_source_endpoint(raw: Any, *, ctx: str) -> tuple[str, str]:
    """解析前级引用语法：器件名，或多路输出时的 器件名[输出名]。"""
    text = normalize_source_endpoint_input(raw, ctx=ctx)
    match = _SOURCE_ENDPOINT.fullmatch(text)
    if not match:
        raise ValueError(f"{ctx} 前级引用 {raw!r} 应为器件名或 器件名[输出名] 形式")
    device = match.group("device")
    group_text = match.group("group")
    out_group = group_text if group_text is not None else ""
    if out_group and not _GROUP_KEY_RE.fullmatch(out_group):
        raise ValueError(
            f"{ctx} 前级引用 {raw!r} 中输出名 {out_group!r} 应为合法 SystemVerilog 名字"
        )
    return device, out_group


def _peer_kind_label(peer: _PeerNode) -> str:
    return peer.kind


def _format_allowed_outputs(groups: list[str]) -> str:
    return "、".join(groups)


def _output_name_confusion_hint(
    out_group: str,
    *,
    device: str,
    nodes: Mapping[str, _PeerNode],
) -> str:
    if out_group not in nodes or out_group == device:
        return ""
    other = nodes[out_group]
    if other.is_target:
        return (
            f"；nodes 中有 clk 节点 {out_group!r}，不能当作 {device!r} 的输出名或前级"
        )
    return f"；nodes 中有节点 {out_group!r}（{other.kind}），这不是 {device!r} 的输出名"


def source_location(node: Any, key: str) -> InputLocation:
    location = ("nodes", node.name, "source")
    if isinstance(node.source, dict):
        # A single-output link may expose the only input under an empty port name.
        if not key and key not in node.source and len(node.source) == 1:
            key = next(iter(node.source))
        original_key = node.input_config_key(key)
        if original_key is not None:
            return (*location, original_key)
    return location


def checked_source_endpoint(raw: str, location: InputLocation) -> tuple[str, str]:
    try:
        return parse_source_endpoint(raw, ctx="source")
    except ValueError as exc:
        raise field_error(location, "clock_topology", str(exc), raw) from exc


def validate_source_ref(
    raw: str,
    nodes: Mapping[str, _PeerNode],
    *,
    location: InputLocation,
) -> None:
    """校验前级引用的器件存在、可作前级，且输出名与器件多路输出规则一致。"""
    def issue(message: str):
        return field_error(location, "clock_topology", message, raw)

    device, out_group = checked_source_endpoint(raw, location)
    if device not in nodes:
        raise issue(f"引用器件 {device!r} 不在 nodes 中")
    peer = nodes[device]
    label = _peer_kind_label(peer)

    if peer.is_target:
        raise issue(
            f"引用 {raw!r}：节点 {device!r} 为 {label}，"
            f"只做频率终点、无输出，不可作为其它节点的前级"
        )

    groups = node_output_groups(peer)
    if not groups:
        if out_group:
            raise issue(
                f"引用 {raw!r}：{device!r} 为 {label}，"
                f"仅单路输出、无命名输出端口，应写 {device!r} "
                f"而非 {device}[{out_group}]"
            )
        return

    allowed = _format_allowed_outputs(groups)
    if not out_group:
        example = f"{device}[{groups[0]}]"
        raise issue(
            f"引用 {raw!r}：{device!r} 为 {label}，"
            f"有多路输出，应写 {example} 等形式；允许的名字为 {allowed}"
        )
    if out_group not in groups:
        hint = _output_name_confusion_hint(out_group, device=device, nodes=nodes)
        raise issue(
            f"引用 {raw!r}：输出名 {out_group!r} 不是 {device!r} "
            f"的有效输出；允许的名字为 {allowed}{hint}"
        )


def validate_nodes_source_refs(
    nodes: Mapping[str, Any],
) -> None:
    """遍历各节点 source / mux.source，校验全部前级引用。"""
    for key, node in nodes.items():
        name = getattr(node, "name", key)
        if name != key:
            raise ValueError(f"nodes[{key!r}] 的 name 字段 {name!r} 应与字典键一致")
        for input_key, peer in node.input_refs().items():
            validate_source_ref(
                peer, nodes, location=source_location(node, input_key)
            )
