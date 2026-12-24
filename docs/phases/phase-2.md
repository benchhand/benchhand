# Phase 2: save twice and diff, release candidate 6

Status: awaiting four things: the lead's run of the M2 gate on `gate-test`, the macOS run, the lead's Claude Code run and the owner's sign-off of rc.6.

Written 2026-12-24 against `main` at `f671b2155` (#1153) plus the branch of bead `bhn-gp6tx.16` (M2.R).

Verdict: M2 of design-v8.7 §14, "Save twice and diff", is built when M2.R merges. Through an installed `benchhand mcp`, an agent saves a v8 project as a named version, changes a part and a machine, saves again, lists and diffs the versions (and a version against the unsaved working files), writes a decision, restores an earlier version, and finishes a restore that a kill interrupted, in either direction. `rc6`, M2.R's smoke test, proves it from wheels installed into a clean venv, on a copy of `lamp-fdm`, on Linux. The macOS run of `rc6` is pending: the lead dispatches it. The M2 gate runs the same flow on `gate-test`, the owner's private test project (see [The M2 gate](#the-m2-gate)). It stays incomplete until the lead's run passes.

## What M2 built

Each item names its bead and pull request.

- **M2.1** (#937): the store core:
  - the ref helpers, with the B1 and B2 barriers: create-only, matching-update and matching-delete;
  - the tag-object writer and the `<W>` and `<C>` resolvers;
  - the format dispatch rule and the sweep of gone worktrees.
- **M2.2a** (#1024): the write-plan engine for multi-file plans: classification, slots under `.benchhand/recovered/`, put-back, `--resume` and `--abort`, and `benchhand recovered list` and `clear`.
- **M2.2b** (#980): the one-path write with its slots and `plan.json` recovery on open.
- **M2.3** (#948): capture and explicit drafts under `<P>/drafts/<wt>/`.
- **M2.4** (#971): entity documents, manifest v2 and part revisions in RFC 8785.
- **M2.5** (#997): the machine resolver, snapshot and library lock, and `machine.new`, `edit`, `list` and `show`.
- **M2.6** (#1018): the mainline version suggester, from the source and snapshot comparison.
- **M2.7** (#945): the save checks with the five statuses: `schema`, `references` and `assembly_lint`.
- **M2.8** (#1077): the named save, tag only, with `HEAD.lock`, the pending record and its settlement. Follow-ups: a save follows a renamed project folder (#1105, `bhn-gp6tx.18`), refuses a half git identity (#1087, `bhn-gp6tx.19`), and credits no stale or expired reply on a retry (#1111, `bhn-jnnwd`).
- **M2.9** (#1119): the branch, the worktree files and the index in save step 8.
- **M2.10** (#1124): restore of a saved version over a write plan, with `new_id` and `relocate`.
- **M2.11a** (#1055): `record.edit` over a contained one-path write, `record.read`'s sha256, and the entity diff.
- **M2.11** (#1140): `version.save`, `version.list`, `version.diff` and `version.restore` over MCP.
- **M2.11b** (#1146): `version.diff` against `@working`.
- **M2.12** (#1133): `record.write_decision` and `record.approve_decision` on the v8 layout. Follow-up: a retitle retry is `write.interrupted` while the intent carries its op_id (#1142, `bhn-8bx0v`).
- **M2.13** (#970): the flow loader on TOML, with the shipped flow ported.
- **M2.14** (#1014): CEL rule lists on TOML.
- **Replay** (#1157, `bhn-y0fx9`): `benchhand replay --resume` and `--abort`, and the MCP tool `write.replay`, which finish an interrupted write plan.
- **M2.R** (this branch, `bhn-gp6tx.16`):
  - `tests/_rc_m2.py`, M2's acceptance flow through the installed server, which `rc6` runs on `lamp-fdm` and `gate-m2` on `gate-test`.
  - `tests/test_acceptance_rc6.py`, rc.6's acceptance (`rc6`), and `tests/test_gate_m2.py`, the M2 gate (`m2_gate`).
  - The release-gate entries: rc.6's `summary`, `acceptance` and `owner_scenario`, the `acceptance-rc6` command and the `gate-m2` scenario, each with its trusted argv in `tools/release/release_gate/gate.py`.
  - `tests/_rc_mcp.py`: `Served` takes extra environment (the pause points of a kill test), sends a request without reading its reply, and reports its exit status. `open_or_init` and `gate_record` moved here from `tests/test_gate_m1.py`, so both gates share them.
  - The macOS job (`.github/workflows/macos.yml`) runs `rc6` from installed wheels too, as the bead's acceptance asks for both hosts.
  - One seam fixed; see [Seams found](#seams-found).

## Seams found

The smoke found one seam between M2's beads, fixed here in the smallest change:

- **`flow.guide` named `env.doctor` while a write plan was interrupted.** After a restore killed partway, the next open warns `write.interrupted`, and every benchhand write is refused until `write.replay` finishes the plan (#1157). The guide, which the bootstrap tells the agent to follow, still named `env.doctor` as the next action. Now, while `<W>/intent` holds an interrupted plan, its next action is `write.replay` with `direction: "resume"`, the default guidance of the owner's decision of 2026-12-24, and `needs_user` is false. Once the replay finishes it, the guide names `env.doctor` again. The change is in `packages/benchhand-core/src/benchhand_core/tools/flow_guide.py`. `test_while_a_restore_is_interrupted_the_guide_names_write_replay_resume_until_the_replay_finishes_it` in `packages/benchhand-core/tests/api/test_version_store_tools.py` fails on `main` and passes here, and `rc6` asserts it through the installed server.

## The M2 gate's release candidate

| | |
|---|---|
| Candidate | rc.6, `rc/v0.3.0-rc.6`, cut bead `bhn-nc2h` |
| Summary | this file, `docs/phases/phase-2.md` |
| Acceptance command | `uv run --locked pytest -m rc6 -p no:cacheprovider` (`acceptance-rc6`), which runs `tests/test_acceptance_rc6.py` |
| Owner scenario | `env BENCHHAND_GATE_TEST=<gate-test folder> uv run --locked pytest -m m2_gate -p no:cacheprovider` (`gate-m2`), which runs `tests/test_gate_m2.py`; see [The M2 gate](#the-m2-gate) |

`tools/release/release-gate.toml` holds all four, each with its trusted argv in `tools/release/release_gate/gate.py` (C-32). Only the full gate, `task release-gate -- rc/v0.3.0-rc.6`, runs the scenario. CI's `--commands-only` run doesn't, because CI never has the record.

`rc6` installs every workspace wheel into a fresh venv. A scripted stdio client starts that venv's `benchhand mcp` outside the checkout, on a copy of `lamp-fdm`, with a home folder of its own for the machine library. Each step is asserted on its payload and finding codes, never its prose:

1. `tools/list` is the v8 `mcp` view of the installed registry, and it holds every M2 write and version tool. `project.open` with `init` binds the session.
2. `machine.list` reports `machine.not_found` for `h2d`, which `benchhand.toml` names, with `machine.new` as its next action. `machine.new` with no fields is refused with `machine.field_missing` for each missing field and writes nothing. The call with each field's example creates it.
3. `version.save` saves 0.1.0.
4. `record.edit` raises LMP-0004's `knuckle_r` from 9.0 to 9.5, and `machine.edit` lowers `hotend_max_c` from 350 to 300.
5. `version.save` saves 0.1.1, a patch, with `machine.changed`, `semver.interface_part_touched` and `semver.parameter_changed`. `version.list` lists both. `version.diff` from 0.1.0 to 0.1.1 gives the parameter's old and new value and the machine field's, each with its reasons.
6. An unsaved `record.edit` to 9.75. `version.diff` from 0.1.1 to `@working` gives that change alone.
7. `record.write_decision` writes `DR-001`, proposed, and `record.read` reads it with its sha256.
8. `version.restore` to 0.1.0 puts 0.1.0's bytes back. The unsaved edit and `DR-001`, which 0.1.0 lacks, are kept under `.benchhand/recovered/`.
9. A restore to 0.1.1, in a server stopped with `SIGKILL` at the pause point `displaced(parts/LMP-0004/part.toml)`. The next server's `project.open` warns `write.interrupted`. `flow.guide` names `write.replay` with `resume`. `version.save` is refused with `write.interrupted`. `write.replay` with `resume` finishes at 0.1.1's commit, with 0.1.1's bytes.
10. A restore to 0.1.0, stopped with `SIGKILL` at `installed(parts/LMP-0004/part.toml)`, when the part holds 0.1.0's bytes. `write.replay` with `abort` puts 0.1.1's bytes back. A retry of the restore's op_id is `restore.aborted`. `version.diff` from 0.1.1 to `@working` is empty.
11. `record.read` returns the part at 0.1.1, and `flow.guide` names `env.doctor` again. End of input ends each server with exit status 0, and nothing but replies reached stdout. Each killed server's status is `-SIGKILL`.

## The M2 gate

The M2 gate runs from installed wheels on `gate-test`, the same private record as the M1 gate: a TOML copy of 4 parts of the owner's test project. `gate-mount` isn't named yet (O5), so it stays "not run".

The lead runs the gate from the rc.6 wheels, naming the record's folder in `BENCHHAND_GATE_TEST`:

```
env BENCHHAND_GATE_TEST=<gate-test folder> BENCHHAND_RC_DIST=<rc.6 dist> uv run --locked pytest -m m2_gate -p no:cacheprovider
```

or, with every other item of the gate, `env BENCHHAND_GATE_TEST=<gate-test folder> task release-gate -- rc/v0.3.0-rc.6`. `tests/test_gate_m2.py` takes the folder through the M1 gate's checks (3 to 5 parts, none of the lamp's), copies it outside the checkout without its `.git/` and `.benchhand/`, and runs `rc6`'s flow on the copy. The record itself is never written. The part field the flow changes is the first number in the first made part's `[parameters]`, else that part's `title`. `gate-test`'s parts are STEP parts with no parameters, so on it the flow changes the first made part's `title`, and the diff shows a `part` change with `semver.part_changed`. The machine is the FDM machine `benchhand.toml` names, created through the guided `machine.new`. Without `BENCHHAND_GATE_TEST` the test fails as "not run", so only a run on the real record gives the gate credit.

### Owner scenario in Claude Code

From the rc.6 wheels, the owner adds `benchhand mcp` to Claude Code and works on a copy of `gate-test` in it.

1. Install the candidate's wheels into a fresh venv, outside any checkout: `uv venv <venv>`, then `uv pip install --python <venv>/bin/python <dist>/*.whl`.
2. Copy the record: `cp -R <gate-test folder> <copy>`.
3. Add the server: `claude mcp add benchhand -- <venv>/bin/benchhand mcp --project <copy>`.
4. In `<copy>`, start `claude` and ask: "Save this benchhand project as a version. Then change the finish of one made part, save again, and show me what changed between the two versions. Then restore the first version."
5. Pass: the agent creates the machine through `machine.new` after asking for its fields, saves 0.1.0, edits the part with `record.edit`, saves 0.1.1, and reports the change from `version.diff`. The restore leaves the files at 0.1.0.

## Claude Code transcript

*The lead fills this in from the run on the rc.6 wheels.*

## What was left out and why

- **The `HEAD.lock` hold cost** (M2.8, §21's lock-cost condition): 20 saves of `lamp-fdm` from installed wheels on macOS and Linux, each hold logged from `link()` to unlink. #1077 left it for this gate. The tree has no hold log and no tool that measures one, which is more than a small change, so M2.R files it as `bhn-v5uvu`. Until it runs, no doc or reply states a hold duration.
- **Asking at save**: `[git] branch = "ask"`, or unset, still saves tag only, with a warning that says to set `always` (#1119).
- **`project.open`'s `new_id` and `relocate` over MCP**: they need a contract change, left for the MCP bead (#1124).
- **Drafts as a diff side, the geometry and text levels, `cursor` and paging** stay in M4 and M6, as in design-v8.7 §8 (#1140, #1146).

## Known gaps

From the beads' pull requests:

- **Named save** (#1077, #1105, #1111): generated documents are still built whole before their total is checked, though a cap bounds their inputs. A tag written before #1105 whose folder was later renamed still refuses with `save.saved_elsewhere`. A retagged own tag whose reply has also expired gives `save.result_expired`. The tag scan doesn't handle a dangling symbolic ref (pre-existing), and local settlement compares a raw target, which can discard a pending record but never credits one. CEL bundle publication has no regression test of its own.
- **Branch and index** (#1119): the slots a reply names are cut to one per plan path; `benchhand recovered list` still names every slot.
- **Restore** (#1124): a path whose bytes match T but whose mode differs isn't restored. `new_id`'s pending-work check reads the refs before it takes a lock. After a relocate, a restore of a version saved before the move gives `restore.version_unknown`. The replay's reads of a changed file aren't bounded yet (#1096 bounds them). A `git worktree move` during a plan's own writes is outside ADR-0026.
- **Decisions** (#1133, #1142): `_no_paths` skips B1 for `plan.written`; no caller reaches it. A live retitle that settles back leaves its `write.goal_kept` notes out of the reply. An editor backup such as `DR-003-x.md~` blocks a resume. A failed B2 on a retitle retry raises `RefSyncError` instead of `store.sync_failed`.
- **Version tools** (#1140, #1146): the F8 editor-save orderings of `version.save` and `version.restore` are skipped by name, because the seeded fuzz project is the prototype's layout. The `@working` side's path set is the current `benchhand.toml`'s. The machine side reads the library of the run's environment, so one project can diff differently on two hosts.
- **Replay** (#1157): a `git worktree move` timed to a pause during classification isn't covered (ADR-0026). A replay that stops with no error finding would read `error` with no findings; the core always attaches one.

From this gate's run:

- **`project.open` after a kill gives no next action.** Its `write.interrupted` warning names `write.replay` in its message, and its envelope's guidance reads "Nothing blocks: no finding is an error", though every write is blocked. `flow.guide` now names the replay (see [Seams found](#seams-found)).
- **A restore removes what the target lacks.** A restore to a version older than a decision removes the decision file from the folder, as it does any source file the version doesn't hold (design-v8.7 §5 Restore). The bytes stay in the restore's draft and under `.benchhand/recovered/`, which `rc6` asserts.
- **A restore leaves the machine library alone.** The library is the user's, outside the project (§7), so after a restore to 0.1.0 the live `h2d` keeps `hotend_max_c = 300`, and a diff of 0.1.0 against `@working` shows that machine change.
- **`machine.new`'s refusal repeats the call** with `fields: {}` as its next action, not the missing fields' examples. The payload lists them.
- **The stage guide's text** still names tools a v8 session lacks (`bhn-sixqf`, from the M1 gate).
- **Not verified here:** the macOS run of `rc6` (the lead dispatches `macos.yml`), the rc.6 wheels from the release workflow, and the M2 gate on `gate-test` as the lead runs it. No rc.6 tag exists yet.

## How it was verified

Results of 2026-12-24 on the M2.R branch, on Linux, with the wheels built from the checkout by `uv build --all-packages --wheel` and named in `BENCHHAND_RC_DIST`:

- `uv run --locked pytest -m rc6 -p no:cacheprovider`: 1 passed, exit 0. Before the seam fix it failed at the guide's next action.
- `uv run --locked pytest -m m2_gate -p no:cacheprovider` with `BENCHHAND_GATE_TEST` unset: 1 failed, "not run". With it naming `tests/fixtures/lamp-fdm`: 1 failed, "not run", because the lamp holds 6 parts. With it naming the lead's `gate-test` folder: 1 passed, and a sha256 listing of that folder was the same before and after.
- `test_while_a_restore_is_interrupted_the_guide_names_write_replay_resume_until_the_replay_finishes_it`: fails with `main`'s `flow_guide.py`, passes here.
- `uv run --locked pytest -m rc5` and `tests/test_acceptance_m2_11.py` (`-m wheel`), whose client `tests/_rc_mcp.py` this branch changes: exit 0. `-m m1_gate` on the lead's `gate-test`: 1 passed.
- `packages/benchhand/tests`: 718 passed. `packages/benchhand-core/tests/api`, `guide` and `flow`: 3228 passed. The release tests and `tests/test_behaviour_inventory.py`: 436 passed. `packages/benchhand-core/tests/test_codes.py` and `test_findings_catalogue.py`: exit 0.
- The fuzz targets that list tools or open projects, `pytest -m fuzz` over f01, f05, f06 (both files), f07 and f08: 445 passed, exit 0.
- `uv run --locked pyright`: 0 errors. `task hooks`: exit 0.
