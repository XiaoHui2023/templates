#!/usr/bin/env python3
"""Write a challenge-bound receipt after the repository source checks pass."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from check_template_residue import check_index, git_paths

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / ".codex" / "quality-gate.json"


def canonical_sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def run(*args: str, capture: bool = False) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(args, cwd=ROOT, check=True, capture_output=capture,
                          env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"})


def artifact_tree() -> str:
    head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=ROOT, capture_output=True)
    tracked_args = ["git", "diff", "--binary", "--no-ext-diff"]
    if head.returncode == 0:
        tracked_args.append("HEAD")
    tracked = run(*tracked_args, capture=True)
    cached = run("git", "diff", "--cached", "--binary", "--no-ext-diff", capture=True)
    status = run("git", "status", "--porcelain=v2", "-z", "--untracked-files=all", capture=True)
    untracked = hashlib.sha256()
    for record in status.stdout.split(b"\0"):
        if not record.startswith(b"? "):
            continue
        relative = os.fsdecode(record[2:])
        path = ROOT / relative
        if not path.is_file():
            raise ValueError(f"untracked entry is not a regular file: {relative}")
        untracked.update(record[2:] + b"\0" + hashlib.sha256(path.read_bytes()).digest() + b"\0")
    digest = hashlib.sha256()
    for label, value in (
        (b"head", head.stdout if head.returncode == 0 else b"<unborn>"),
        (b"tracked", tracked.stdout),
        (b"cached", cached.stdout),
        (b"status", status.stdout),
        (b"untracked-content", untracked.digest()),
    ):
        digest.update(label + b"\0" + value + b"\0")
    return "git-state-sha256:" + digest.hexdigest()


def artifact_hashes(policy: dict[str, Any]) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for relative in policy.get("artifact_paths", []):
        path = (ROOT / relative).resolve()
        if ROOT not in path.parents or path.is_dir():
            raise ValueError(f"invalid artifact path: {relative}")
        result[relative] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return result


def verify_publication(policy: dict[str, Any]) -> str:
    """Read back the approved branch; a local commit or tracking ref is not publication."""
    targets = policy["source_submission"]["push_targets"]
    if len(targets) != 1:
        raise ValueError("final delivery requires one publication target")
    if run("git", "status", "--porcelain=v2", "-z", "--untracked-files=all", capture=True).stdout:
        raise ValueError("final delivery requires a clean worktree")
    head = run("git", "rev-parse", "--verify", "HEAD", capture=True).stdout.decode("ascii").strip()
    target = targets[0]
    ref = f"refs/heads/{target['branch']}"
    remote = target["remote"]
    fetch_urls = run("git", "remote", "get-url", "--all", "--", remote, capture=True).stdout.splitlines()
    push_urls = run("git", "remote", "get-url", "--push", "--all", "--", remote, capture=True).stdout.splitlines()
    if len(fetch_urls) != 1 or fetch_urls != push_urls:
        raise ValueError("publication target must use the same single fetch and push URL")
    result = subprocess.run(
        ["git", "ls-remote", "--exit-code", "--refs", "--", remote, ref],
        cwd=ROOT, capture_output=True, timeout=20, check=True,
    )
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) or result.stdout.splitlines() != [f"{head}\t{ref}".encode()]:
        raise ValueError(f"final delivery requires {remote}/{target['branch']} at the current HEAD")
    return head


def validate_source(*, staged: bool = False) -> None:
    check_index(ROOT)
    run("git", "diff", *(["--cached"] if staged else []), "--check")
    if staged:
        run("git", "diff", "--exit-code", "--", "tools/check_template_independence.py", "tools/check_template_residue.py")
    run(sys.executable, "tools/check_template_independence.py", *(["--staged"] if staged else []))
    run(sys.executable, "tools/check_sv_comments.py", *(["--staged"] if staged else []))
    run(sys.executable, "tools/check_sv_filelist_source.py", *(["--staged"] if staged else []))
    review_command = [sys.executable, "tools/check_document_reviews.py"]
    if staged:
        review_command.append("--staged")
    run(*review_command)
    for relative in git_paths(ROOT, "--cached", "--", "src"):
        if not relative.endswith(".py"):
            continue
        source = (run("git", "show", f":{relative}", capture=True).stdout if staged
                  else (ROOT / relative).read_bytes())
        compile(source, relative, "exec", dont_inherit=True)
    changed = run("git", "diff", "--name-only", capture=True).stdout
    staged_paths = run("git", "diff", "--cached", "--name-only", capture=True).stdout
    changed += staged_paths
    changed += run("git", "ls-files", "--others", "--exclude-standard", capture=True).stdout
    outgoing = subprocess.run(
        ["git", "diff", "--name-only", "origin/main..HEAD"], cwd=ROOT, capture_output=True,
    )
    run(sys.executable, "tools/check_template_pruning.py", *(["--staged"] if staged else []))
    usb_tools = {b"tools/build_dw_usb.py", b"tools/check_dw_usb_sequence_layers.py", b"tools/check_sv_filelist_source.py",
                 b"tools/dw_usb_ral_probe.sv", b"tools/run_dw_usb_ral_probe.sh"}
    usb_paths = (staged_paths if staged else changed + outgoing.stdout).splitlines()
    if usb_tools.intersection(usb_paths) and not any(path.startswith(b"src/sv/agent/dw_usb/") for path in usb_paths):
        run(sys.executable, "tools/check_dw_usb_sequence_layers.py", *(["--staged"] if staged else []))
    if any(path.startswith(b"src/c/pll_mini/") for path in changed.splitlines()):
        run(sys.executable, "src/c/pll_mini/tools/check_plugin_ownership.py")
    if any(path.startswith((b"src/c/pll_mini/node/", b"src/sv/agent/clock_tree/node/"))
           or path == b"tools/check_clock_node_coverage.py" for path in changed.splitlines()):
        run(sys.executable, "tools/check_clock_node_coverage.py")
    dw_emmc_gate = {b"tools/check_dw_emmc_read.py", b"tools/run_dw_emmc_read_probe.py",
                    b"tools/dw_emmc_read_probe.sv", b"tools/dw_emmc_hot_path_probe.sv",
                    b"tools/dw_emmc_ral_readback_probe.sv",
                    b"tools/run_dw_emmc_ral_probe.py", b"tools/dw_emmc_sequence_prediction_probe.sv"}
    dw_emmc_paths = changed.splitlines()
    if outgoing.returncode == 0:
        dw_emmc_paths += outgoing.stdout.splitlines()
    if ({b"tools/check_sv_declaration_ownership.py", b"tools/check_sv_filelist_order.py",
         b"tools/check_dw_emmc_compile.py", b"tools/dw_emmc_compile_ral.txt",
         b"tools/check_dw_emmc_generation.py"} & set(dw_emmc_paths)
            and not any(path.startswith(b"src/sv/agent/dw_emmc/") and path.endswith((b".j2", b".py", b".yaml", b".json"))
                        for path in dw_emmc_paths)):
        run(sys.executable, "tools/check_template_pruning.py", "--family", "src/sv/agent/dw_emmc")
    if any(path.startswith(b"src/sv/agent/dw_emmc/") or path in dw_emmc_gate
           for path in dw_emmc_paths):
        run(sys.executable, "tools/check_dw_emmc_read.py")


def main() -> int:
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    if sys.argv[1:] == ["--verify-publication"]:
        check_index(ROOT)
        print(verify_publication(policy))
        return 0
    if sys.argv[1:]:
        raise ValueError("unsupported source validator arguments")
    challenge = os.environ.get("CODEX_GATE_CHALLENGE")
    phase = os.environ.get("CODEX_GATE_PHASE", "delivery")
    if phase not in {"source", "delivery"} or not challenge:
        raise ValueError("this validator must run from the managed quality gate")
    published_revision = verify_publication(policy) if phase == "delivery" else None
    validate_source(staged=phase == "source")
    source = policy["source_submission"]
    if phase == "source":
        command = source["command_windows"] if os.name == "nt" else source["command"]
        receipt_path = ROOT / source["receipt"]
        receipt = {
            "schema_version": "agent-source-ready/1",
            "status": "source-ready",
            "claim_scope": "source-checkpoint",
            "challenge": challenge,
            "policy_sha256": canonical_sha256(policy),
            "command_sha256": canonical_sha256(command),
            "validator_id": source["validator_id"],
            "artifact_tree": artifact_tree(),
            "artifact_hashes": artifact_hashes(policy),
        }
    else:
        command = policy["delivery_command_windows"] if os.name == "nt" else policy["delivery_command"]
        receipt_path = ROOT / policy["ready_receipt"]
        receipt = {
            "schema_version": 2,
            "status": "delivery-ready",
            "challenge": challenge,
            "policy_sha256": canonical_sha256(policy),
            "delivery_command_sha256": canonical_sha256(command),
            "validator_id": policy["validator_id"],
            "artifact_tree": artifact_tree(),
            "artifact_hashes": artifact_hashes(policy),
            "published_revision": published_revision,
        }
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print(f"{phase} validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
