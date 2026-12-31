# Clock-tree checks

For routine template changes, run `python -B tools/check_clock_tree_generation.py --basic`.
It generates default and project-overridden output ports, elaborates each complete `all.f`
with a small harness, and checks that representative invalid output declarations are rejected.
It does not run UVM simulation, configure physical hardware, or require Docker.

Install `pyslang` (verified with 12.3.0) and set `CLOCK_TREE_UVM_SRC` to a compatible UVM
source directory. The ignored `.codex/toolchain.local.json` accepts `clock_tree_uvm_src`
and, for a separate `pyslang` installation, `clock_tree_pyslang_path`. The latter can also
be set with `CLOCK_TREE_PYSLANG_PATH`. Missing toolchain components fail the basic check.

For a local pre-commit hook, add `--staged` to run the same check only when relevant
clock-tree sources are staged. It requires the corresponding working sources to match the index.
The command without `--basic` remains the broader generation regression for intentional
changes to graph validation, controls, and plugin semantics. Run behavioral route or UVM
fixtures only when that behavior is under test; they are not prerequisites for routine
template commits.

For shared-selector changes, set `CLOCK_TREE_SHARED_WRITE_PROBE_OUTPUT` to a new directory
and run the broad check (without `--basic`). Simulate `clock_tree_shared_write_probe`
with UVM, the exported `fixture_ral.sv` and `config.f`, and
[`clock_tree_shared_write_probe.sv`](clock_tree_shared_write_probe.sv). The probe drives
resolved selector values directly; the generation check verifies the guarded constraint.
