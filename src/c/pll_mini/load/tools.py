from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Sequence

_PKG_ROOT = Path(__file__).resolve().parent.parent

_RALFCONV_URL = "https://github.com/XiaoHui2023/ralfconv"
_CONSOLVER_URL = "https://github.com/XiaoHui2023/consolver"
_TOOL_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def log_stage_start(
    component: str,
    action: str,
    label: str,
    **fields: object,
) -> float:
    """Return a timer for callers that still measure stages internally."""
    _ = component, action, label, fields
    return time.perf_counter()


def log_stage_done(
    component: str,
    action: str,
    label: str,
    started_at: float,
    **fields: object,
) -> None:
    """Keep the stage logging call sites silent."""
    _ = component, action, label, started_at, fields


def bin_dir() -> Path:
    """返回 ralfconv 所在目录。"""
    root = _PKG_ROOT / "bin"
    if sys.platform != "win32" and root.is_dir():
        for entry in root.iterdir():
            if entry.is_file():
                _ensure_executable(entry)
    return root


def _tool_name(base: str) -> str:
    if sys.platform == "win32":
        return f"{base}.exe"
    return base


def _ensure_executable(path: Path) -> None:
    """非 Windows 上 clone 后若无执行位则补上，避免 core.filemode=false 等情形。"""
    if sys.platform == "win32" or not path.is_file():
        return
    if os.access(path, os.X_OK):
        return
    try:
        mode = path.stat().st_mode
        os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        return


def _missing_tool_error(tool: str, url: str, exe: Path) -> FileNotFoundError:
    bindir = bin_dir()
    return FileNotFoundError(
        f"找不到 {tool} 可执行文件: {exe}\n请从 {url} 下载，将可执行文件放到 {bindir}"
    )


def ralfconv_path(base: Path | None = None) -> Path:
    root = base if base is not None else bin_dir()
    path = root / _tool_name("ralfconv")
    _ensure_executable(path)
    return path


def consolver_path(base: Path | None = None) -> Path:
    root = base if base is not None else bin_dir()
    path = root / _tool_name("consolver")
    _ensure_executable(path)
    return path


def run_ralfconv_flat(
    ralf_path: Path,
    *,
    include_dirs: Sequence[Path] = (),
    base_offset: int = 0,
    include_access: bool = False,
) -> str:
    """调用 ralfconv 把 RALF 转为 flat JSON 文本。"""
    exe = ralfconv_path()
    if not exe.is_file():
        raise _missing_tool_error("ralfconv", _RALFCONV_URL, exe)
    if not ralf_path.is_file():
        raise FileNotFoundError(f"RALF 文件不存在: {ralf_path}")
    cmd = [
        str(exe),
        "-i",
        str(ralf_path),
        "--format",
        "flat-binding" if include_access else "flat",
        "-b",
        str(base_offset),
    ]
    for inc in include_dirs:
        cmd.extend(["-I", str(inc)])
    started_at = log_stage_start(
        "ralfconv",
        "flat",
        str(ralf_path),
        base_offset=base_offset,
        include_dirs=len(include_dirs),
    )
    proc = subprocess.run(
        cmd,
        creationflags=_TOOL_CREATION_FLAGS,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    log_stage_done(
        "ralfconv",
        "flat",
        str(ralf_path),
        started_at,
        returncode=proc.returncode,
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise RuntimeError(f"ralfconv {ralf_path}: exit {proc.returncode}: {detail or '无输出'}")
    return proc.stdout


def run_consolver_solve(
    smt2_text: str,
    *,
    timeout_ms: int | None = None,
) -> str:
    """Solve SMT-LIB text once and return consolver-compatible JSON text."""
    started_at = log_stage_start(
        "consolver",
        "solve",
        "input-text",
        bytes=len(smt2_text.encode("utf-8")),
        timeout_ms=timeout_ms or 0,
    )
    raw = _solve_smt2_text_json(smt2_text, timeout_ms=timeout_ms)
    log_stage_done(
        "consolver",
        "solve",
        "input-text",
        started_at,
        returncode=0,
    )
    return raw


def _solve_smt2_text_json(
    smt2_text: str,
    *,
    timeout_ms: int | None,
) -> str:
    if timeout_ms is not None:
        if timeout_ms <= 0:
            raise ValueError("consolver timeout_ms must be positive")

    exe = consolver_path()
    if not exe.is_file():
        raise _missing_tool_error("consolver", _CONSOLVER_URL, exe)

    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            suffix=".smt2",
            prefix="pll_mini_",
            encoding="utf-8",
            delete=False,
        ) as temp_file:
            temp_file.write(smt2_text)
            temp_path = Path(temp_file.name)

        cmd = [str(exe), "solve", str(temp_path), "--format", "json"]
        if timeout_ms is not None:
            cmd.extend(["--timeout-ms", str(timeout_ms)])

        proc = subprocess.Popen(
            cmd,
            creationflags=_TOOL_CREATION_FLAGS,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            stdout, stderr = proc.communicate(
                timeout=(timeout_ms / 1000 + 5) if timeout_ms is not None else None
            )
        except subprocess.TimeoutExpired as exc:
            # The packaged Windows executable may own a worker subprocess.
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    creationflags=_TOOL_CREATION_FLAGS,
                    capture_output=True,
                    check=False,
                    timeout=5,
                )
            else:
                proc.kill()
            proc.communicate()
            raise RuntimeError(
                f"consolver process timeout: {timeout_ms} ms + startup grace"
            ) from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    if proc.returncode != 0:
        detail = stderr.strip() or stdout.strip()
        raise RuntimeError(
            f"consolver failed with code {proc.returncode}: {detail or 'no output'}"
        )
    return stdout
