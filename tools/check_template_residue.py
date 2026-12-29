"""Reject scratch artifacts in the source index and inventory local residue."""
from __future__ import annotations

import argparse
import os
from pathlib import Path, PurePosixPath
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SCRATCH_DIRS = {".agent-work", ".agent-tmp", ".agent-evidence", "__pycache__", ".pytest_cache",
                ".tmp_emit_smt_out"}
RENDER_PREFIXES = (".jinja-build-out", ".jinja-build-before-config-semantics-", ".jinja-build-probe-out",
                   ".jinja-build-direct-config-out", ".jinja-debug-out", ".jinja-direct-out",
                   ".jinja-probe-out", ".jinja-profile-out")
BACKUP_SUFFIXES = (".bak", ".old", ".orig", ".rej", ".tmp", ".pyc", ".pyo", "~")


def git_paths(root: Path, *args: str) -> list[str]:
    result = subprocess.check_output(["git", "ls-files", "-z", *args], cwd=root)
    return [os.fsdecode(path) for path in result.split(b"\0") if path]


def residue_path(path: str) -> str | None:
    """Return the scratch directory or backup file that owns the residue."""
    parts = PurePosixPath(path).parts
    for index, part in enumerate(parts[:-1]):
        name = part.casefold()
        if (name in SCRATCH_DIRS or name.startswith(RENDER_PREFIXES)
                or (name.startswith(".tmp_") and name.endswith("_render"))):
            return "/".join(parts[:index + 1])
    name = parts[-1].casefold()
    if (name.endswith(BACKUP_SUFFIXES) or name in {".jinja-models.json", ".clock-tree.prof"}
            or (name.startswith(".jinja-build-") and name.endswith(".yaml"))):
        return path
    return None


def check_index(root: Path) -> None:
    paths = [path for path in git_paths(root, "--cached") if residue_path(path)]
    if paths:
        raise ValueError("Remove scratch artifacts from the Git index:\n" + "\n".join(sorted(set(paths))))


def workspace_residue(root: Path) -> dict[str, int]:
    # Report ignored files too; ignoring a render does not move it out of the source tree.
    paths = git_paths(root, "--others", "--exclude-standard", "--", "src")
    paths += git_paths(root, "--others", "--ignored", "--exclude-standard", "--", "src")
    counts: dict[str, int] = {}
    for path in paths:
        if owner := residue_path(path):
            counts[owner] = counts.get(owner, 0) + 1
    return counts


def self_test() -> None:
    """Exercise indexed and ignored paths in an actual temporary Git checkout."""
    with tempfile.TemporaryDirectory(prefix="template-residue-") as directory:
        root = Path(directory)

        def git(*args: str) -> None:
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

        git("init", "-q")
        files = {
            ".gitignore": ".jinja-build-out*/\n__pycache__/\n",
            "src/family/all.f": "module.sv\n",
            "src/family/all.f.j2": "module.sv\n",
            "src/family/example.yaml": "{}\n",
            "src/family/.jinja-build-out-debug/module.sv": "module generated; endmodule\n",
            "src/family/__pycache__/models.pyc": "",
            "src/family/models.py.OLD": "old\n",
        }
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        git("add", "--", ".gitignore", "src/family/all.f", "src/family/all.f.j2", "src/family/example.yaml")
        check_index(root)
        if workspace_residue(root) != {
            "src/family/.jinja-build-out-debug": 1,
            "src/family/__pycache__": 1,
            "src/family/models.py.OLD": 1,
        }:
            raise AssertionError("workspace inventory lost scratch files or flagged valid sources")
        for name in list(files)[-3:]:
            git("add", "-f", "--", name)
            try:
                check_index(root)
            except ValueError as error:
                if name not in str(error):
                    raise AssertionError("diagnostic omitted the rejected path") from error
            else:
                raise AssertionError(f"index accepted {name}")
            git("rm", "--cached", "-f", "--", name)
            check_index(root)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--workspace", action="store_true", help="report local residue under src; do not delete it")
    mode.add_argument("--self-test", action="store_true", help="run Git-backed positive and negative cases")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    try:
        check_index(ROOT)
    except ValueError as error:
        print(error)
        return 1
    if args.workspace:
        counts = workspace_residue(ROOT)
        for owner, count in sorted(counts.items()):
            print(f"{count:5}  {owner}")
        print(f"Local residue under src: {sum(counts.values())} files in {len(counts)} locations")
        if counts:
            return 1
    print("Template residue gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
