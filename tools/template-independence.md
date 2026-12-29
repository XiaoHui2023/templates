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

## Source Tree Cleanup

Keep `src/` for template inputs, tracked examples and required compatibility
entries. Write new renders and test output outside the source tree, in a
temporary directory or the ignored `.agent-tmp/` directory. Keep investigation
worktrees and recovery archives outside `src/`. An ignore rule keeps a file out
of ordinary staging; it does not make a scratch file a template input.

Before committing, run `python tools/check_template_residue.py --workspace`.
Move known generated residue out of `src/`; inspect unexpected paths before
removing anything. The submission and publication checks reject indexed backup,
cache and render paths even if someone force-adds them. They do not delete files.
Run `python tools/check_template_residue.py --self-test` for the Git-backed
positive and negative checks.

After publishing, run `python tools/check_source_submission.py --verify-publication`
from the published checkout and confirm that the normal development checkout is
clean and up to date. If a separate checkout contains older edits, compare
them with the published tree before preserving or removing them. Never stage
unrelated edits to make a checkout look clean.

Keep one owner for each rule. Remove obsolete entries only after checking the
public input, direct-use filelist and generated outputs. If a compatibility
entry must remain, document its consumer and test that it still agrees with the
generated interface; similar filenames alone are not evidence of duplication.
