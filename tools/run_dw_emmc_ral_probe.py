"""Exercise the generated wait_field API with an isolated timed RAL bus fixture."""

from pathlib import Path
import re
import subprocess
import tempfile

from run_dw_emmc_read_probe import build_probe


def operation(source, name):
    return re.search(rf"^task (\w+)::{name}\(.*?^endtask$", source, re.M | re.S)[0]


def run_ral_probe(generated, baseline):
    source = (generated / "sequence/operation/wait_field/op.sv").read_text(encoding="utf-8")
    wait = operation(source, "wait_field")
    support = ""
    if not baseline:
        wait += "\n" + operation(source, "wait_register_bits")
        base = (generated / "sequence/operation/base/op.sv").read_text(encoding="utf-8")
        support = re.search(r"^    function uvm_reg_data_t register_field_mask\(.*?(?=^    task pre_start\()",
                            base, re.M | re.S)[0]
    wait = re.sub(r"^task \w+::", "task wait_operation::", wait, flags=re.M)

    with tempfile.TemporaryDirectory(prefix="dw-emmc-ral-probe-") as temp:
        work = Path(temp)
        (work / "ral_wait.svh").write_text(wait, encoding="utf-8")
        (work / "ral_support.svh").write_text(support, encoding="utf-8")
        flags = [f"-I{work}"]
        if not baseline:
            flags.append("-DDW_EMMC_READBACK_CANDIDATE")
        binary = build_probe(work, "dw_emmc_ral_readback_probe", flags)
        for scenario, failure in (("rise", "wait field timeout"),
                                  ("fall", "wait returned before current readback matched")):
            cases = [()] * 2 if baseline else [(), ("+predict",), ("+bad_status",),
                                                ("+predict", "+bad_status")]
            for repetition, options in enumerate(cases, 1):
                result = subprocess.run(["sh", "-c", 'ulimit -c 0; exec "$@"', "sh", binary,
                                         f"+{scenario}", *options],
                                        cwd=work, check=False, capture_output=True, text=True, timeout=5)
                trace = result.stdout + result.stderr
                if baseline:
                    if not result.returncode or failure not in trace:
                        raise RuntimeError(f"baseline did not reproduce {scenario}: {trace}")
                    print(f"BASELINE REJECTED {scenario} run {repetition}: {failure}", flush=True)
                elif result.returncode or "RAL_READBACK_PROBE_PASS" not in trace:
                    raise RuntimeError(f"RAL readback probe failed for {scenario}: {trace}")
                else:
                    print(f"PASS RAL readback {scenario} {options}", flush=True)
