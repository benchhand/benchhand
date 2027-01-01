# Release-readiness gate

`tools/release/release_gate/` checks that a tag may be cut, and prints one row of evidence per item. It reads `tools/release/release-gate.toml`, uses the standard library only, and runs from any directory.

```sh
task release-gate -- rc/v0.3.0-rc.1   # the candidate's own items, before the tag is pushed
task release-gate -- rc/v0.3.0-rc.12 --full   # every covered candidate's acceptance and owner scenario
task release-gate-ci               # the command items, as CI runs them; the tag is optional
PYTHONPATH=tools/release uv run python -m release_gate gate --json --commands-only --tag v0.3.0
```

| Exit | Meaning |
| --- | --- |
| 0 | Every item passed. |
| 1 | At least one item failed. |
| 2 | An item could not run: a program such as `uv`, `bd` or `gh` is missing, the tracker output is empty or malformed, the repository's rulesets can't be read, or a command reports that this runner can't observe what it checks. This is never a pass. |

A failed item and an item that could not run together exit 1.

`task release-gate` is the lead's local milestone gate before a cut. It is not a workflow step: the release workflows run no tests. CI and the merge queue test every commit, and a tag run checks that the tagged commit passed the merge queue ([candidates](candidates.md)).

Each command item and owner scenario that ran writes its whole stdout and stderr, with its argv and exit code, to `<run folder>/<item id>.log`. The run folder is new for each run, under `TMPDIR`, and the row's evidence ends with `log <path>`. The row itself still shows only the exit code and the last three lines of output. A log that can't be written is named in the row as `log not written: <error>`, and the item's status stands.

## What a run executes

A candidate tag runs the candidate's own items and the quick checks. A stable tag, or `--full`, runs everything the tag covers. The plan (`plan_gate` in `gate.py`) is one list of command and scenario ids that the run and the tests share.

| Run | Acceptance | Owner scenarios | Quick checks |
| --- | --- | --- | --- |
| `rc/vX.Y.Z-rc.N` | Only candidate N's `acceptance`. | Only candidate N's `owner_scenario`. | The fixed quick commands, whatever a candidate names as its acceptance (`acceptance-eval-smoke`, and `inventory-check` once the tag covers rc.10), the trusted pins, the candidate item, the tracker, the sign-offs and the tag ruleset. |
| `vX.Y.Z` or `--full` | Every covered candidate's. | Every covered candidate's. | The same. |
| No tag (CI's `release-gate-ci`, `--commands-only`) | Every candidate's, as `CANDIDATE_COMMANDS` allows. | None. | `acceptance-eval-smoke` only; `inventory-check` waits for rc.10's tag. CI runs the trusted pins and the candidate item, and no tracker, sign-off or tag ruleset check. |

`--full` on a candidate tag runs the acceptance and owner scenarios of candidates 1 to N. The stable `v*` tag needs no flag, since it covers every candidate. `--full` selects scenarios, so it conflicts with `--commands-only`, which runs none: the gate exits 2 and runs nothing.

The owner's reasons, decided 2027-01-01 (bead bhn-7kwqr):

- CI tests every commit: the unit, integration and wheel tests run on every pull request and in the merge queue, so they carry regressions in a released milestone.
- A released milestone isn't re-gated: once a candidate is released, its acceptance and owner scenario don't run again until the full gate, once, before 0.3.0 stable. There is no nightly run.
- What a candidate gate adds over CI is its own milestone on the owner's private record. rc.11's gate used to rerun gate-m3 (94 minutes on a loaded machine), gate-m4 and gate-m5, and the acceptances of rc.1 to rc.11, about 2.5 hours.

The gate checks stable tags as well as candidates. Run it on the candidate's commit before the `vX.Y.Z` tag is pushed ([candidates](candidates.md#stable-releases)).

## Items

| Item | Mode | How it is checked |
| --- | --- | --- |
| Every pinned command is configured as trusted | Both | Each `[[command]]` in `release-gate.toml` equals its argv in `TRUSTED_COMMANDS` in `gate.py`, each `[[scenario]]` its argv in `TRUSTED_SCENARIOS`, and nothing else is listed. See [Pinned commands](#pinned-commands). |
| The tag's candidate is configured | Both | See [The tag of a run](#the-tag-of-a-run). |
| Each pinned command of the plan | Both | It runs from the repository root and passes on exit 0. A missing program makes it incomplete. So does exit 77 (`UNKNOWN_EXIT`) with a `release-gate unknown: <code>: <detail>` line whose code is one of `UNKNOWN_REASONS` in `gate.py`; exit 77 without one fails. |
| All rc.N beads closed but the cut bead | Full, on `rc/vX.Y.Z-rc.N` | No bead labelled `release:X.Y.Z` and `rc.N` is open, except the candidate's `cut` bead and the ids in `[beads] allowed_open`. |
| All `release:X.Y.Z` beads closed | Full, on `vX.Y.Z` | No bead labelled `release:X.Y.Z` is open, except the ids in `allowed_open`. |
| No open stub bead in the release | Full | On a stable tag, no open bead carries both `stub` and `release:X.Y.Z`. On a candidate the row lists them and passes. |
| The owner signed off an earlier candidate | Full | One row per candidate before this one, or per candidate before a stable tag. See [Recorded sign-offs](#recorded-sign-offs). |
| Release tags can't be moved or deleted (tag ruleset) | Full | See [The tag ruleset](#the-tag-ruleset). |
| Each owner scenario of the plan | Full | The `owner_scenario` of the candidate the tag names (of every covered candidate on a stable tag or with `--full`) runs like a command item. It needs the owner's private record, which only the lead's machine holds, so CI never runs it. See [Owner scenarios](#owner-scenarios). |

The tracker items run one query, `bd list --all --label release:X.Y.Z --json --limit 0`. `--all` lists every status, so a bead that the default filter of `bd list` hides still counts. The output must be a JSON array of objects that each carry a non-empty `id`, a `status` and a `labels` list of non-empty strings. Anything else makes the item incomplete: a label that isn't a string would never match `release:X.Y.Z`, and the open bead it belongs to would drop out unseen. The gate then keeps only the records that carry the label and whose status isn't `closed`.

### The tag ruleset

The release workflows check that the tag still points at the commit they validated just before they publish a release ([candidates](candidates.md#prerequisites)). That check and the publication are two API calls, and only a ruleset nobody can get around keeps the tag there in between. So publication needs one. `release.yml` runs this item (`python -m release_gate check-rulesets`) right before it publishes a release of either kind, and stops on any exit but 0. It runs in a step of its own with the job's `GITHUB_TOKEN`: reading a ruleset needs only the Metadata read permission, which every `GITHUB_TOKEN` has, and no secret. The gate reads the rulesets of the repository that `release.toml` names: `gh api repos/OWNER/NAME/rulesets?includes_parents=true&targets=tag`, then each tag ruleset in full (`/rulesets/{id}`), because the list leaves out the conditions and the bypass actors.

- It passes when at least one tag ruleset has the known-safe shape:
  - enforcement `active`;
  - an include list that holds both `refs/tags/rc/v*` and `refs/tags/v*`, or `~ALL`;
  - an empty exclude list, and an empty `bypass_actors` when the API returns it;
  - rules that include both `update` and `deletion`.

  The repository's ruleset `release-tags` (id 28763779) has this shape.
- Nothing else passes, however close it comes. These fail (exit 1), and the evidence names what each tag ruleset lacks: an exclusion of any kind, a bypass actor in any mode in a returned `bypass_actors`, a missing rule, or `evaluate` or `disabled` enforcement. So do an include such as `refs/tags/**` that covers the patterns without naming them, and two rulesets that hold one rule each.
- It is incomplete (exit 2) when `gh` is missing or fails, an answer isn't what the API returns, or a tag ruleset's detail lacks a field the check needs.
- CI does not verify bypass actors; the repository admin keeps the `release-tags` ruleset's bypass list empty (owner decision 2026-12-04). The API returns `bypass_actors` only to a token that can administer the ruleset, and `GITHUB_TOKEN` can't. A missing `bypass_actors` is therefore no error; the evidence of a pass then says the bypass actors were not checked, never that the list is empty.

## Command items in CI

`--commands-only` runs the first three rows and skips the tracker, the sign-offs and the tag ruleset, which need the bead database, the owner's evidence file and a maintainer's `gh` login. `.github/workflows/release-gate.yml` runs this mode in the job "Release gate (command items)":

- It runs on `ubuntu-latest` with `contents: read`, no secrets, no environment and no cache.
- It installs the Go that `mise.toml` pins (`jdx/mise-action`, locked, no cache), because `acceptance-eval-smoke` builds `tools/celcheck`. A runner without that Go makes the fuzz replay fail and the `rules compile` CLI tests error, and `--refuse-skips` forbids skipping them.
- A pull request that changes the workflow, `tools/release/**`, `tests/test_release_*.py` or `tests/test_acceptance_*.py` runs it, with no tag, so a change to the gate is tested before it merges.
- No release workflow calls it, and `release.yml` runs no tests. Its `validate` job runs only the two items that run no command (the trusted commands, and the tag's candidate with its phase summary and acceptance command) as `python -m release_gate check-config <tag>`, which exits 1 on any result but a pass.

## Pinned commands

A retired item (`RETIRED_COMMANDS`) runs nothing: its entry holds `retired`, equal to the reason pinned in `gate.py`, and no `run`, and the gate reports its row as `retired`, which is neither a pass nor a failure. An entry with another reason, or with a `run` beside it, fails `commands-configured`. Each command item runs one trusted argv, and passes only when it exits 0 and pytest's summary shows a test that passed: an exit of 0 where every test skipped, or with no summary, is incomplete with `pytest.none_passed`. The `run` array of its entry in `release-gate.toml` must equal the argv in `TRUSTED_COMMANDS`, word for word. The gate runs a command only when its argv matches, so an edit to the TOML file alone can't swap in another program, a looser selection or a no-op. A command `CANDIDATE_COMMANDS` names runs only in a gate whose tag covers its candidate: `acceptance-rc10` fails on purpose until its candidate is ready, so a run without a tag, as a pull request's is, and an earlier candidate's gate leave it out.

| Item id | Command | What it runs |
| --- | --- | --- |
| `acceptance-rc1` | `uv run --locked pytest -m rc1 -p no:cacheprovider` | `tests/test_acceptance_rc1.py`, from installed wheels: `benchhand version` prints the wheel's version, and `benchhand config list` on a folder with `design/` exits 2 with `project.old_layout` and its fix, and writes nothing there. The migrate cases left with M5.7 slice (d) and the `validate()` case with slice (f2); the rc.1 tag tested them, and rc.5's acceptance opens the v8 reference record. |
| `acceptance-rc2` | retired, nothing runs | Retired in M5.7 slice (f2): design-v8.7 §13 retires `test_acceptance_rc2` before M5.7d/f, and the M5.6 journey replaces it (D15). The gate reports the row as `retired`, never as a pass. The rc.2 tag tested a `design/` copy of the reference lamp-arm record. |
| `acceptance-rc3` | `uv run --locked pytest -m rc3 -p no:cacheprovider` | `tests/test_acceptance_rc3.py`, from installed wheels, on a copy of the reference lamp-arm `hw/` record: a synthetic tool's call through the middleware chain gives an envelope and a stamp that pass their contracts, and one audit line that passes `tool/audit`. A job service process starts a short job and a long one through a synthetic tool and is killed with SIGKILL. A new service then reports the long job `interrupted` with the call that started it and serves the short job's kept result. |
| `acceptance-rc4` | retired, nothing runs | Retired in M5.7 slice (f2): the old layout's `record.validate`, profile tools and seal went with that layout (design-v8.7 §1, §13), and the M5.6 journey replaces it (D15, D16). The gate reports the row as `retired`, never as a pass. The rc.4 tag tested them on a `design/` copy of the reference lamp-arm record. Its negative cases are mapped in [Where rc.4's negative cases went](#where-rc4s-negative-cases-went). |
| `acceptance-rc5` | `uv run --locked pytest -m rc5 -p no:cacheprovider` | `tests/test_acceptance_rc5.py`, from installed wheels: a scripted stdio client starts the venv's `benchhand mcp` outside the checkout. `initialize` gives the bootstrap instructions and `tools/list` the v8 `mcp` view, generated from the installed registry, with the installed contracts' bundled schemas. On a copy of `lamp-fdm`, `project.open` is refused with `project.not_found` and its `init` action, `project.open` with `init` binds the session and writes the project id, `flow.guide` names `env.doctor` at the stage `ground`, `record.read` returns a part's `part.toml` as written and `env.doctor` reports. `record.write_decision`, a tool of the old layout, is an unknown tool and writes no `design/`. End of input exits 0, with nothing but replies on stdout. This is M1.7's smoke test; the M1 gate is the `gate-m1` scenario. |
| `acceptance-rc6` | `uv run --locked pytest -m rc6 -p no:cacheprovider` | `tests/test_acceptance_rc6.py`, from installed wheels, through tests/_rc_m2.py's flow over `benchhand mcp` on a copy of `lamp-fdm`. `machine.new` is refused with the missing fields, then creates the printer from their examples. `version.save` saves 0.1.0. `record.edit` changes LMP-0004's `knuckle_r` and `machine.edit` the printer's `hotend_max_c`, and `version.save` saves 0.1.1. `version.list` lists both. `version.diff` compares the two, and 0.1.1 with `@working` after an unsaved edit. `record.write_decision` writes a decision. `version.restore` to 0.1.0 keeps the unsaved edit and the decision under `.benchhand/recovered/`. A restore is killed with SIGKILL after it displaced the part. The next open warns `write.interrupted`, `flow.guide` names `write.replay` with `resume`, and a save is refused. The resume finishes at 0.1.1. A restore killed after the install is gone back on by `write.replay` with `abort`, which puts 0.1.1's bytes back, and a retry of its op_id is `restore.aborted`. Then `record.read` and `flow.guide`; end of input exits 0. This is M2.R's smoke test; the M2 gate is the `gate-m2` scenario. |
| `acceptance-rc9` | `uv run --locked pytest -m rc9 -p no:cacheprovider` | `tests/test_acceptance_rc9.py`, from the release tooling's wheels (`BENCHHAND_RC_DIST`, or a candidate stamped and built as release.yml's build job builds it) installed outside the checkout, through tests/_rc_m3.py's flow over `benchhand mcp` on a copy of `lamp-fdm-fea`, with `kernel-tools` on in the installed copy. `machine.new` creates the printer from the examples its refusal lists. A server started with `--project` saves 0.1.0 and runs `model.build` of it as a job to its end. The job directory's receipt and `checks.json` pass their contracts and agree with each other, the version and every output's bytes; `outputs_present` passes. Each FDM part's `fdm.print_readback` passes, or reads `readback.oracle_missing` without lib3mf. Each side of j-003 sweeps 45 deg, and the fixed joints are `not_applicable`. The base plate's `fea.strength` is never `pass`. Both `fea.*` results read `fea.solver_missing` without gmsh and ccx. 0.1.1, after a change to `spec.md` alone, reuses every keyed part from the part cache with 0.1.0's bytes; 0.1.2, after LMP-0004's `shade_wall` changes, builds LMP-0004 alone under a new key. `flow.guide` follows each build; end of input exits 0. This is M3.R's smoke test; the M3 gate is the `gate-m3` scenario. |
| `acceptance-rc10` | `uv run --locked pytest -m rc10 -p no:cacheprovider` | `tests/test_acceptance_rc10.py`, from the release tooling's wheels installed outside the checkout, over `benchhand mcp` on a copy of `lamp-fdm-sheets`: it saves and builds the reference's blocks verbatim, then with every item of `KNOWN_UNSUPPORTED` (tests/_rc_sheets.py) taken out, then once per entry with every other entry taken out. The verbatim sheets are refused only for listed items. With the list taken out, both sheets are drawn and paint every item left. Each entry's sheet is still refused for it, so no entry is stale; one refused only for what it requires is reported unassessed. Only a gate whose tag covers rc.10 runs it. The test fails while the list holds an entry, so rc.10 can't be cut before both sheets draw with no `drawing.unsupported` (bead bhn-hdcaj.36) |
| `acceptance-rc11` | `uv run --locked pytest -m rc11 -p no:cacheprovider --refuse-skips --expect-cases tools/release/acceptance-rc11-cases.txt` | `tests/test_acceptance_journey.py`, M5.6's journey from the release tooling's wheels installed outside the checkout: from an empty folder and a brief to the `sheet-bracket` and `lamp-fdm-full` releases, and to the `lamp-mixed` release, whose printed and sheet-metal parts are each checked by the rules and the machine of their own process, §10's recipient test on each zip with no benchhand, and a backup of each by §1's rule restored into a clean folder, where the installed `benchhand verify` passes, and fails the lamp's with its large files left out. A skipped case fails it, so the host needs a supported FreeCAD for the lamp's document and a Chrome for the viewer. So does a selection that isn't exactly the cases `tools/release/acceptance-rc11-cases.txt` lists, such as one that a `-k` or `--deselect` in `PYTEST_ADDOPTS` narrowed, and a listed case that didn't pass. Only a gate whose tag covers rc.11 runs it (`CANDIDATE_COMMANDS`), since it installs every wheel. |
| `acceptance-rc12` | `uv run --locked pytest -m rc12 -p no:cacheprovider` | `tests/test_acceptance_serve_mcp.py`, from installed wheels, over `benchhand mcp` on a copy of `lamp-fdm`: `serve.start` gives a loopback URL whose read API answers and whose `/` is the companion, a second start gives the same URL, `serve.status` and `serve.stop` report it, and `benchhand mcp --serve` ends its serve with the server (M6.1d, M6.2a). Only a gate whose tag covers rc.12 runs it (`CANDIDATE_COMMANDS`), since it installs every wheel |
| `acceptance-eval-smoke` | `uv run --locked pytest -m eval_smoke -p no:xdist -p no:randomly -p no:cacheprovider --refuse-skips` | The release eval's smoke (spec 017), for every candidate from rc.10 on: the simple suite (two stdio cases per tool, a result case per command, the catalogue agreement) and the fuzz corpus replay. A skipped test fails it. |
| `inventory-check` | `task inventory-check` | The behaviour inventory (constitution VIII, `docs/migration/behaviour-inventory/`): every test module in scope has one `port`, `retire` or `keep` row, and no row names a module that is gone. It lists each failing row with its module and exits 1; a table with no rows, or one that doesn't load, exits 2. It runs for a tag that covers rc.10 (the scope freeze, bead bhn-9yoet), not on pull requests. |

The sandboxed doctor check, `pytest -m doctor_sandbox` (`tests/test_release_doctor_sandbox.py`), is not a gate item and runs by hand until a runner has user namespaces and strace (bead bhn-goo6z).

### Where rc.4's negative cases went

The M5.6 journey that replaces `acceptance-rc4` runs a build, a compose and a verify that pass. It is no evidence for the cases that must fail, so each negative assertion of the retired `tests/test_acceptance_rc4.py` is mapped here to the v8 test that now covers it, or to why it no longer applies.

| rc.4 negative case | Disposition |
| --- | --- |
| A `product.yaml` that doesn't parse fails `record.validate` with `record.unreadable` | Covered on v8 files by the save checks: `test_a_file_that_breaks_its_contract_is_schema_fail_and_references_does_not_pass_over_it` (`packages/benchhand-core/tests/project/checks/test_save_checks.py`) and `test_an_assembly_that_does_not_parse_is_unknown` (`test_assembly_lint.py` there). `product.yaml` itself went with the old layout. |
| A joint whose child names no part of the record fails with `assembly.joint_reference` | Covered where a step joins through the joint: `test_a_unit_joined_through_a_joint_whose_child_names_no_occurrence_fails` and `..._whose_parent_names_no_occurrence_fails` (`packages/benchhand-core/tests/project/checks/test_assembly_order.py`) give `assembly.sub_build_joint_end`. An occurrence of an unknown part is `assembly.reference_unknown` (`test_an_occurrence_of_an_unknown_pn_or_in_an_unknown_subassembly_is_references_fail`, `test_save_checks.py`). Known gap: the v8 references check has no joint backstop, so a dangling joint that no step uses isn't named. |
| A step that puts the base ring into a part not yet in place fails with `assembly.into_absent` | Covered: the `receiving_part_later` mutant of `test_each_corpus_mutant_fails_its_result_where_its_twin_passes`, and `test_a_step_on_a_part_not_yet_in_place_fails_part_absent` (`test_assembly_order.py`). |
| `project.check_profile` fails with `profile.not_asked` before the profile is recorded | No longer applies: the profile tools and `design/product.yaml`'s profile went with the old layout (design-v8.7 §1), and no v8 tool asks or checks a profile. |
| A sealed file changed after the seal fails `version.verify` with `version.file_changed` | The seal went with the old layout. The v8 verify's tampering cases cover it on a saved version: `test_a_tampered_manifest_is_caught`, `test_a_tampered_machine_snapshot_is_caught`, `test_a_tampered_output_of_the_kept_build_is_caught` and `test_a_release_tag_on_a_foreign_build_is_caught` (`packages/benchhand-core/tests/release/test_version_verify_release.py`). |

### Owner scenarios

A `[[scenario]]` runs one trusted argv from `TRUSTED_SCENARIOS`, pinned like a command. Only a run with a tag and without `--commands-only` runs it, and only for the candidate the tag names, or every covered candidate on a stable tag or with `--full`, whose `owner_scenario` names it. Its test fails, and never skips, when the private record isn't named, so a tag can't pass the local gate without the real record.

| Scenario id | Command | What it runs |
| --- | --- | --- |
| `gate-m1` | `uv run --locked pytest -m m1_gate -p no:cacheprovider` | rc.5's M1 gate, `tests/test_gate_m1.py`, from installed wheels on a copy of the owner's private `gate-test` record, whose folder `BENCHHAND_GATE_TEST` names: the v8 tool list, `project.open` (with `init` when `project.not_found` names it), `flow.guide`, `record.read` of `benchhand.toml` and each part's `part.toml`, and `env.doctor`. Without `BENCHHAND_GATE_TEST` it fails as "not run". |
| `gate-m2` | `uv run --locked pytest -m m2_gate -p no:cacheprovider` | The M2 gate of rc.6, rc.7 and rc.8, `tests/test_gate_m2.py`, from installed wheels on a copy of the same `gate-test` record: rc.6's flow. The part field it changes is the first number of the first made part's `[parameters]`, else that part's `title`. Without `BENCHHAND_GATE_TEST` it fails as "not run". |
| `gate-m3` | `uv run --locked pytest -m m3_gate -p no:cacheprovider` | rc.9's M3 gate, `tests/test_gate_m3.py`, from the release tooling's wheels on a copy of the same `gate-test` record: rc.9's flow. The input it changes for the cache miss is the first number of the first made FDM part's `[parameters]`, else a `note` in that part's `[hints.fdm]`. The source folder's digests are the same after. Without `BENCHHAND_GATE_TEST` it fails as "not run". |
| `gate-m4` | `uv run --locked pytest -m m4_gate -p no:cacheprovider` | rc.10's M4 gate, `tests/test_gate_m4.py`, from the release tooling's wheels on a copy of the same `gate-test` record: M4's release flow (`tests/_rc_m4.py`). It saves and builds, prepares, approves with a reason the test states for each waiver, composes, verifies, and opens the zip as a recipient with no benchhand. A waivable pair with no stated reason fails it, and so does a stated reason no pair needs. The source folder's digests are the same after. Without `BENCHHAND_GATE_TEST` it fails as "not run". |
| `gate-m5` | `uv run --locked pytest -m m5_gate -p no:cacheprovider` | rc.11's M5 gate, `tests/test_gate_m5.py`: the owner's own run of M5.6's journey, from an empty folder and a brief through an agent host on installed wheels, ending in the `lamp-fdm-full` and `sheet-bracket` releases. The owner copies that repository by the backup rule and names the copy in `BENCHHAND_M5_OWNER_RUN`. From the release tooling's wheels, on a copy of it, each project's `benchhand verify` passes every check with its zip present, and the recipient test opens the zip verify names with no benchhand, with M4's checks: every PDF readable, the viewer opened offline, and the lamp's `assembly.html` holding its authored steps. The lamp's zip holds both reference sheets and `cad/lamp-fdm-full.FCStd`, the bracket's its flat pattern and bend table. The test prints each zip's sha256. The source folder's digests are the same after. Without `BENCHHAND_M5_OWNER_RUN` it fails as "not run". |
| `gate-m6` | `uv run --locked pytest -m m6_gate -p no:cacheprovider` | rc.12's M6 gate, `tests/test_gate_m6.py`, from the release tooling's wheels on a copy of the same `gate-test` record, extended by hand in M6.R with a `[drawing]` table, a `tool_access` step and a load case: M6's gate flow (`tests/_rc_m6.py`). It saves and builds two versions, starts `serve` and reads the companion and its read API, judges the build's sheet, tool reach and FEA picture and, from a build of the public `lamp-fdm-motion`, the motion result, then releases the latest version with M4's checks, its bed layouts and `okh.toml`. A record without the additions fails, naming each kind it lacks (`docs/phases/phase-6.md`) |

The full test suite isn't a command item. The merge queue runs its planned checks of `ci.yml` on every commit of `main`. It skips the heavy tier (`provider-conformance` among it), which runs nightly and on a pull request labelled `ci:heavy`. A tag no longer runs the heavy tier.

The acceptance tests of rc.1 to rc.6 carry the `wheel` marker as well as their candidate's marker. The default `pytest` run skips them, and `task test-wheel` and the CI `wheels` job run them on every pull request. A change that breaks one of those acceptances therefore fails before any tag. rc.9's `rc9` is not a `wheel` test: it builds every provider environment and three lamp builds, which outlasts the wheels job, so only the release gate and the macOS workflow run it.

### Add a candidate's acceptance

1. Write the tests, marked `wheel` and `rcN`, in `tests/test_acceptance_rcN.py`. They install the workspace wheels into a fresh venv, and they use `BENCHHAND_RC_DIST` when it is set, as `tests/test_acceptance_rc1.py` does. They drive the candidate's components from outside the checkout.
2. Register the marker in `[tool.pytest.ini_options] markers` in `pyproject.toml`.
3. Add `"acceptance-rcN"` to `TRUSTED_COMMANDS` and a matching `[[command]]` to `release-gate.toml`, with the same argv and `rcN` as the marker.
4. Set the candidate's `[[candidate]]` entry: `n`, `summary` (its phase summary path), `acceptance` (`acceptance-rcN`) and `cut` (the bead id of "Cut X.Y.Z-rc.N"). `release-gate.toml` already lists rc.1 to rc.13 with their cut beads. From rc.10 on, `summary` and `acceptance` are `""`, which means not set yet. Every tag that covers such a candidate fails: its own tag, each later one and the stable tag. None can pass before the lead sets both.

The earlier candidates' items stay configured. A candidate's gate runs only its own acceptance, so a change that breaks an earlier one is caught by CI's `wheel` tests on the pull request, and by the stable gate, which runs every acceptance.

## The tag of a run

`--tag` names the tag that the run is for. The forms come from `tags.py`, which the workflows' `validate` job also uses.

| Tag | The candidate item checks | Full mode |
| --- | --- | --- |
| `rc/vX.Y.Z-rc.N` | X.Y.Z is `[release] version`; candidates 1 to N are configured, each with its acceptance command configured and its phase summary in the tree | The rc.N beads, the stubs (listed), the sign-offs of rc.1 to rc.N-1, and the tag ruleset |
| `vX.Y.Z` | X.Y.Z is `[release] version`; every configured candidate, as above | Every release bead, no open stub, every candidate's sign-off, and the tag ruleset |
| None | Every configured candidate. A phase summary that isn't in the tree yet, and a `summary` or `acceptance` that isn't set yet, is listed, not failed: it is needed before that candidate's tag | Refused with exit 2: full mode needs a tag |
| Anything else | Incomplete | Incomplete |

## Recorded sign-offs

The owner gives these approvals, so the gate reads them from `tools/release/release-evidence.toml`. Git ignores the file. `--evidence PATH` in the script names another file. Record each sign-off as one table:

```toml
[[sign-off]]
candidate = "rc/v0.3.0-rc.1"
approver = "sjors"
date = 2026-12-10
evidence = ["https://github.com/benchhand/benchhand/pull/190#issuecomment-1"]
```

A record counts only when `evidence` holds at least one link and each link is `https://`, `approver` isn't empty, and `date` is a TOML date. The gate rejects a key it doesn't know, a file with anything but `[[sign-off]]` tables, and two records of one candidate. A missing or unreadable file fails every sign-off that is due.
