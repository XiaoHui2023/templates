"""Validate DW SPI's generated feature matrix and 1x software CS routing."""

from itertools import product
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from check_template_pruning import ROOT, renderer


FAMILY = ROOT / "src/sv/agent/dw_spi"
KIT = "component/kit_sequencer.sv"
OP = "sequence/operation/transfer/op.sv"
DMA_TEST = "sequence/test/dma.sv"
SOFTWARE_CS = re.compile(r"\b(?:SOFTWARE_CS|software_chip_select|set_chip_select)\b")
SELECT = "p_sequencer.set_chip_select(rq.cs_id, 1'b1);"
RELEASE = "p_sequencer.set_chip_select(rq.cs_id, 1'b0);"


def verify(files: dict[str, str], software_cs: bool, byte_reorder: bool, dma: str) -> None:
    """Verify coverage and feature ownership in one generated profile."""
    listed = files["all.f"].splitlines()
    if len(listed) != len(set(listed)) or set(files) != {"all.f", *listed}:
        raise ValueError("all.f and generated source inventory disagree")
    if (DMA_TEST in files) != (dma != "off"):
        raise ValueError("DMA test presence disagrees with DMA mode")
    for path, source in files.items():
        if not source.strip() or re.search(r"\n[ \t]*\n[ \t]*\n", source):
            raise ValueError(f"empty or excessively spaced output: {path}")
    source = "\n".join(files.values())
    if bool(SOFTWARE_CS.search(source)) != software_cs:
        raise ValueError("software CS disabled-path isolation failed")
    if bool(re.search(r"\breorder_bytes\b", source)) != byte_reorder:
        raise ValueError("byte ordering disabled-path isolation failed")

    kit = files[KIT]
    for name in ("flash_write", "flash_read", "rw_test", "speed_test", "dma_test"):
        signatures = re.findall(r"\btask (?:dw_spi_kit_sequencer::)?" + name + r"\((.*?)\);", kit, re.S)
        if name == "dma_test" and dma == "off":
            if signatures:
                raise ValueError("DMA kit API leaked")
            continue
        normalized = {" ".join(signature.split()) for signature in signatures}
        if len(signatures) != 2 or len(normalized) != 1:
            raise ValueError(f"kit declaration and definition disagree: {name}")
        if ("bit software_chip_select = 1'b0" in signatures[0]) != (software_cs and name != "dma_test"):
            raise ValueError(f"incorrect software CS argument: {name}")
    if not software_cs:
        return

    if kit.count("cs_control_mode == dw_spi_base_item::SOFTWARE_CS;") != 3:
        raise ValueError("kit selector must reach all three per-transfer configuration packets")
    speed = files["sequence/test/speed.sv"]
    if "speed_value == 1 && software_chip_select ? SOFTWARE_CS : HARDWARE_CS" not in speed:
        raise ValueError("speed test must use software CS only at 1x")
    request = files["sequence/operation/transfer/req.sv"]
    if not re.search(
        r"if \(cs_control_mode == SOFTWARE_CS\)\s*\{"
        r"\s*host_mode == MASTER;\s*frame_mode == STANDARD;"
        r"\s*speed_multiplier == 1;\s*io_lanes == 1;",
        request,
    ):
        raise ValueError("software CS requires master 1x standard single-lane operation")
    op = files[OP]
    ser_start = "register_access.select_hardware_chip(cfg.ser);"
    ser_stop = "register_access.release_hardware_chip_selects();"
    if (op.count(SELECT) != 1 or op.count(RELEASE) != 1
            or not re.search(re.escape(SELECT) + r".*?" + re.escape(ser_start), op, re.S)
            or not re.search(re.escape(ser_stop) + r".*?" + re.escape(RELEASE), op, re.S)):
        raise ValueError("software CS must bracket native SER selection exactly once")


def main() -> None:
    """Render all combinations and reject deliberate feature and ordering defects."""
    render = renderer()
    reports = {}
    rejected = 0
    with TemporaryDirectory(prefix="dw-spi-generation-") as directory:
        root = Path(directory)
        for software_cs, byte_reorder, dma in product((False, True), (False, True), ("off", "internal", "external")):
            name = f"cs{int(software_cs)}-order{int(byte_reorder)}-{dma}"
            config = root / f"{name}.yaml"
            config.write_text(json.dumps(dict(software_cs=software_cs, byte_reorder=byte_reorder,
                                              internal_dma=dma == "internal", external_dma=dma == "external")),
                              encoding="utf-8")
            output = root / name
            subprocess.run([render, str(FAMILY), str(config), str(output)], cwd=ROOT,
                           capture_output=True, check=True, timeout=25)
            files = {p.relative_to(output).as_posix(): p.read_text(encoding="utf-8")
                     for p in output.rglob("*") if p.is_file()}
            verify(files, software_cs, byte_reorder, dma)
            reports[name] = len(files)
            if dma == "off" and not byte_reorder:
                mutant = (files | {OP: files[OP].replace(SELECT, RELEASE)} if software_cs else
                          files | {KIT: files[KIT] + "\nextern task set_chip_select();\n"})
                try:
                    verify(mutant, software_cs, byte_reorder, dma)
                except ValueError as error:
                    expected = "bracket native SER" if software_cs else "disabled-path isolation"
                    if expected not in str(error):
                        raise
                    rejected += 1
                else:
                    raise ValueError(f"software CS negative control survived: {name}")
    print(json.dumps(dict(passed=True, family=FAMILY.relative_to(ROOT).as_posix(),
                          profiles=reports, rejected_controls=rejected)))


if __name__ == "__main__":
    main()
