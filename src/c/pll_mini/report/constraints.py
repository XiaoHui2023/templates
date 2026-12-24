from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import asdict

from load.tools import run_consolver_solve
from node.errors import graph_context


def _native_core(constraints, diagnostic):
    if not isinstance(diagnostic, dict) or diagnostic.get("strategy") != "z3_core":
        return None
    entries = diagnostic.get("core")
    checks = diagnostic.get("checks")
    minimal = diagnostic.get("minimal")
    count = diagnostic.get("assertion_count")
    if (type(count) is not int or count != len(constraints)
            or type(checks) is not int or checks < 1 or type(minimal) is not bool
            or not isinstance(entries, list) or not 0 < len(entries) <= count):
        return None
    seen = set()
    core = []
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        position = entry.get("assertion")
        if type(position) is not int or not 1 <= position <= count or position in seen:
            return None
        item = constraints[position - 1]
        if entry.get("name") != item.name:
            return None
        seen.add(position)
        core.append(item)
    return core, checks, minimal


def diagnose_constraints(
    builder, result: dict, *, timeout_ms: int | None = None
) -> dict:
    """缩减已经证实无解的断言集合，保留预算与不确定结果。

    Args:
        builder: 原始图的符号及断言。
        result: 正式求解返回的状态。
        timeout_ms: 正式求解预算，诊断不会扩大单次调用预算。

    Returns:
        含消息、冲突集合、缩减状态和失败记录的诊断数据。
    """
    status = result["status"]
    reason = result.get("reason") or "solver did not provide a reason"
    report = {
        "status": status,
        "reason": reason,
        "checks": 0,
        "minimal": False,
        "reduction_complete": False,
        "diagnostic_errors": [],
    }
    if status != "unsat":
        report["involved_nodes"] = sorted(builder.tree.nodes)
        report["message"] = (
            f"[solve/{status}] 未能判定约束是否可满足；reason={reason}；timeout_ms={timeout_ms or 'unlimited'}\n{graph_context(builder.tree)}"
        )
        return report

    native = _native_core(builder.constraints, result.get("diagnostic"))
    if native is None:
        diagnostic = result.get("diagnostic")
        report["strategy"] = "template_reduction"
        if diagnostic is None:
            report["fallback_reason"] = "native_core_missing"
        elif isinstance(diagnostic, dict) and diagnostic.get("strategy") == "full_input":
            report["fallback_reason"] = "native_core_unavailable"
        else:
            report["fallback_reason"] = "native_core_unusable"
        core = _reduce_core(builder, report, timeout_ms)
    else:
        core, report["checks"], report["minimal"] = native
        report["strategy"] = "z3_core"
        report["reduction_complete"] = report["minimal"]
        report["stop_reason"] = "minimal" if report["minimal"] else "solver_stopped"
        detail = result["diagnostic"].get("reason")
        if isinstance(detail, str) and detail:
            report["stop_detail"] = detail
    return _describe_core(builder, report, core)


def _reduce_core(builder, report, timeout_ms):
    core = list(builder.constraints)
    deadline = time.monotonic() + 8.0
    max_checks = 24
    # Every retained set is UNSAT: discard assertions only after an UNSAT check.
    granularity = 2
    while len(core) > 1:
        chunk_size = (len(core) + granularity - 1) // granularity
        removed = False
        inconclusive = False
        for start in range(0, len(core), chunk_size):
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                report["stop_reason"] = "time_budget"
                return core
            if report["checks"] >= max_checks:
                report["stop_reason"] = "check_budget"
                return core
            candidate = core[:start] + core[start + chunk_size :]
            report["checks"] += 1
            try:
                check = json.loads(
                    run_consolver_solve(
                        builder.render(candidate),
                        timeout_ms=min(timeout_ms or 1000, 1000, remaining_ms),
                    )
                )
                if not isinstance(check, dict):
                    raise ValueError(f"invalid diagnostic solver output: {check!r}")
                if check.get("status") == "unsat":
                    core = candidate
                    granularity = max(2, granularity - 1)
                    removed = True
                    break
                if check.get("status") != "sat":
                    inconclusive = True
                    report["diagnostic_errors"].append(
                        f"check {report['checks']}: {check.get('status')}: {check.get('reason')}"
                    )
            except (ValueError, RuntimeError, OSError) as exc:
                report["stop_reason"] = "check_failed"
                report["diagnostic_errors"].append(str(exc))
                return core
        if removed:
            continue
        if chunk_size == 1:
            report["reduction_complete"] = report["minimal"] = not inconclusive
            report["stop_reason"] = "check_inconclusive" if inconclusive else "minimal"
            return core
        granularity = min(len(core), granularity * 2)

    report["stop_reason"] = "single_assertion"
    return core


def _preview(value):
    line = " ".join(str(value).splitlines())
    return line if len(line) <= 240 else line[:237] + "..."


def _describe_core(builder, report, core):
    report["conflicts"] = [asdict(item) for item in core]
    rules_by_node = {}
    for item in core:
        rules_by_node.setdefault(item.node, []).append(item)
    report["involved_nodes"] = sorted(rules_by_node)
    counts = Counter(item["symbol"] for item in builder.controls)
    report["shared_fields"] = [
        item
        for item in builder.controls
        if item["node"] in rules_by_node and counts[item["symbol"]] > 1
    ]
    lines = [
        f"[solve/unsat] 频率约束无解；冲突集合 {len(core)}/{len(builder.constraints)} 条；minimal={report['minimal']}",
        f"strategy={report['strategy']}; stop={report['stop_reason']}; checks={report['checks']}",
    ]
    if "fallback_reason" in report:
        lines[-1] += f"; fallback={report['fallback_reason']}"
    if "stop_detail" in report:
        lines[-1] += f"; detail={_preview(report['stop_detail'])}"
    if not report["reduction_complete"]:
        lines.append("未证实冲突集合为最小；列出的约束一起无解。")
    paths_by_node = {name: sorted({path for rule in rules for path in rule.paths})
                     for name, rules in rules_by_node.items()}
    names = sorted(rules_by_node, key=lambda name: (
        not any(path.startswith("settings.") or not path.endswith(".source")
                for path in paths_by_node[name]), name,
    ))
    for name in names[:8]:
        node = builder.tree.nodes[name]
        fields = _preview(", ".join(paths_by_node[name]))
        lines.append(
            f"nodes[{_preview(repr(name))}] kind={_preview(node.kind)}, "
            f"freq={_preview(node.freq)}, constraints={len(rules_by_node[name])}; fields={fields}"
        )
    if len(core) <= 8:
        lines.extend(_preview(f"- {item.name} {item.rule}: {item.expr}") for item in core)
    for item in report["shared_fields"][:4]:
        lines.append(
            _preview(f"共享字段 {item['node']}.{item['role']}: {item['path']} -> {item['symbol']} = {item['encoding']}")
        )
    if report["diagnostic_errors"]:
        lines.append(f"诊断附加错误 {len(report['diagnostic_errors'])} 条；首条: "
                     + _preview(report["diagnostic_errors"][0]))
    lines.append(f"显示 {min(len(names), 8)}/{len(names)} 个节点；完整约束和字段见诊断 JSON。")
    report["message"] = "\n".join(lines)
    return report
