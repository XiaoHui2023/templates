from __future__ import annotations

import re
from typing import Any, Mapping, Protocol

from reg_paths import node_output_groups

_SOURCE_ENDPOINT = re.compile(
    r"^(?P<device>[A-Za-z_][A-Za-z0-9_$]*)(?:\[(?P<group>[^\]]+)\])?$"
)
_GROUP_KEY_RE = re.compile(r"^[A-Za-z0-9_]+$")


class _PeerNode(Protocol):
    kind: str

    @property
    def output_groups(self) -> list[str]: ...


def normalize_source_endpoint_input(raw: Any, *, ctx: str) -> str:
    if isinstance(raw, str):
        return raw.strip()
    raise ValueError(f"{ctx} 前级引用 {raw!r} 应为字符串")


def parse_source_endpoint(raw: Any, *, ctx: str) -> tuple[str, str]:
    """解析前级引用语法：器件名，或多路输出时的 器件名[输出名]。"""
    text = normalize_source_endpoint_input(raw, ctx=ctx)
    match = _SOURCE_ENDPOINT.match(text)
    if not match:
        raise ValueError(f"{ctx} 前级引用 {raw!r} 应为器件名或 器件名[输出名] 形式")
    device = match.group("device")
    group_text = match.group("group")
    out_group = group_text if group_text is not None else ""
    if out_group and not _GROUP_KEY_RE.match(out_group):
        raise ValueError(
            f"{ctx} 前级引用 {raw!r} 中输出名 {out_group!r} 应为合法 SystemVerilog 名字"
        )
    return device, out_group


def validate_source_ref(
    raw: str,
    nodes: Mapping[str, _PeerNode],
    *,
    ctx: str,
) -> None:
    """校验前级存在，引用与插件声明的命名输出一致。"""
    device, out_group = parse_source_endpoint(raw, ctx=ctx)
    if device not in nodes:
        raise ValueError(f"{ctx} 引用器件 {device!r} 不在 nodes 中")
    peer = nodes[device]
    groups = node_output_groups(peer)
    if not groups:
        if out_group:
            raise ValueError(
                f"{ctx} 引用 {raw!r}：{device!r} 为 {peer.kind}，"
                f"无命名输出端口，应写 {device!r} "
                f"而非 {device}[{out_group}]"
            )
        return

    allowed = "、".join(groups)
    if not out_group:
        example = f"{device}[{groups[0]}]"
        raise ValueError(
            f"{ctx} 引用 {raw!r}：{device!r} 为 {peer.kind}，"
            f"有命名输出，应写 {example} 等形式；允许的名字为 {allowed}"
        )
    if out_group not in groups:
        raise ValueError(
            f"{ctx} 引用 {raw!r}：输出名 {out_group!r} 不是 {device!r} "
            f"的有效输出；允许的名字为 {allowed}"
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
                peer, nodes, ctx=f"nodes[{name!r}].source[{input_key!r}]"
            )
