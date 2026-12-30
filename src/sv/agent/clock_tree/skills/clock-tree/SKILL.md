---
name: clock-tree
description: Maintain the clock_tree generator, including node ownership, scenario schemas, SystemVerilog assembly, and focused generation checks.
---

# Maintain clock_tree

- Read [input configuration](../../configuration.md) for the public schema and [architecture](../../architecture.md) for the generation path.
- Keep exact same-name plugin registration. `nodes` owns topology, RTL paths, RAL bindings, PLL model, and physical output grouping. Scenario values in `nodes` are ignored. Validate every `configurations` entry against its node plugin; never turn an unknown field into an SV assignment.
- Resolve output names and RAL ownership from the topology. A shared register binding does not imply one output frequency. Keep plugin-derived assignments, including explicit fixed control, when changing the generation path.
- Use the effective per-output SV write sets to handle omitted values between scenarios. Reuse plugin defaults; do not reset resolved values, applied hardware state, or RAL bindings in a configuration function.
- Add generated sources to both filelists after their dependencies. Run `python -B tools/check_clock_tree_generation.py --basic` from the templates root; run `python -B src/sv/agent/clock_tree/tools/check_plugin_ownership.py` when changing plugin ownership or template dispatch.
