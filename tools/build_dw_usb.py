"""Render a fresh DW USB directory and preserve former output for recovery."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from check_sv_filelist_source import check_filelist_source

ROOT = Path(__file__).resolve().parents[1]
FAMILY = ROOT / "src/sv/agent/dw_usb"


def generate(renderer: str, source: Path, config: Path, output: Path, *, quiet: bool = False) -> Path | None:
    """Publish only a complete render and retain any directory it replaces."""
    source = source.resolve(strict=True)
    config = config.resolve(strict=True)
    filelist = source / "all.f.j2"
    check_filelist_source(filelist.read_text(encoding="utf-8"), str(filelist))
    if output.is_symlink():
        raise ValueError("the generated directory cannot be a symbolic link")
    output = output.resolve()
    if output == output.parent or output == source or output in source.parents or output in config.parents:
        raise ValueError("choose a dedicated generated directory outside the source tree")
    if source in output.parents or (output.exists() and not output.is_dir()):
        raise ValueError("choose a dedicated generated directory outside the source tree")
    output.parent.mkdir(parents=True, exist_ok=True)
    previous = None
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".dw-usb-render-") as temp:
        stage = Path(temp) / "output"
        subprocess.run([renderer, str(source), str(config), str(stage)], check=True, timeout=90,
                       stdout=subprocess.DEVNULL if quiet else None)
        files = {path.relative_to(stage).as_posix() for path in stage.rglob("*") if path.is_file()}
        listed = (stage / "all.f").read_text(encoding="utf-8").splitlines()
        if len(listed) != len(set(listed)) or set(listed) != files - {"all.f"}:
            raise ValueError("all.f and the generated files differ")
        if output.exists():
            previous_folder = Path(tempfile.mkdtemp(dir=output.parent, prefix=f".{output.name}-previous-"))
            previous = previous_folder / output.name
            output.rename(previous)
        try:
            stage.rename(output)
        except OSError:
            if previous is not None:
                previous.rename(output)
                previous.parent.rmdir()
            raise
    return previous


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--jinja-build", default=os.environ.get("JINJA_BUILD") or shutil.which("jinja_build"))
    args = parser.parse_args()
    if not args.jinja_build:
        parser.error("provide --jinja-build or set JINJA_BUILD")
    previous = generate(args.jinja_build, FAMILY, args.config, args.output)
    if previous is not None:
        print(f"Former output preserved at {previous}")


if __name__ == "__main__":
    main()
