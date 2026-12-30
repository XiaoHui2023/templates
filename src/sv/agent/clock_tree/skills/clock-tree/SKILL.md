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

## Configuring stopped clocks

- In `configurations.<suffix>`, set `enabled: 0` on a `clk` or `clock` endpoint to require no transitions. Keep its target `freq` if another configuration will enable it. `freq: 0` alone does not disable an endpoint.
- An endpoint only observes its input. Stop the signal through its actual upstream control, such as `open: 0` on a gate or `enabled: 0` on a PLL. A disabled endpoint connected to a still-active source can make the constraints unsatisfiable. For `source`, `source_pad`, or `pad_source`, use `freq: 0` to model an absent input and stop the external stimulus separately.
- Do not use `exclude: true` to model a stopped clock: it removes the node from the generated topology instead of checking that its signal stays inactive.

## Choosing configuration fields

- Leave `expected_activity` unset for normal use. It changes how [route checking](../../sequence/operation/route_check/README.md) observes or probes a connection; it does not stop hardware or change the activity assertion in measurement. Use the plugin's default inference rather than adding another user-facing activity flag.
- Prefer one field per control: use `open: 0` or `open: 1` rather than combining the gate's `fix_open` and `fix_close` flags. Start mux selection from the actual `source` keys; use `max_sel` only for an additional restriction that cannot be expressed by the wiring. Do not mix a fixed target with an `unfix_*` flag unless the solver is intentionally allowed to override that target.
