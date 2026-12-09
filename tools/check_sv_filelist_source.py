"""Require literal entries in changed SystemVerilog filelist templates."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess

from check_template_pruning import ROOT, git_paths


CONDITION = re.compile(r"{%[-+]?\s*(if|elif)\s+(.+?)\s*[-+]?%}")
BOUNDARY = re.compile(r"{%[-+]?\s*(else|endif)\s*[-+]?%}")
TEMPLATE_DELIMITER = re.compile(r"\{[{%#]|[}%#]\}")
DYNAMIC_ENTRY = re.compile(r"[{}*?\[\]$`]")


def check_filelist_source(source: str, name: str) -> None:
    """Accept literal entries and complete lines that select explicit entries."""
    else_seen = []
    for line_number, line in enumerate(source.splitlines(), 1):
        line = line.strip()
        location = f"{name}:{line_number}"
        if condition := CONDITION.fullmatch(line):
            kind, expression = condition.groups()
            if TEMPLATE_DELIMITER.search(expression):
                raise ValueError(f"{location}: conditional must occupy its own line")
            if kind == "if":
                else_seen.append(False)
            elif not else_seen or else_seen[-1]:
                raise ValueError(f"{location}: elif requires an open if before else")
        elif boundary := BOUNDARY.fullmatch(line):
            if not else_seen or (boundary[1] == "else" and else_seen[-1]):
                raise ValueError(f"{location}: unmatched {boundary[1]}")
            if boundary[1] == "endif":
                else_seen.pop()
            else:
                else_seen[-1] = True
        elif DYNAMIC_ENTRY.search(line) or "\ufeff" in line:
            raise ValueError(f"{location}: use literal filelist entries and standalone if/elif/else/endif")
    if else_seen:
        raise ValueError(f"{name}: conditional is missing endif")


def self_test() -> None:
    """Exercise explicit alternatives and common ways of generating paths."""
    check_filelist_source(
        "base.sv\n{% if dma -%}\ndma.sv\n{% elif pio %}\npio.sv\n"
        "{% else %}\n-F basic/basic.f\n{% endif %}\n", "explicit.f.j2"
    )
    for invalid in (
        "{% for item in files %}\n{{ item }}\n{% endfor %}",
        "sequence/{{ name }}/body.sv",
        "{% from 'paths.jinja' import entries %}",
        "{% include 'paths.jinja' %}",
        "{% macro entries() %}\nbase.sv\n{% endmacro %}",
        "{% set paths = ['base.sv'] %}",
        "sequence/*.sv",
        "$SOURCE_ROOT/base.sv",
        "{% if dma %}dma.sv{% endif %}",
        "{% if dma %}\ndma.sv",
    ):
        try:
            check_filelist_source(invalid, "invalid.f.j2")
        except ValueError:
            continue
        raise AssertionError(f"filelist gate accepted {invalid!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    args = parser.parse_args()
    self_test()
    filters = ("--diff-filter=ACMRT", "--no-renames")
    paths = git_paths("diff", "--cached", "--name-only", *filters)
    if not args.staged:
        paths += git_paths("diff", "--name-only", *filters)
        paths += git_paths("ls-files", "--others", "--exclude-standard")
        if subprocess.run(["git", "rev-parse", "--verify", "origin/main"], cwd=ROOT,
                          capture_output=True).returncode == 0:
            paths += git_paths("diff", "--name-only", *filters, "origin/main..HEAD")
    checked = 0
    for path in sorted(set(paths)):
        if not path.startswith("src/sv/") or not path.endswith(".f.j2"):
            continue
        if args.staged:
            source = subprocess.check_output(["git", "show", f":{path}"], cwd=ROOT).decode("utf-8")
        elif (ROOT / path).is_file():
            source = (ROOT / path).read_text(encoding="utf-8")
        else:
            continue
        try:
            check_filelist_source(source, path)
        except ValueError as error:
            raise SystemExit(str(error)) from None
        checked += 1
    print(f"Explicit SV filelist gate passed ({checked} templates)")


if __name__ == "__main__":
    main()
