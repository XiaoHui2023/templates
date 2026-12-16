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


def verify(files, controller, card, dma, clock):
    listed = [name for name in files["all.f"].splitlines() if name]
    sources = {path for path in files if path.endswith(".sv")}
    if len(listed) != len(sources) or set(listed) != sources:
        raise ValueError(f"incorrect all.f: missing={sorted(sources - set(listed))}, "
                         f"unbuilt={sorted(set(listed) - sources)}, repeated={len(listed) - len(set(listed))}")
    for path in sources:
        check_source(files[path], path)
    check_type_order(files, listed)
    if any("clock_phase" in path or re.search(r"\b(?:calibrate_clock_phases|clock_phase_\w+)\b", files[path])
           for path in sources):
        raise ValueError("withdrawn clock phase adapter or calibrator is still generated")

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
        for pin in ("link_chip_clk", "link_card_clk"):
            if bool(re.search(rf"\binput wire {pin}\b", files[path])) != (card == "emmc"):
                raise ValueError(f"phase clock port disagrees with card type: {path}:{pin}")

    phase_argument = re.search(r"extern task rw_test\([^\n]*, bit auto_clock_phase = 0\);", kit)
    phase_route = "auto_clock_phase == local::auto_clock_phase;"
    if (bool(phase_argument) != (card == "emmc")
        or kit.count(phase_route) != 2 * int(card == "emmc")):
        raise ValueError("incorrect rw_test phase switch default or route")
    phase_flow = files["sequence/test/rw.sv"]
    speed_flow = files["sequence/test/speed_mode.sv"]
    initial = files["sequence/flow/initial.sv"]
    power_up = files["sequence/operation/power_up/op.sv"]
    switch_bus = files["sequence/flow/switch_bus.sv"]
    freq_set = files["sequence/operation/frequence_set/op.sv"]
    callback = files["component/callback.sv"]
    service_path = "top/link_clock_interface.sv"
    if (service_path in sources) != (card == "emmc"):
        raise ValueError("link clock measurement service must only exist for eMMC")
    if any("max_link_delay_ps" in files[path] for path in sources):
        raise ValueError("link phase must not require a manually configured propagation bound")
    if card == "emmc" and (
        any(re.search(r"\b(?:measure_low_speed|measure_target_period)\b", files[path]) for path in sources)
        or {path for path in sources if "link_clock_if.measure_active_clock(" in files[path]}
        != {"sequence/operation/power_up/op.sv"}
        or power_up.count("link_clock_if.measure_active_clock(") != 1
        or not re.search(r"`uvm_create\(power_up_seq\)\s*power_up_seq\.link_clock_frequency_hz = freq;\s*"
                         r"`uvm_rand_send\(power_up_seq\)", initial)
        or not re.search(r"if \(measurement_attempted\)\s*return;\s*measurement_attempted = 1;\s*"
                         r"if \(frequency_hz <= 0 \|\| budget_ns <= 0\)", files[service_path])
        or "longint measured_delay_fs = -1;" not in files[service_path]
        or "remaining = deadline - $realtime;" not in power_up
        or re.search(r"\bforce\b", files[service_path])
    ):
        raise ValueError("link delay must be attempted once, unconditionally during initialization only")
    if card == "emmc" and (
        not re.search(r"if \(apply_link_phase && p_sequencer\.vif != null\)\s*"
                      r"apply_measured_link_phase\(freq_set_request\.frequence\);\s*"
                      r"p_sequencer\.set_frequence\(freq_set_request\.frequence\);", freq_set)
        or not re.search(r"link_delay_fs = p_sequencer\.vif\.monitor_if\.link_clock_if\.measured_delay_fs;\s*"
                         r"if \(link_delay_fs < 0\)\s*return;", freq_set)
        or not re.search(r"cb\.apply_link_phase\(int'\(ctx\.bus_speed_mode_cur\), frequency_hz, link_delay_fs\);"
                         r"\s*endtask", freq_set)
        or freq_set.count("cb.apply_link_phase(") != 1
        or "apply_link_phase == local::auto_clock_phase;" not in phase_flow
        or speed_flow.count(phase_route) != 1
        or not re.search(r"freq_set_seq\.apply_link_phase = apply_link_phase;\s*`uvm_rand_send\(freq_set_seq\)", switch_bus)
    ):
        raise ValueError("link phase must use the frequency request before applying that same frequency")
    if card == "emmc" and not re.search(
        r'virtual task apply_link_phase\(\s*input int bus_speed_mode,\s*input int frequency_hz,'
        r'\s*input longint one_way_delay_fs\s*\);\s*`uvm_fatal\("CLOCK_PHASE",'
        r' "apply_link_phase callback must be overridden"\)\s*endtask', callback,
    ):
        raise ValueError("link phase callback must take only independent inputs and require a platform override")
    if card != "emmc" and any(re.search(r"\b(?:auto_clock_phase|apply_link_phase|measure_link_delay|measure_active_clock|link_clock_if|link_delay_fs)\b",
                                       files[path]) for path in sources):
        raise ValueError("phase code leaked outside eMMC")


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
                if card != "emmc":
                    controls.append(("top/monitor_interface.sv", "input wire link_card_clk;"))
                else:
                    kit = "component/kit_sequencer.sv"
                    freq_set = "sequence/operation/frequence_set/op.sv"
                    mutations = (
                        {kit: files[kit].replace("bit auto_clock_phase = 0", "bit auto_clock_phase = 1")},
                        {kit: files[kit].replace(
                            "\n        auto_clock_phase == local::auto_clock_phase;", "", 1)},
                        {"sequence/test/speed_mode.sv": files["sequence/test/speed_mode.sv"].replace(
                            "auto_clock_phase == local::auto_clock_phase;", "auto_clock_phase == 0;")},
                        {"sequence/operation/power_up/op.sv": files["sequence/operation/power_up/op.sv"].replace(
                            "remaining = deadline - $realtime;",
                            "remaining = settings.boot_cfg.power_up_time_ns * 1ns;")},
                        {"sequence/base.sv": files["sequence/base.sv"].replace(
                            "root_map.set_auto_predict(1);", "root_map.set_auto_predict(0);")},
                        {"component/callback.sv": files["component/callback.sv"].replace(
                            "input longint one_way_delay_fs", "input longint one_way_delay_fs, output bit applied")},
                        {"component/callback.sv": files["component/callback.sv"].replace(
                            "input longint one_way_delay_fs", "input longint one_way_delay_fs, input longint period_fs")},
                        {"component/callback.sv": files["component/callback.sv"].replace(
                            '`uvm_fatal("CLOCK_PHASE", "apply_link_phase callback must be overridden")', "")},
                        {freq_set: files[freq_set].replace(
                            "frequency_hz, link_delay_fs);", "frequency_hz, 2 * link_delay_fs);")},
                        {freq_set: files[freq_set].replace(
                            "apply_measured_link_phase(freq_set_request.frequence);",
                            "apply_measured_link_phase(200000000);")},
                        {freq_set: files[freq_set].replace(
                            "    if (apply_link_phase && p_sequencer.vif != null)",
                            "    p_sequencer.set_frequence(freq_set_request.frequence);\n"
                            "    if (apply_link_phase && p_sequencer.vif != null)", 1).replace(
                            "\n    p_sequencer.set_frequence(freq_set_request.frequence);\nendtask",
                            "\nendtask", 1)},
                        {"top/link_clock_interface.sv": files["top/link_clock_interface.sv"] +
                         "\nmodule obsolete_observer; task measure_target_period(); endtask endmodule"},
                        {"sequence/flow/initial.sv": files["sequence/flow/initial.sv"].replace(
                            "power_up_seq.link_clock_frequency_hz = freq;",
                            "if (measure_link_delay) power_up_seq.link_clock_frequency_hz = freq;")},
                        {"sequence/flow/switch_bus.sv": files["sequence/flow/switch_bus.sv"].replace(
                            "freq_set_seq.apply_link_phase = apply_link_phase;",
                            "p_sequencer.vif.monitor_if.link_clock_if.measure_active_clock(6000000, 10000);\n"
                            "    freq_set_seq.apply_link_phase = apply_link_phase;")},
                        {"top/link_clock_interface.sv": files["top/link_clock_interface.sv"].replace(
                            "measurement_attempted = 1;", "")},
                        {freq_set: files[freq_set].replace("if (link_delay_fs < 0)", "if (link_delay_fs == 0)")},
                    )
                    for mutation in mutations:
                        try:
                            verify(files | mutation, controller, card, dma, clock)
                        except ValueError:
                            rejected += 1
                        else:
                            raise ValueError("generation check accepted an invalid link phase contract")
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
