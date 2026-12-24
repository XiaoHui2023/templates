"""Check conditional DW eMMC products against their compile lists."""

from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json
from pathlib import Path
import re
import subprocess
import tempfile

from check_dw_emmc_read import FAMILY
from check_dw_emmc_compile import compile_filelist, toolchain
from check_sv_declaration_ownership import check_source, self_test
from check_sv_filelist_order import check_type_order, self_test as order_self_test
from check_template_pruning import ROOT, renderer


CONTROLLERS = (("mshc", "emmc"), ("mshc", "sdcard"), ("mshc", "sdio"), ("mobile_storage", "sdio"))
DESCRIPTORS = {"mshc": "model/data/adma_des.sv", "mobile_storage": "model/data/idmac_descriptor.sv"}
DMA_TEST = "sequence/test/dma.sv"
CLOCK = "contract_clock"


def assert_no_external_phase(files):
    """Reject retired board-specific phase control without blocking standard tuning."""
    symbols = re.compile(
        r"\b(?:auto_clock_phase|apply_(?:measured_)?link_phase|calibrate_clock_phases|clock_phase_\w+|"
        r"link_(?:chip_clk|card_clk|clock_if|clock_frequency_hz|delay_fs)|"
        r"measure_(?:active_clock|link_delay|low_speed|target_period)|measured_delay_fs|CLOCK_PHASE)\b"
    )
    for path, content in files.items():
        if "link_clock_interface" in path or "clock_phase" in path or (path.endswith(".sv") and symbols.search(content)):
            raise ValueError(f"retired external phase control: {path}")


def verify(files, controller, card, dma, clock):
    assert_no_external_phase(files)
    listed = [name for name in files["all.f"].splitlines() if name]
    sources = {path for path in files if path.endswith(".sv")}
    if len(listed) != len(sources) or set(listed) != sources:
        raise ValueError(f"incorrect all.f: missing={sorted(sources - set(listed))}, "
                         f"unbuilt={sorted(set(listed) - sources)}, repeated={len(listed) - len(set(listed))}")
    for path in sources:
        check_source(files[path], path)
    check_type_order(files, listed)
    dma_sources = {*DESCRIPTORS.values(), DMA_TEST}
    expected = {DESCRIPTORS[controller], DMA_TEST} if dma else set()
    if sources & dma_sources != expected:
        raise ValueError("Incorrect DMA file set")
    kit = files["component/kit_sequencer.sv"]
    sequence_base = files["sequence/base.sv"]
    pre_start = re.search(r"^    task pre_start\(\);.*?^    endtask$", sequence_base, re.M | re.S)
    if (not pre_start or "super.pre_start();" not in pre_start[0]
        or "root_map.set_auto_predict(1);" not in pre_start[0]
        or "set_auto_predict(" in kit or "start_kit_sequence(" in kit):
        raise ValueError("RAL prediction must be initialized by the common sequence pre_start")
    for symbol in ("dma_test", "use_dma"):
        if bool(re.search(rf"\b{symbol}\b", kit)) != dma:
            raise ValueError(f"DMA API presence disagrees with enable_dma: {symbol}")
    for path in ("top/interface.sv", "top/monitor_interface.sv"):
        if bool(re.search(rf"\b{CLOCK}\b", files[path])) != clock:
            raise ValueError(f"monitor clock presence disagrees with enable: {path}")

    tune_command = 21 if card == "emmc" else 19
    if (not re.search(r"extern task tune_phase\(", kit)
        or bool(re.search(r"extern task tune_test\(", kit)) != (card == "emmc")
        or not re.search(rf"\bcmd_index\s*==\s*{tune_command};", files["model/command/send_tuning_block.sv"])):
        raise ValueError("standard tuning command must remain generated")
    if card == "emmc" and not re.search(r"transition_frequency_hz\s*=\s*6000000;", files["sequence/flow/switch_bus.sv"]):
        raise ValueError("the ordinary eMMC bus transition must remain at 6 MHz")


def build_profile(job):
    """Render and elaborate a profile in its own directory and process."""
    executable, work, (controller, card), dma, clock = job
    name = f"{controller}-{card}-dma{int(dma)}-monitor{int(clock)}"
    output = work / name
    config = work / f"{name}.yaml"
    config.write_text(json.dumps({"controller_ip": controller, "card_type": card, "enable_dma": dma,
                                 "monitored_clocks": [{"name": CLOCK, "enable": clock}]}), encoding="utf-8")
    result = subprocess.run([executable, str(FAMILY), str(config), str(output)],
                            capture_output=True, timeout=25)
    if result.returncode:
        raise RuntimeError(f"{name}: {result.stderr.decode(errors='replace')}")
    files = {p.relative_to(output).as_posix(): p.read_text(encoding="utf-8")
             for p in output.rglob("*") if p.is_file()}
    try:
        verify(files, controller, card, dma, clock)
    except ValueError as error:
        raise ValueError(f"{name}: {error}") from error
    uvm = toolchain()
    compile_filelist(output, uvm, controller)
    reorder_rejected = (controller, card, dma, clock) == ("mshc", "emmc", False, False)
    if reorder_rejected:
        compile_filelist(output, uvm, controller, bad_order=True)
    return controller, card, dma, clock, name, files, reorder_rejected


def main():
    reports = {}
    rejected = 0
    self_test()
    order_self_test()
    executable = renderer()
    with tempfile.TemporaryDirectory(prefix="dw-emmc-generation-") as temporary, \
         ProcessPoolExecutor(max_workers=4) as pool:
        work = Path(temporary)
        jobs = ((executable, work, *profile) for profile in product(CONTROLLERS, (False, True), (False, True)))
        for controller, card, dma, clock, name, files, reorder_rejected in pool.map(build_profile, jobs):
            rejected += int(reorder_rejected)
            reports[name] = len(files)
            if not dma and not clock:
                bad_order = files["all.f"].splitlines()
                bad_order.remove("component/sequencer.sv")
                bad_order.insert(bad_order.index("sequence/base.sv"), "component/sequencer.sv")
                try:
                    verify(files | {"all.f": "\n".join(bad_order)}, controller, card, dma, clock)
                except ValueError as error:
                    if "sequence/operation/base/req.sv" not in str(error) or "used before" not in str(error):
                        raise
                    rejected += 1
                else:
                    raise ValueError("generated filelist accepted request before sequencer")
                controls = [("component/kit_sequencer.sv", "extern task dma_test();"),
                            ("top/interface.sv", f"input wire {CLOCK};")]
                for path, addition in (
                    ("top/link_clock_interface.sv", "interface retired_probe; endinterface"),
                    ("top/monitor_interface.sv", "wire link_card_clk;"),
                    ("component/callback.sv", "virtual task apply_link_phase(); endtask"),
                    ("component/kit_sequencer.sv", "bit auto_clock_phase;"),
                    ("sequence/operation/power_up/op.sv", "bit measure_link_delay;"),
                ):
                    try:
                        verify(files | {path: files.get(path, "") + "\n" + addition}, controller, card, dma, clock)
                    except ValueError as error:
                        if str(error) != f"retired external phase control: {path}":
                            raise
                        rejected += 1
                    else:
                        raise ValueError(f"generation check accepted retired feature: {path}")
                for path, old, new, reason in (
                    ("sequence/base.sv", "root_map.set_auto_predict(1);", "root_map.set_auto_predict(0);",
                     "RAL prediction must be initialized"),
                    ("model/command/send_tuning_block.sv",
                     f"cmd_index == {21 if card == 'emmc' else 19};", "cmd_index == 20;",
                     "standard tuning command"),
                ):
                    if old not in files[path]:
                        raise ValueError(f"missing control target: {path}")
                    try:
                        verify(files | {path: files[path].replace(old, new)}, controller, card, dma, clock)
                    except ValueError as error:
                        if not str(error).startswith(reason):
                            raise
                        rejected += 1
                    else:
                        raise ValueError(f"generation check accepted invalid baseline behavior: {path}")
                for path, snippet in controls:
                    try:
                        verify(files | {path: files[path] + "\n" + snippet}, controller, card, dma, clock)
                    except ValueError:
                        rejected += 1
                    else:
                        raise ValueError(f"pruning check accepted a disabled feature in {path}")
    try:
        check_source("package type_only;\ntypedef int status_t;\nendpackage", "invalid.sv")
    except ValueError:
        rejected += 1
    else:
        raise ValueError("package policy accepted a type-only package")
    print(json.dumps({"passed": True, "family": FAMILY.relative_to(ROOT).as_posix(),
                      "profiles": reports, "compiled_profiles": len(reports), "rejected_controls": rejected}))


if __name__ == "__main__":
    main()
