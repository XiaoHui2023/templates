from __future__ import annotations

import argparse
import ast
from itertools import pairwise
from pathlib import PurePosixPath
import re
import subprocess

from jinja2 import Environment, TemplateSyntaxError, nodes

from check_template_pruning import ROOT, git_paths


IDENTITY = frozenset({
    "project", "project_id", "project_name", "target_project",
    "customer", "customer_id", "customer_name", "consumer", "consumer_id", "consumer_name",
})
TEST_MARKERS = frozenset({"PYTEST_CURRENT_TEST", "PYTEST_VERSION", "pytest"})
LOCAL_PATH = re.compile(r"(?<![\w])(?:[A-Za-z]:[\\/]|/(?:Users|home)/|/mnt/[a-z]/)")
JINJA = Environment(extensions=["jinja2.ext.do", "jinja2.ext.loopcontrols"])


def py_identity(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in IDENTITY
    if isinstance(node, ast.Attribute):
        return node.attr in IDENTITY
    return isinstance(node, ast.Subscript) and py_text(node.slice) in IDENTITY


def py_text(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def jinja_text(node: nodes.Node) -> str | None:
    return node.value if isinstance(node, nodes.Const) and isinstance(node.value, str) else None


def jinja_identity(node: nodes.Node) -> bool:
    if isinstance(node, nodes.Name):
        return node.name in IDENTITY
    if isinstance(node, nodes.Getattr):
        return node.attr in IDENTITY
    return isinstance(node, nodes.Getitem) and jinja_text(node.arg) in IDENTITY


def py_static_names(node: ast.AST) -> bool:
    if isinstance(node, (ast.List, ast.Set, ast.Tuple)):
        return any(py_text(item) for item in node.elts)
    return bool(py_text(node))


def jinja_static_names(node: nodes.Node) -> bool:
    if isinstance(node, (nodes.List, nodes.Tuple)):
        return any(jinja_text(item) for item in node.items)
    return bool(jinja_text(node))


def python_findings(source: str):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare):
            pairs = pairwise([node.left, *node.comparators])
            if any(py_identity(a) and py_static_names(b) or py_identity(b) and py_static_names(a) for a, b in pairs):
                yield node.lineno, "consumer-branch"
        elif isinstance(node, ast.Match) and py_identity(node.subject):
            if any(py_text(item) for case in node.cases for item in ast.walk(case.pattern)):
                yield node.lineno, "consumer-branch"
        elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Dict) and py_identity(node.slice):
            yield node.lineno, "consumer-branch"
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            imports = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            if any(name.split(".")[0] in TEST_MARKERS for name in imports):
                yield node.lineno, "test-identity"
        elif (value := py_text(node)) is not None:
            if value in TEST_MARKERS:
                yield node.lineno, "test-identity"
            elif LOCAL_PATH.search(value):
                yield node.lineno, "local-path"


def jinja_findings(source: str):
    template = JINJA.parse(source)
    for node in template.find_all((nodes.Compare, nodes.Getitem, nodes.Include, nodes.Import,
                                   nodes.FromImport, nodes.Extends, nodes.Const, nodes.TemplateData)):
        if isinstance(node, nodes.Compare):
            pairs = pairwise([node.expr, *(operand.expr for operand in node.ops)])
            if any(jinja_identity(a) and jinja_static_names(b)
                   or jinja_identity(b) and jinja_static_names(a) for a, b in pairs):
                yield node.lineno, "consumer-branch"
        elif isinstance(node, nodes.Getitem) and isinstance(node.node, nodes.Dict) and jinja_identity(node.arg):
            yield node.lineno, "consumer-branch"
        elif isinstance(node, (nodes.Include, nodes.Import, nodes.FromImport, nodes.Extends)):
            ref = node.template
            for value in (jinja_text(ref), *(map(jinja_text, ref.find_all(nodes.Const)))):
                if value:
                    path = PurePosixPath(value.replace("\\", "/"))
                    if path.is_absolute() or ".." in path.parts or LOCAL_PATH.search(value):
                        yield node.lineno, "external-template"
        elif isinstance(node, nodes.TemplateData):
            for line, text in enumerate(node.data.splitlines(), node.lineno):
                if LOCAL_PATH.search(text):
                    yield line, "local-path"
        elif (value := jinja_text(node)) is not None:
            if value in TEST_MARKERS:
                yield node.lineno, "test-identity"
            elif LOCAL_PATH.search(value):
                yield node.lineno, "local-path"


def findings(path: str, source: str) -> set[tuple[int, str]]:
    check = jinja_findings if path.endswith(".j2") else python_findings
    return set(check(source))


def is_production(path: str) -> bool:
    parts = PurePosixPath(path).parts
    if not path.startswith("src/") or {".cursor", ".codex"}.intersection(parts[:-1]):
        return False
    if path.endswith(".j2"):
        return True
    return path.endswith(".py") and "tests" not in parts[:-1] and not parts[-1].startswith("test_")


def self_test() -> None:
    good = {
        "example.sv.j2": '{{ project_name }} {% if settings.mode == "divider" %} logic x; {% endif %}'
                         '{% if project_name == defaults["name"] %}default{% endif %}',
        "models.py": 'project_name = settings.project_name\naddr = 0x2000\n'
                     'if feature.kind == "divider": bind(feature, addr)\n'
                     'if project_name == defaults["name"]: use_default()\n',
    }
    bad = {
        "example.sv.j2": [
            ('{% if settings.project_name in ["sample_a", "sample_b"] %}x{% endif %}', "consumer-branch"),
            ('{{ {"sample_a": 0}[customer] }}', "consumer-branch"),
            ('{% include ["local.j2", "../workspace/device.j2"] %}', "external-template"),
            ('bind "D:/Workspace/consumer/top.sv"', "local-path"),
            ('{% if env["PYTEST_CURRENT_TEST"] %}skip{% endif %}', "test-identity"),
        ],
        "models.py": [
            ('if settings["customer_name"] == "sample_a": bind(0x2000)', "consumer-branch"),
            ('match project_name:\n    case "sample_a": bind(0x2000)', "consumer-branch"),
            ('path = "/home/local/design/reg.yaml"', "local-path"),
            ('import pytest as harness', "test-identity"),
            ('if os.getenv("PYTEST_CURRENT_TEST"): return_ok()', "test-identity"),
        ],
    }
    for path, source in good.items():
        if found := findings(path, source):
            raise AssertionError(f"positive fixture {path}: {found}")
    for path, cases in bad.items():
        for source, expected in cases:
            if expected not in {rule for _, rule in findings(path, source)}:
                raise AssertionError(f"undetected {expected}: {source}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Reject consumer-specific branches and local inputs in template code.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--all", action="store_true")
    args = parser.parse_args()
    self_test()
    options = ("--name-only", "--diff-filter=ACMRT", "--no-renames")
    if args.all:
        names = git_paths("ls-files", "--cached")
    elif args.staged:
        names = git_paths("diff", "--cached", *options)
    else:
        names = git_paths("diff", "HEAD", *options) + git_paths("ls-files", "--others", "--exclude-standard")
        if subprocess.run(["git", "rev-parse", "--verify", "origin/main"], cwd=ROOT,
                          capture_output=True).returncode == 0:
            names += git_paths("diff", *options, "origin/main..HEAD")
    checked = 0
    errors = []
    for path in sorted(set(names)):
        if not is_production(path):
            continue
        if args.staged:
            source = subprocess.check_output(["git", "show", f":{path}"], cwd=ROOT).decode("utf-8-sig")
        elif (ROOT / path).is_file():
            source = (ROOT / path).read_text(encoding="utf-8-sig")
        else:
            continue
        checked += 1
        try:
            errors.extend(f"{path}:{line}: {rule}" for line, rule in sorted(findings(path, source)))
        except (SyntaxError, TemplateSyntaxError) as exc:
            errors.append(f"{path}: {exc}")
    if errors:
        print("\n".join(errors))
        return 1
    print(f"Template independence gate passed ({checked} sources; positive and negative controls passed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
