"""Exercise the SVT AXI generation entry without requiring the vendor VIP."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile

from check_template_pruning import ROOT, renderer


FAMILY = "src/sv/top/svt_axi"
FILES = ("import.sv", "cfg.sv", "if.sv", "adapter.sv", "slave_response_seq.sv", "snapshot.sv", "env.sv")


def render(executable: str, config: Path, output: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([executable, str(ROOT / FAMILY), str(config), str(output)],
                          capture_output=True, timeout=20, env=os.environ | {"PYTHONIOENCODING": "utf-8"})


def check_outputs(output: Path, prefix: str, bounds: tuple[int, int, int, int]) -> int:
    files = {p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()}
    if files != {"all.f", *FILES} or (output / "all.f").read_text(encoding="utf-8").splitlines() != list(FILES):
        raise ValueError("incorrect AXI output set or filelist order")
    if (ROOT / FAMILY / "all.f").read_text(encoding="utf-8").splitlines() != list(FILES):
        raise ValueError("legacy and generated AXI filelists differ")
    source = {name: (output / name).read_text(encoding="utf-8") for name in FILES}
    for file, suffix in zip(FILES[1:], ("config", "if", "adapter", "slave_response_seq", "snapshot", "env"), strict=True):
        declaration = "interface" if suffix == "if" else "class"
        if f"{declaration} {prefix}{suffix} " not in source[file]:
            raise ValueError(f"{file}: incorrect generated public name")
    for name, value in zip(("arready_min", "arready_max", "rvalid_min", "rvalid_max"), bounds, strict=True):
        if f"int {name}_cycles = {value};" not in source["cfg.sv"]:
            raise ValueError(f"generated configuration lost {name}")
    if ("SVT_AXI_MAX_ARREADY_DELAY" in source["import.sv"]) != (bounds[0] >= 0):
        raise ValueError("ARREADY limit must be emitted only when configured")
    if bounds[0] >= 0 and f"`define SVT_AXI_MAX_ARREADY_DELAY {max(400, bounds[1])}" not in source["import.sv"]:
        raise ValueError("ARREADY limit does not cover its configured range")
    for token in (
        "if (resp_req.xact_type == svt_axi_slave_transaction::READ)\n                apply_read_timing();",
        "reference_event_for_addr_ready_delay = svt_axi_transaction::ADDR_VALID;",
        "addr_ready_delay = sample_cycles(cfg.arready_min_cycles, cfg.arready_max_cycles);",
        "rvalid_delay[i] = sample_cycles(cfg.rvalid_min_cycles, cfg.rvalid_max_cycles);",
    ):
        if token not in source["slave_response_seq.sv"]:
            raise ValueError(f"response sequence lost {token!r}")
    if "if (cfg.has_read_timing())\n        configure_read_timing();" not in source["env.sv"]:
        raise ValueError("configuration must leave the inherited response sequence untouched")
    return len(files)


def check_transactions(executable: str, output: Path, work: Path) -> None:
    obj = work / "obj"
    result = subprocess.run(
        [executable, "--binary", "-Wno-fatal", "--top-module", "svt_axi_timing_probe", f"-I{output}",
         "--Mdir", str(obj), str(ROOT / "tools/svt_axi_timing_probe.sv")],
        cwd=work, capture_output=True, timeout=100,
    )
    if result.returncode:
        raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
    binary = obj / ("Vsvt_axi_timing_probe.exe" if os.name == "nt" else "Vsvt_axi_timing_probe")
    result = subprocess.run([str(binary)], cwd=work, capture_output=True, timeout=10, check=True)
    if b"SVT AXI timing transaction probe passed" not in result.stdout:
        raise ValueError(result.stdout.decode(errors="replace"))


def main() -> None:
    executable = renderer()
    profiles = {}
    rejected = {
        "prefix": ({"class_prefix": "invalid-name"}, "class_prefix"),
        "inherit": ({"timing": {"arready": {"mode": "inherit", "cycles": 0}}}, "timing.arready"),
        "negative": ({"timing": {"arready": {"mode": "fixed", "cycles": -1}}}, "timing.arready"),
        "range": ({"timing": {"rvalid": {"mode": "uniform", "min_cycles": 10, "max_cycles": 5}}}, "timing.rvalid"),
    }
    with tempfile.TemporaryDirectory(prefix="svt-axi-generation-") as directory:
        work = Path(directory)
        dual = work / "dual.json"
        dual.write_text(json.dumps({
            "class_prefix": "custom_",
            "timing": {"arready": {"mode": "uniform", "min_cycles": 2, "max_cycles": 432},
                       "rvalid": {"mode": "fixed", "cycles": 0}},
        }), encoding="utf-8")
        for name, config, prefix, bounds in (
            ("inherit", ROOT / FAMILY / "example.yaml", "axi_vip_", (-1, -1, -1, -1)),
            ("fixed_400", ROOT / FAMILY / "example_arready_400.yaml", "axi_vip_", (400, 400, -1, -1)),
            ("independent", dual, "custom_", (2, 432, 0, 0)),
        ):
            output = work / name
            result = render(executable, config, output)
            if result.returncode:
                raise ValueError((result.stdout + result.stderr).decode(errors="replace"))
            profiles[name] = check_outputs(output, prefix, bounds)
        for name, (data, diagnostic) in rejected.items():
            config = work / f"invalid-{name}.json"
            output = work / f"invalid-{name}"
            config.write_text(json.dumps(data), encoding="utf-8")
            result = render(executable, config, output)
            log = (result.stdout + result.stderr).decode(errors="replace")
            if not result.returncode or "ValidationError" not in log or diagnostic not in log or any(output.rglob("*")):
                raise ValueError(f"{name}: expected rejection before generation: {log}")
        simulator = os.environ.get("SVT_AXI_VERILATOR")
        if simulator:
            check_transactions(simulator, work / "fixed_400", work)
    print(json.dumps({"passed": True, "family": FAMILY, "profiles": profiles, "rejected_controls": len(rejected),
                      "transaction_probe": bool(simulator)}))


if __name__ == "__main__":
    main()
