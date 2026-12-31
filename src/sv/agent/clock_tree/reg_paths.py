from __future__ import annotations

from collections.abc import Iterable
import re
from dataclasses import dataclass, replace
from itertools import combinations
from typing import TYPE_CHECKING, List, Optional

from node.python.config import RegisterRole

if TYPE_CHECKING:
    from node.python.base import Node, Tree

_SV_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_REG_BIT_SUFFIX = re.compile(r"\[(?P<body>[^\]]+)\]$")


@dataclass(frozen=True)
class RegPathSpec:
    path: str
    offset: Optional[int]
    width: Optional[int]


@dataclass(frozen=True)
class RegBindingRow:
    sv_access: str
    member: str
    path: str
    offset: Optional[int]
    width: Optional[int]
    node_name: str
    role: str
    contract: RegisterRole
    write_owner: str
    alias_count: int = 1

    @property
    def identity(self) -> tuple[str, Optional[int], Optional[int]]:
        return self.path, self.offset, self.width


def parse_reg_path(raw: str, *, ctx: str) -> RegPathSpec:
    text = raw.strip()
    if not text:
        raise ValueError(f"{ctx} 寄存器路径不得为空")
    match = _REG_BIT_SUFFIX.search(text)
    base = text[:match.start()] if match else text
    if not base or any(not _SV_ID.match(part) for part in base.split(".")):
        raise ValueError(f"{ctx} 寄存器路径 {raw!r} 须为合法层次 SystemVerilog 名字")
    if not match:
        return RegPathSpec(base, None, None)
    body = match.group("body").strip()
    try:
        if ":" in body:
            msb_text, lsb_text = body.split(":", 1)
            msb, lsb = int(msb_text), int(lsb_text)
            if lsb < 0 or msb < lsb:
                raise ValueError
            return RegPathSpec(base, lsb, msb - lsb + 1)
        bit = int(body)
        if bit < 0:
            raise ValueError
        return RegPathSpec(base, bit, 1)
    except ValueError as exc:
        raise ValueError(f"{ctx} 寄存器切片 {body!r} 非法") from exc


def any_reg_configured(tree: Tree) -> bool:
    return any(
        node.regs_for_output("") or any(node.output_regs.values())
        for node in tree.nodes_ordered
    )


def validate_fixed_register_values(nodes: Iterable[Node]) -> None:
    """Reject known incompatible targets for the same physical control slice."""
    fixed: dict[RegPathSpec, tuple[str, int]] = {}
    for node in nodes:
        for output in node.output_groups or [""]:
            config = node.config_for_output(output)
            for role, path in node.emitted_regs_for_output(output).items():
                value = config.fixed_register_value(role)
                if value is None:
                    continue
                access = node.sv_access(output)
                spec = parse_reg_path(path, ctx=access)
                other, previous = fixed.setdefault(spec, (access, value))
                if previous != value:
                    raise ValueError(f"SHARED_REG_TARGET: {other!r} and {access!r} disagree on {path!r}")


def analyze_reg_bindings(tree: Tree) -> tuple[List[RegBindingRow], list[str]]:
    """整理寄存器绑定，并约束共享字段的编码一致。

    Args:
        tree: 已完成节点插件校验的时钟树

    Returns:
        tuple: 带别名数量的绑定列表，以及共享编码的 SV 约束

    Raises:
        ValueError: 路径无效、切片重叠或共享字段缺少编码定义
    """
    rows: List[RegBindingRow] = []
    owners: dict[tuple[tuple[str, RegPathSpec], ...], str] = {}
    for node in tree.nodes_ordered:
        for output in node.output_groups or [""]:
            access = node.sv_access(output)
            config = node.config_for_output(output)
            identity: dict[str, RegPathSpec] = {}
            roles = node.exclusive_control_roles
            for key, raw_path in sorted(node.emitted_regs_for_output(output).items()):
                if not _SV_ID.match(key):
                    raise ValueError(f"节点 {node.name!r} 的 regs 键 {key!r} 须为合法 SystemVerilog 名字")
                spec = parse_reg_path(raw_path, ctx=f"节点 {node.name!r} regs[{key!r}]")
                try:
                    contract = config.register_role(key, access)
                except ValueError as exc:
                    raise ValueError(f"INVALID_REG_ROLE: {access}.{key} ({node.kind}): {exc}") from exc
                if contract is None:
                    raise ValueError(f"UNDECLARED_REG_ROLE: {access}.{key} ({node.kind}) binds {raw_path!r}")
                if key in roles:
                    identity[key] = spec
                owner = node.sv_name if key in config.internal_shared_writer_roles else access
                rows.append(RegBindingRow(access, f"f_{key}", spec.path, spec.offset, spec.width,
                    node.name, key, contract, owner))
            if roles and len(identity) == len(roles):
                signature = tuple((key, identity[key]) for key in sorted(identity))
                other = owners.setdefault(signature, node.name)
                if other != node.name:
                    raise ValueError(
                        f"CONTROL_OWNER_CONFLICT: 节点 {other!r} 和 {node.name!r} 共用同一物理配置；"
                        "同一器件只声明一个可编程节点，下游引用该节点的输出组"
                    )
    groups: dict[tuple[str, Optional[int], Optional[int]], list[RegBindingRow]] = {}
    by_path: dict[str, list[RegBindingRow]] = {}
    for row in rows:
        groups.setdefault(row.identity, []).append(row)
        by_path.setdefault(row.path, []).append(row)
    for path_rows in by_path.values():
        for index, lhs in enumerate(path_rows):
            for rhs in path_rows[index + 1:]:
                if lhs.identity == rhs.identity:
                    continue
                if lhs.width is None or rhs.width is None:
                    raise ValueError(f"寄存器字段 {lhs.path} 存在重叠切片: {lhs.node_name}.{lhs.member} 与 {rhs.node_name}.{rhs.member}")
                lhs_hi = lhs.offset + lhs.width - 1
                rhs_hi = rhs.offset + rhs.width - 1
                if lhs.offset <= rhs_hi and rhs.offset <= lhs_hi:
                    raise ValueError(f"寄存器字段 {lhs.path} 存在重叠切片: {lhs.node_name}.{lhs.member} 与 {rhs.node_name}.{rhs.member}")
    constraints: list[str] = []
    for group in groups.values():
        modes = {row.contract.mode for row in group}
        if len(modes) > 1:
            names = ", ".join(f"{row.sv_access}.{row.role} ({row.contract.mode})" for row in group)
            raise ValueError(f"REG_ROLE_CONFLICT: {group[0].identity!r}: {names}")
        for lhs, rhs in combinations(group, 2):
            if lhs.contract.when or rhs.contract.when or lhs.contract.sharing == "read":
                continue
            if lhs.write_owner == rhs.write_owner and lhs.role == rhs.role:
                continue
            if (lhs.contract.sharing != rhs.contract.sharing or lhs.contract.sharing == "owner"
                    or lhs.contract.merge_group != rhs.contract.merge_group):
                raise ValueError(f"REG_SHARE: {lhs.identity!r}: {lhs.sv_access}.{lhs.role} and "
                                 f"{rhs.sv_access}.{rhs.role} need one supported writer")
        if modes != {"steady"}:
            continue
        compatible: dict[tuple[str, str], list[RegisterRole]] = {}
        for row in group:
            contract = row.contract
            if contract.sharing in ("merge", "ordered"):
                compatible.setdefault((contract.sharing, contract.merge_group), []).append(contract)
        for matching in compatible.values():
            contracts = list(dict.fromkeys(matching))
            anchor = next((contract for contract in contracts if contract.when is None), None)
            # A bypassable writer cannot stand in for other active writers.
            pairs = combinations(contracts, 2) if anchor is None else (
                (anchor, contract) for contract in contracts if contract != anchor
            )
            for lhs, rhs in pairs:
                if lhs.encoding == rhs.encoding:
                    continue
                guards = " && ".join(f"({guard})" for guard in (lhs.when, rhs.when) if guard)
                equality = f"{lhs.encoding} == {rhs.encoding}"
                constraints.append(f"({guards}) -> {equality}" if guards else equality)
    return [replace(row, alias_count=len(groups[row.identity])) for row in rows], constraints
