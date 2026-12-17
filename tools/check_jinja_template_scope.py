"""Check reusable Jinja sources for local paths and identity-based selection."""
from __future__ import annotations

import argparse
import re
import subprocess

from jinja2 import Environment, TemplateSyntaxError, nodes

from check_template_pruning import ROOT, git_paths


LOCAL_PATH = re.compile(r"(?<![\w/])(?:[A-Za-z]:[/\\]+|/)(?:Users|home|Documents and Settings)[/\\]+[\w.-]+", re.I)
IDENTITY = frozenset({"project_id", "project_name", "customer_id", "workspace_name", "testcase_name"})
ENV = Environment(extensions=["jinja2.ext.do", "jinja2.ext.loopcontrols"])


def violations(source: str) -> set[tuple[int, str]]:
    tree = ENV.parse(source)
    issues = set()
    for value in tree.find_all((nodes.TemplateData, nodes.Const)):
        literal = value.data if isinstance(value, nodes.TemplateData) else value.value
        if isinstance(literal, str):
            for path in LOCAL_PATH.finditer(literal):
                issues.add((value.lineno + literal.count("\n", 0, path.start()), "local user directory"))
    for predicate in tree.find_all((nodes.If, nodes.CondExpr, nodes.For, nodes.Compare)):
        expression = predicate if isinstance(predicate, nodes.Compare) else predicate.test
        if expression is None:
            continue
        for value in (expression, *expression.find_all((nodes.Name, nodes.Getattr, nodes.Getitem))):
            if isinstance(value, nodes.Name):
                name = value.name
            elif isinstance(value, nodes.Getattr):
                name = value.attr
            elif isinstance(value, nodes.Getitem) and isinstance(value.arg, nodes.Const):
                name = value.arg.value
            else:
                continue
            if isinstance(name, str) and name in IDENTITY:
                issues.add((value.lineno, f"selection by consumer identity ({name}); use a capability or a typed input"))
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--all", action="store_true", help="scan all tracked Jinja sources")
    args = parser.parse_args()
    if args.all:
        paths = git_paths("ls-files")
    else:
        scope = ("--name-only", "--diff-filter=ACMRT", "--no-renames")
        paths = git_paths("diff", "--cached", *scope)
        if not args.staged:
            paths += git_paths("diff", *scope)
            paths += git_paths("ls-files", "--others", "--exclude-standard")
            if subprocess.run(["git", "rev-parse", "--verify", "origin/main"], cwd=ROOT,
                              capture_output=True).returncode == 0:
                paths += git_paths("diff", "origin/main..HEAD", *scope)
    count = 0
    failed = False
    for path in sorted(set(paths)):
        if not path.startswith("src/") or not path.endswith(".j2"):
            continue
        if args.staged:
            source = subprocess.check_output(["git", "show", f":{path}"], cwd=ROOT).decode("utf-8-sig")
        elif (ROOT / path).is_file():
            source = (ROOT / path).read_text(encoding="utf-8-sig")
        else:
            continue
        count += 1
        try:
            issues = violations(source)
        except TemplateSyntaxError as exc:
            print(f"{path}:{exc.lineno}: {exc.message}")
            failed = True
            continue
        for line, message in sorted(issues):
            print(f"{path}:{line}: {message}")
            failed = True
    if not failed:
        print(f"Jinja template scope: checked {count} source(s)")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
