"""Reject new or changed redundant comments in SystemVerilog sources and templates."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TOKEN = re.compile(
    r'(?P<template>\{(?:#.*?#|%.*?%|\{.*?\})\})'
    r'|(?P<literal>"(?:\\.|[^"\\])*"|\\\S+)'
    r'|(?P<comment>//[^\n]*|/\*.*?\*/)',
    re.S,
)
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
DIRECTIVE = re.compile(
    r"(?:SPDX-(?:License-Identifier|FileCopyrightText):|Copyright\b"
    r"|Licensed under\b|verilator\s+lint_(?:on|off)\b"
    r"|(?:synopsys|synthesis|pragma|translate)\s+(?:translate_|on\b|off\b|full_case\b|parallel_case\b))",
    re.I,
)
FILLER = re.compile(
    r"(?:执行(?:相关|必要)操作|完成(?:相关|必要)处理|处理相关逻辑|实现相关功能|"
    r"用于相关操作|按需处理|创建(?:本|该|一个)?(?:对象|实例|序列|请求|响应)|"
    r"构造函数|构造对象|初始化对象|默认构造函数|默认实现|"
    r"操作结果|返回操作结果|执行状态|返回执行状态)"
    r"[。.!！]?\Z"
)
CONSTRUCTOR = re.compile(
    r"\s*(?:(?:local|protected|virtual|automatic)\s+)*function\s+new\s*"
    r"\([^;]*\)\s*;\s*(?:super\.new\s*\([^;]*\)\s*;\s*)?endfunction\b"
)


def comment_issues(source: str) -> list[tuple[int, str, str]]:
    """Return line, violated rule and original prose for each issue."""
    tokens = list(TOKEN.finditer(source))
    code = list(source)
    for token in tokens:
        code[token.start():token.end()] = (
            "\n" if char == "\n" else " " for char in token[0]
        )
    code = "".join(code)
    issues = []
    for token in tokens:
        if token.lastgroup != "comment":
            continue
        raw = token[0]
        text = raw[2:] if raw.startswith("//") else raw[2:-2]
        line = source.count("\n", 0, token.start()) + 1
        line_start = source.rfind("\n", 0, token.start()) + 1
        routine_constructor = (
            not source[line_start:token.start()].strip()
            and CONSTRUCTOR.match(code, token.end()) is not None
        )
        for offset, part in enumerate(text.splitlines()):
            prose = part.strip().lstrip("*").strip()
            if not prose or DIRECTIVE.match(prose):
                continue
            if routine_constructor:
                rule = "routine-constructor"
            elif not HAN.search(prose):
                rule = "chinese-prose"
            elif FILLER.fullmatch(re.sub(r"^[A-Za-z_]\w*\s*[—–]\s*", "", prose)):
                rule = "filler"
            else:
                continue
            issues.append((line + offset, rule, prose))
    return issues


def new_issues(before: str, after: str) -> list[tuple[int, str, str]]:
    """Allow pre-existing violations while rejecting each new occurrence."""
    existing = Counter((rule, prose) for _, rule, prose in comment_issues(before))
    added = []
    for item in comment_issues(after):
        key = item[1:]
        if existing[key]:
            existing[key] -= 1
        else:
            added.append(item)
    return added


def git(*args: str, optional: bool = False) -> bytes:
    """Read a Git snapshot and fail on errors unless asking for an optional object."""
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, check=not optional,
    ).stdout


def check_repository(staged: bool) -> list[str]:
    """Compare candidate files to their shared baseline using the requested snapshot."""
    base = git("merge-base", "HEAD", "origin/main", optional=True).decode().strip() or "HEAD"
    args = ["diff", "--name-only", "--no-renames", "--diff-filter=ACMRTUXB", "-z"]
    if staged:
        args.append("--cached")
    paths = git(*args, base, "--", "src/sv")
    if not staged:
        paths += git("ls-files", "--others", "--exclude-standard", "-z", "--", "src/sv")
    errors = []
    for path in sorted(set(paths.decode("utf-8").split("\0"))):
        if not path.endswith((".sv", ".svh", ".sv.j2", ".svh.j2")):
            continue
        before = git("show", f"{base}:{path}", optional=True).decode("utf-8-sig")
        if staged:
            after = git("show", f":{path}").decode("utf-8-sig")
        else:
            candidate = ROOT / path
            after = candidate.read_text(encoding="utf-8-sig") if candidate.is_file() else ""
        errors.extend(f"{path}:{line}: {rule}: {prose}" for line, rule, prose in new_issues(before, after))
    return errors


def self_test() -> None:
    """Prove that practical comments pass and boilerplate is rejected."""
    ctor = "function new(string name = \"a\"); super.new(name); endfunction\n"
    cases = [
        (ctor, []),
        ("// 创建请求。\n" + ctor, ["routine-constructor"]),
        ("/* 仍然逐行复述构造。 */\n" + ctor, ["routine-constructor"]),
        ("// 锁在子组件启动前建立，供首次并行访问使用。\n"
         "function new(); super.new(); lock = new(1); endfunction\n", []),
        ("// Release after ten cycles.\n", ["chinese-prose"]),
        ("/* Release after ten cycles. */\n", ["chinese-prose"]),
        ("// 完成相关处理。\n", ["filler"]),
        ("// status — 操作结果。\n", ["filler"]),
        ("// RAL 前门读失败时直接返回。\n", []),
        ("string url = \"https://example.org/doc\";\n", []),
        ("{# Maintainer note // not emitted. #}\n", []),
        ("// SPDX-License-Identifier: Apache-2.0\n// verilator lint_off WIDTH\n", []),
        ("// reset_us — 以微秒计，零值拒绝。\n", []),
        ("// 注释要说明附加约束。\n{% if enabled %}\n" + ctor, ["routine-constructor"]),
    ]
    for source, expected in cases:
        actual = [item[1] for item in comment_issues(source)]
        if actual != expected:
            raise AssertionError((source, expected, actual))
    old = "// Legacy English prose.\n"
    if new_issues(old, old) or len(new_issues(old, old * 2)) != 1:
        raise AssertionError("legacy comment comparison lost occurrence counts")
    print(f"SV comment gate self-test passed: {len(cases) + 2} controls")


def main() -> int:
    """Run the same comment gate used by the managed source check."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    errors = check_repository(args.staged)
    if errors:
        print("\n".join(errors))
        return 1
    print("SV comment gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
