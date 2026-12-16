"""Verify the generated PLL lock limit and public failure return."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile

from check_template_pruning import ROOT, renderer


FAMILY = "src/c/pll_mini"


def main() -> None:
    family = ROOT / FAMILY
    executable = renderer()
    workspace = ROOT / ".agent-tmp"
    workspace.mkdir(exist_ok=True)
    data = {
        "ralf": str(family / "example/normal.ralf"),
        "nodes": {
            "xtal": {"kind": "source", "freq": 24000000},
            "pll": {
                "kind": "pll", "pll_kind": "sc", "source": "xtal", "freq": 60000000,
                "regs": {
                    "lock": "blk_pll_sc.stat.lock",
                    **{field: f"blk_pll_sc.pd.{field}" for field in
                       ("vocpd", "postdivpd", "dsmpd", "pd", "bypass")},
                    **{field: f"blk_pll_sc.div.{field}" for field in
                       ("refdiv", "postdiv2", "postdiv1", "fbdiv")},
                },
            },
            "out": {"kind": "clk", "source": "pll", "freq": 60000000},
        },
        "settings": {},
    }
    profiles = {}
    rejected = 0
    with tempfile.TemporaryDirectory(prefix="pll-mini-generation-", dir=workspace) as directory:
        work = Path(directory)
        config = work / "input.json"
        for label, limit in (("default", None), ("explicit", 3), ("zero", 0), ("larger_than_int", 2**31)):
            settings = {} if limit is None else {"lock_poll_attempts": limit}
            config.write_text(json.dumps(data | {"settings": settings}), encoding="utf-8")
            output = work / label
            result = subprocess.run([executable, str(family), str(config), str(output)], capture_output=True,
                                    timeout=20, env=os.environ | {"PYTHONIOENCODING": "utf-8"})
            log = (result.stdout + result.stderr).decode(errors="replace")
            if label in {"zero", "larger_than_int"}:
                if not result.returncode or "ValidationError" not in log or "lock_poll_attempts" not in log:
                    raise ValueError(f"expected bound error: {log}")
                rejected += 1
                continue
            if result.returncode:
                raise ValueError(log)
            source = (output / "pll_mini.c").read_text(encoding="utf-8")
            header = (output / "pll_mini.h").read_text(encoding="utf-8")
            if (f"#define PLL_MINI_LOCK_POLL_ATTEMPTS {limit or 10000}U" not in source
                    or "attempt < PLL_MINI_LOCK_POLL_ATTEMPTS" not in source
                    or 'if (pll_mini_wait_lock(REG_BLK_PLL_SC_STAT_ADDR) != 0)\n        return -1;' not in source
                    or 'extern int pll_mini_config(void);' not in header):
                raise ValueError("missing lock budget or public failure path")
            profiles[label] = {"attempts": limit or 10000}
    print(json.dumps({"passed": True, "family": FAMILY, "profiles": profiles, "rejected_controls": rejected}))


if __name__ == "__main__":
    main()
