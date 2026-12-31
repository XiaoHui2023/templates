---
name: clock-tree
description: Maintain the clock_tree generator, including node ownership, scenario schemas, SystemVerilog assembly, and focused generation checks.
---

# Maintain clock_tree

- Read [input configuration](../../configuration.md) for the public schema and [architecture](../../architecture.md) for the generation path.
- Keep exact same-name plugin registration. `nodes` owns topology, RTL paths, RAL bindings, PLL model, and physical output grouping. Scenario values in `nodes` are ignored. Validate every `configurations` entry against its node plugin; never turn an unknown field into an SV assignment.
- Resolve output names and RAL ownership from the topology. A shared register binding does not imply one output frequency. Keep plugin-derived assignments, including explicit fixed control, when changing the generation path.
- Declare every emitted register role via [the plugin contract](../../node/hooks.md#寄存器角色). Only steady writes contribute an encoded value, with a pre-solve guard when a mode bypasses the field. Never dispatch shared constraints by `kind` or treat equality as write deduplication.
- Every writable role needs an explicit execution policy in the [plugin contract](../../node/hooks.md#寄存器角色). New public kinds must have a fixture in the register-policy generation check; inheriting an implementation is allowed. Do not admit an extra writer to an owner-controlled field.
- Keep logical completion and independent input dependencies when using the [shared configuration planner](../../node/base/config/README.md#共享寄存器). Remove a cascaded write-before-input dependency only when both peers explicitly support the same physical activation.
- For guarded shared writes, check active and bypassed peers, one physical write after every prerequisite, independent completion, and rejection before writes. Do not combine readback-based no-op with a writer that can change the same field during a temporary lease; use the plugin contract's merge group.
- Use either `reg` or `regs.reg` for the default register role. If both are present, reject different physical bindings before applying any valid per-output override.
- Use the effective per-output SV write sets to handle omitted values between scenarios. Reuse plugin defaults; do not reset resolved values, applied hardware state, or RAL bindings in a configuration function.
- Add generated sources to both filelists after their dependencies. Run `python -B tools/check_clock_tree_generation.py --basic` from the templates root; run `python -B src/sv/agent/clock_tree/tools/check_plugin_ownership.py` when changing plugin ownership or template dispatch.

## Configuring stopped clocks

- In `configurations.<suffix>`, set `enabled: 0` on a `clk` or `clock` endpoint to require no transitions. Keep its target `freq` if another configuration will enable it. `freq: 0` alone does not disable an endpoint.
- An endpoint only observes its input. Stop the signal through its actual upstream control, such as `open: 0` on a gate or `enabled: 0` on a PLL. A disabled endpoint connected to a still-active source can make the constraints unsatisfiable. For `source`, `source_pad`, or `pad_source`, use `freq: 0` to model an absent input and stop the external stimulus separately.
- Do not use `exclude: true` to model a stopped clock: it removes the node from the generated topology instead of checking that its signal stays inactive.
- Do not use a node-level `low_power` field in YAML. `tree.low_power()` is an SV solver preference, not a hardware target. A profile suffix named `low_power` is only a name. Keep `stable: true` on required running paths that flip tests must not disturb.

## Choosing configuration fields

- Do not expose `expected_activity` in YAML. [Route checking](../../sequence/operation/route_check/README.md) chooses how to observe or probe a connection based on plugin behavior and applied state. A scenario that requires an inactive clock must express that requirement on the hardware path, not override the route check.
- YAML specifies control targets, not solver flags: use `open` and `inverted` rather than `fix_*`, and omit a programmable target rather than passing `unfix_*`. Mux selection uses actual `source` keys and plugin limits; do not add a separate `max_sel` bound.
- Do not add per-node `check_duty` to YAML. The output plugin decides whether the waveform supports ordinary duty measurement; a clock endpoint follows its selected upstream. Keep the measurement-request switch for disabling the check across one test.
- `check_measure()` and `test_measure()` always check activity for selected observable nodes. Pass `check_freq` and `check_duty` by name: the removed `check_observation` argument can silently shift old positional calls. Use `config_reg()` to configure without measuring.
