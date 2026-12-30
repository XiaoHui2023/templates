"""Prevent a published clock_tree kind from having no pll_mini plugin."""

import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def registered(family: str, expression: str) -> set[str]:
    path = ROOT / family
    result = subprocess.check_output([sys.executable, "-B", "-c",
        f"import json; {expression}; print(json.dumps(sorted(plugins)))"], cwd=path)
    return set(json.loads(result))


def main() -> None:
    sv = registered("src/sv/agent/clock_tree",
                    "from node.python.registry import PLUGIN_CONFIGS as plugins, plugin_for_kind; "
                    "[plugin_for_kind(kind) for kind in plugins]")
    c = registered("src/c/pll_mini", "from node.registry import PLUGIN_TYPES as plugins")
    if missing := sv - c:
        raise SystemExit(f"pll_mini has no plugin for clock_tree kinds: {', '.join(sorted(missing))}")
    print(f"Clock node coverage: {len(sv)} shared, {len(c - sv)} pll_mini only")


if __name__ == "__main__":
    main()
