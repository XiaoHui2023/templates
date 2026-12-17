# Template Independence

Shared templates implement an interface, hardware variant, or capability. Consumer names, local paths, node aliases, register addresses and signal bindings for a particular design belong in consumer input. A hardware plugin may define the register roles and encoding rules of its IP; it must not select behavior by consumer identity.

| Owner | Responsibility |
| --- | --- |
| Input or adapter | Map consumer names, paths and addresses to the public schema. |
| Model or plugin | Validate declared fields, normalize topology and calculate derived values. |
| Jinja | Emit code and documentation from declared settings and derived values. |
| Checker | Run the regular generator and inspect its output. Do not feed expected output back to production code. |

Fix a rule at its owner. For graph plugins, run edits before checking final references and cycles. Do not repair malformed inputs independently in each template. Keep compatibility only where the public schema defines it or an explicit adapter converts an older schema.

## Source Gate

`check_source_submission.py` runs `check_template_independence.py`. Staged checks read the Git index. Use `python tools/check_template_independence.py --all` for a repository audit. The Python used by the checker must have Jinja2 3.1 installed.

The guard rejects direct consumer-name branches against fixed names, machine-local paths, absolute or parent-relative Jinja imports, and known test-runner identifiers in production sources. A consumer name used as output data, a capability check, or a generic register encoding is not a violation. Tests may exercise the normal entry with synthetic consumers.

The guard does not infer who owns an arbitrary name or number, trace indirect branches, or prove runtime correctness. Review new defaults, maps and compatibility branches against the ownership table. For behavior changes, run the public renderer on two different inputs and compare each relevant artifact. Include a true failure case and an unchanged example; a source scan cannot replace either.
