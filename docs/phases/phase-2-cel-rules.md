# Phase 2: the CEL rules pipeline run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-b52q`, spec 002, `specs/002-cel-rules-pipeline/quickstart.md`). Written 2026-12-20 against `main` at `1d173eb6f`, on the branch `impl/bhn-b52q`, which adds only the smoke tool, its test and this page. The run used a temporary copy of the test project's `hw/` record. Its original was only read: the metadata digest of its 8,294 files (path, size, mtime) is the same before and after every run. This page gives counts, codes, digests, times and exit codes. It holds no record content: no file name, value or line from the record (constitution X). The phase stops here for the owner's approval.

## Verdict

- **The pipeline behaves on the real record copy.** `just cel-smoke` exits 0. benchhand's four lists load by their shipped bundles with no compile and nothing written. The project's list compiles once into `.benchhand/rules/`, and a second load is a cache hit with no compile.
- **`design/` is byte-identical** after the loads, the compile and the evaluations: one SHA-256 over every file's path and bytes, before and after.
- **Every list evaluates on activations built from the real record**, once it is migrated: 121 evaluations, no failure and no unknown result. The example record `lamp-arm` gives the same with 97 evaluations. This proves the pipeline end to end.
- **Times are within plan.md's estimates:** the ten scope environments build in 80 ms (estimate under 200 ms), and one project compile takes 575 ms with the tool's start (estimate under 1 s).
- **Every size and depth is far inside FR-048's bounds.** The closest is the dispatch bundle's compiled expression tree, at 24 levels against the parser's 32 (G4).
- **The real record still doesn't migrate unaided** (G1). Its migrated copy reads and validates for the activation builders, so the evaluations ran on it.

## What the run used

- **The copy.** `hw/` without `versions/`, `checks/`, `releases/` and `.cad/`, copied to `<dir>/project/design/`, the layout spec 001's loader reads: 1,298 files. The smoke then wrote one project list, `design/rules/fidelity.celpolicy`: one conditional rule and its no-match value, in the shipped lists' format.
- **The migrated copies.** For the activations, the smoke copies the record again without `motion/` as well, because the validation copy's 512 MiB bound refuses `motion/` (`record/migrate/inventory.py`, `MAX_COPY_BYTES`). It runs `migrate()`'s dry run, writes the dry run's changes over a copy of the files it left alone, and reads the result with `read_evaluation_record`. That is the rule `packages/benchhand-core/tests/record_support.py` follows, and the rule a future apply follows. The example record `reference/examples/lamp-arm/hw` goes through the same steps.
- **The loader and the tool.** benchhand's lists load through `cel.rule_lists.load_rule_lists` with origin `benchhand`. The project list loads through spec 001's `flow.project_lists.load_project_rule_lists`, with a flow `rules` table that names that one list. The compile tool is the one `just cel-tool` builds, selected with `BENCHHAND_CELCHECK`. A counting wrapper around `cel.compile.compile_rule_list` records each compile, its time and the output of each tool run.
- **The smoke tool.** `tools/cel_smoke/`, run as `just cel-smoke <dir>`, which builds the tool into `<dir>/celcheck/`. It follows the layout of `tools/jobs_smoke`. It isn't installed or packaged, and `tests/test_cel_smoke.py` runs it on a synthetic record under `tmp_path`.

## Commands and results

| # | Command (paths shortened) | Exit | Result |
|---|---|---|---|
| 1 | `find hw -type f -print0 \| xargs -0 stat -f '%N %z %m' \| shasum -a 256` on the original, before | 0 | 8,294 files, digest `99e3ae79a61d…` |
| 2 | `mise x -- just cel-smoke <mktemp -d>` | 0 | every step as expected (next section), 14.1 s wall time |
| 3 | The digest of command 1 again, after | 0 | identical |
| 4 | `mise x -- just cel-conformance` | 0 | Go `TestConformance` ok in 4.9 s; `test_conformance.py` 14 passed in 144 s |
| 5 | `uv run pytest -q -n 4 packages/benchhand-core/tests/cel tests/test_cel_smoke.py` | 1 | 595 passed, 5 failed, all in `cel/test_rule_lists.py` (G3) |
| 6 | `uv run pytest -q tests/test_cel_smoke.py` | 0 | 5 passed |
| 7 | Command 6 with the cache-hit check and the byte-identity check of `cel_smoke/run.py` disabled (`if False:`), then restored | 1 | the two tests of those checks fail, as intended |
| 8 | `uv run ruff check tools/cel_smoke tests/test_cel_smoke.py`, `uv run pyright tools/cel_smoke` | 0 | clean |

Go is installed through mise, so no command was skipped. `just check` wasn't run (the merge queue runs it).

## What the smoke found

| Step | Outcome |
|---|---|
| Copy | 1,298 files under `design/`, and the project list |
| Environments | 10 scopes built on a fresh host |
| benchhand's lists | each of the 4: no finding, 0 compiles, 0 files written |
| Project list, first load | 1 compile, reason `missing`; a 1,450-byte bundle in `.benchhand/rules/` |
| The compile record | its SHA-256 matches the written bundle; the bundle has no `mac` field |
| Project list, second load | 0 compiles, the bundle's bytes unchanged, no finding |
| `design/` SHA-256 | `fc49ffa2…` before and after |

The evaluations, as counts:

| Record | Migration | Read | checks_by_iteration | dispatch | fidelity | rigor | project fidelity |
|---|---|---|---|---|---|---|---|
| test project copy | `refused`, 68 changes, 7 refusals (G1) | ok, 0 findings | 6 of 6 give a check list | 112 of 112 give a handler | 1 value in the domain | 1, no message | 1 value in the domain, the same as the shipped list's |
| `lamp-arm` | `ready`, 10 changes | ok, 0 findings | 6 of 6 | 88 of 88 give a handler | 1 | 1, no message | 1 |

No evaluation failed, gave `cel.eval.unknown` or was refused as an activation. Each activation's source:

- **From the record, through the engine's own builders:** `stage` (the record's `flow.stage`), `record` (`flow.activation.record_facts` with `NoLateFacts`), the `policy.rigor` of `design/policy.yaml` (`standard` when there is none), `gates` (each gate the shipped flow declares, approved when `flow.item_states.human_approvals` names it), and dispatch's `obligation` (`record.evidence.obligations.required_checks`) with the `operation` kind its subject's route names.
- **From the shipped flow:** `stage_order`, and the six iterations the checks_by_iteration list names.
- **Fixed, because no Phase 2 producer gives them:** checks_by_iteration's `version` (no independent joint, no commit), `unit` (no moving pair changed) and `stale` (none).
- **Left out of dispatch:** obligations of families the prototype's dispatcher doesn't own, and `physically_validated` ones, as `test_shipped_rule_lists.py` ports the dispatcher. With the `physically_validated` ones included, the real record gave 7 `cel.dispatch.unknown` and `lamp-arm` 2, all of them trial obligations.

The fallback of the lead's ruling, activations read from the raw YAML, wasn't needed: the migrated copy reads.

## Times against plan.md's estimates

Measured on this Mac in the run of command 2. plan.md's "Performance Goals" are estimates, marked untested.

| What | Measured | plan.md estimate |
|---|---|---|
| Building the environments of the ten scopes | 80.0 ms in all; the slowest, `flow.edge`, 66.7 ms | under 200 ms |
| Judging a bundle (read, judge, deserialize), each shipped list | 1.6 to 5.6 ms | one SHA-256 of the list and of each payload |
| One project compile, the tool's version query and start included | 574.9 ms | under 1 s |
| The project's first load, with its compile | 578.7 ms | |
| The project's second load, a cache hit | 1.4 ms | |
| Evaluating every list: the real record, `lamp-arm` | 33.3 ms, 8.2 ms | |

Across three runs on the real copy, the environments took 59 to 80 ms and the compile 441 to 575 ms.

## Sizes and depths against FR-048's bounds

| Bound | Largest measured | Where | Bound value |
|---|---|---|---|
| Rule-list source | 7,604 bytes | `dispatch.celpolicy` | 4 MiB (4,194,304) |
| Bundle | 52,382 bytes | `dispatch.celbundle.json` | 4 MiB |
| Manifest | 2,182 bytes | `flow.gate.profile.json` | 4 MiB |
| Descriptor set | 6,445 bytes | `flow.gate.binpb` | 4 MiB |
| JSON nesting depth, every bundle and manifest | 3 | `rule_list.rigor.profile.json` | 64 |
| Expression depth, the compiled tree of every payload | 24 | `dispatch.celbundle.json` | 32 |
| Compile tool output | 69 bytes | the project compile | 1 MiB (1,048,576) |

The expression depth is measured on the compiled `cel.expr.Expr` tree, with the root as 1, because the host reads only compiled payloads. The bound of 32 is the cel-expr-python parser's limit on a source expression (G4).

## Findings

| # | Where | Finding |
|---|---|---|
| G1 | `record/migrate/` | The dry run of the real record still refuses: 2 `migrate.*` refusals (`place_interface_end`, `sub_build_joint_end`) and 5 validation errors (3 `assembly.place_unretained`, 1 `assembly.place_interface_end`, 1 `assembly.sub_build_joint_end`). These are the spec 006 hand edits that `phase-2-decisions-approvals.md` (G2) and the spec 005 gate (#738, G1) report. The migrated copy still reads for the activation builders, so this is reported, not a smoke failure. |
| G2 | the bead's text | The bead asks for the project bundle "with its MAC". ADR-0026 dropped bundle MACs and the per-user key (`cel/bundle.py:29`), so the smoke checks instead that the compile record's SHA-256 matches the written bundle, and that the bundle has no `mac` field. The bead's text is stale. |
| G3 | `packages/benchhand-core/tests/cel/test_rule_lists.py` | On this Mac 5 tests fail: `TestCompile::test_compile_atomic_publish[True]` and `[False]`, `TestCompileBounds::test_tool_bounds[timeout-…]`, `TestCompileLaunch::test_tool_launch` and `TestCompileBounds::test_a_tool_that_finishes_just_past_the_deadline_is_refused`. Four expect `cel.compile.timeout` and get `infra.celcheck.version`. One compares a `/var/…` path with its `/private/var/…` form. This branch changes nothing under `packages/`, and `phase-2-decisions-approvals.md` (command 13) reports 5 failures in the same file on this Mac. Not fixed here: neither is a one-line bug on the record copy. |
| G4 | `cel/limits.py`, `MAX_EXPRESSION_DEPTH` | The dispatch list compiles to a tree 24 levels deep, because its match chain folds into nested conditionals. The host deserializes a payload and doesn't parse its source, so the bound of 32 doesn't apply to the tree, but a longer list nests deeper. Whether cel-go's checker limits the depth of a compiled tree is untested. |
| G5 | `STUB(bhn-6dy)` and `STUB(bhn-jyf5)` markers | Both beads' work has merged: #517 (benchhand's four rule lists and their bundles, `bhn-6dy`) and #498 (the host's rule-list load and evaluation, `bhn-jyf5`). 15 `STUB(bhn-6dy)` markers and 1 `STUB(bhn-jyf5)` marker remain, and some describe work that is done, such as "spec 002's B8 writes these four lists and their bundles" (`flow/data/flow.yaml:307`). |
| G6 | `flow/cel.py:71` (`STUB(bhn-fl87)`) | The smoke stops at the verified lists. It doesn't pass them to `load_flow`, because spec 002's `FlowCel` adapter isn't built and the only `FlowCel` is the test suite's stand-in. |

## Stub beads of spec 002

`git grep -n 'STUB(bhn-' -- packages tools tests` on `1d173eb6f` finds 160 markers. These name spec 002 work. No `bd` ran, so the state of each bead comes from the merged commits that name it.

| Bead | Markers | Where | State |
|---|---|---|---|
| `bhn-fl87` | 5 | `flow/cel.py:71`, `flow/loader.py:156`, `tools/flow_migrate.py:87`, `tests/flow/test_loader.py:213`, `tests/test_core_wheel.py:81` | No merged commit names it. Spec 002's `FlowCel` adapter, so open as far as this checkout shows (G6). |
| `bhn-6dy` | 15 | `flow/data/flow.yaml:307`, `hybrid.yaml:303`, `hybrid-2.yaml:321`, `flow/expected.py:54`, and 11 in `tests/flow/`, `tests/guide/` and `tests/test_core_wheel.py` | Its work merged in #517. The markers remain (G5). |
| `bhn-jyf5` | 1 | `flow/merge.py:72` | Its work merged in #498. The marker remains (G5). |

No marker names a Phase 2 swap bead of spec 002. `git grep -n 'STUB(<bead>' -- packages tools tests` finds nothing for each of `bhn-2mqq`, `bhn-efb0`, `bhn-uhkx`, `bhn-w1cf`, `bhn-wht9`, `bhn-mol-s83.3` and `bhn-4lww`, nor for the open Phase 3 swap `bhn-mol-s83.4`. The `cel/` package holds no stub marker.

## Quickstart scenarios

| Scenario | Covered here |
|---|---|
| 6. The host refuses a provider's stale bundle, and compiles a project's own list | The project half on the real record copy: one compile into `.benchhand/rules/`, `design/` byte-identical, a second load with no compile. The stale and corrupt cases ran in the suite (command 5). |
| 7. A rule that can't decide never passes | Not on the record: no evaluation gave `cel.eval.unknown`. The suite covers it. |
| 8. The shipped lists give the prototype's values | Each shipped list loads by its bundle alone and evaluates on record-built activations. `just cel-bundles-check` wasn't run. |
| 9. Both engines agree | Command 4. |
| 1 to 5, 10 | Not run for this page. The merge queue runs `just check`. |

## Not covered

- One run of each kind on one copy of one record, and the example record.
- The checks_by_iteration activation holds fixed facts for `version`, `unit` and `stale`, so its result shows that the list evaluates, not which checks a real iteration runs.
- `load_flow` with the verified lists (G6), a policy provider's list and its stale-bundle refusal on a real provider.
- `just check`.

## Checklist for the lead

- [ ] The original test project is unchanged (commands 1 and 3).
- [ ] Confirm the state of `bhn-fl87`, `bhn-6dy` and `bhn-jyf5` with `bd`, and decide whether the `bhn-6dy` and `bhn-jyf5` markers are removed or moved to an open bead (G5).
- [ ] Correct the bead's MAC wording, or confirm that the SHA-256 check stands in for it (G2).
- [ ] File or confirm a bead for the 5 macOS failures in `test_rule_lists.py` (G3).
- [ ] Decide whether the compiled expression depth needs its own bound or a test (G4).
- [ ] Run `just check` on the PR for this page.
- [ ] The owner approves this phase, or names the changes. Nothing of phase 3 is merged or ticked before that.
