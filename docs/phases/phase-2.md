# Phase 2: save twice and diff, release candidate 6

Status: awaiting the owner's sign-off of rc.6. The lead's M2 gate run on `gate-test`, the macOS run on the merged head and the lead's Claude Code run all passed on 2026-12-24.

Written 2026-12-24 against `main` at `f671b2155` (#1153) plus the branch of bead `bhn-gp6tx.16` (M2.R).

Verdict: M2 of design-v8.7 §14, "Save twice and diff", is built when M2.R merges. Through an installed `benchhand mcp`, an agent does each of these:

- saves a v8 project as a named version, changes a part and a machine, and saves again;
- lists and diffs the versions, and a version against the unsaved working files;
- writes, approves and retitles decisions;
- restores an earlier version, and finishes a restore that a kill interrupted, in either direction.

`rc6`, M2.R's smoke test, proves it from wheels installed into a clean venv, on a copy of `lamp-fdm`, on Linux. On macOS, `macos.yml` passed on the branch's first head, `fcf40d945`, before fix round 1 ([run 51538342147](https://github.com/benchhand/benchhand/actions/runs/51538342147)), and on fix round 1's head, `93f3c0af6` ([run 51548455310](https://github.com/benchhand/benchhand/actions/runs/51548455310)), and on fix round 2's head, `73f844baa`, the head that merged as #1165 ([run 51561840486](https://github.com/benchhand/benchhand/actions/runs/51561840486)). M2.8's `HEAD.lock` hold cost is measured on Linux and macOS (see [Hold cost (M2.8)](#hold-cost-m28)). The M2 gate runs the same flow on `gate-test`, the owner's private test project (see [The M2 gate](#the-m2-gate)). The lead's run passed on 2026-12-24 (see [The lead's gate run](#the-leads-gate-run)).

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
- **M2.13** (#970): the flow loader on TOML, with the shipped flow ported. Its summary, [m2-13.md](m2-13.md), lists [the conditions of `flow.yaml` that were dropped](m2-13.md#conditions-of-flowyaml-that-were-dropped), each with the fact v8 lacks.
- **M2.14** (#1014): CEL rule lists on TOML. Its summary, [m2-14.md](m2-14.md), holds [its known gaps](m2-14.md#known-gaps).
- **Replay** (#1157, `bhn-y0fx9`): `benchhand replay --resume` and `--abort`, and the MCP tool `write.replay`, which finish an interrupted write plan.
- **M2.R** (this branch, `bhn-gp6tx.16`):
  - `tests/_rc_m2.py`, M2's acceptance flow through the installed server, which `rc6` runs on `lamp-fdm` and `gate-m2` on `gate-test`.
  - `tests/test_acceptance_rc6.py`, rc.6's acceptance (`rc6`), and `tests/test_gate_m2.py`, the M2 gate (`m2_gate`).
  - The release-gate entries: rc.6's `summary`, `acceptance` and `owner_scenario`, the `acceptance-rc6` command and the `gate-m2` scenario, each with its trusted argv in `tools/release/release_gate/gate.py`.
  - `tests/_rc_mcp.py`: `Served` takes extra environment (the pause points of a kill test), sends a request without reading its reply, and reports its exit status. `open_or_init` and `gate_record` moved here from `tests/test_gate_m1.py`, so both gates share them.
  - The macOS job (`.github/workflows/macos.yml`) runs `rc6` from installed wheels too, as the bead's acceptance asks for both hosts.
  - One seam fixed; see [Seams found](#seams-found).
  - Fix round 1, after review. The guide asks the replay core which directions may run. The flow checks the first restore right after it, and `<W>/head`, from the copy's own refs, after every restore and replay. It checks each decision's title, status and body, and `record.read`'s text. It runs M2.12's approval and retitle from the installed wheels.
  - Fix round 2, after the second review:
    - The flow compares the copy's whole state after every operation that writes, against a state derived from what it read before. That state is every file's bytes, `<W>/head` and the intent.
    - A second restore is killed once the first decision's slot is checked, and a diff runs while the new decisions exist.
    - The copy resolves every link, and a copy whose `spec.md` links outside it is refused before the flow.
    - The guide and `write.replay` share the checks made before the first move: the recovery slots and the session's binding.
- **The hold-cost instrument** (#1168, `bhn-v5uvu`, folded into this branch): `BENCHHAND_HOLD_LOG` and `tests/test_hold_cost.py`; see [Hold cost (M2.8)](#hold-cost-m28).

## Seams found

The smoke found one seam between M2's beads, fixed here in the smallest change:

- **`flow.guide` named `env.doctor` while a write plan was interrupted.** After a restore killed partway, the next open warns `write.interrupted`, and every benchhand write is refused until `write.replay` finishes the plan (#1157). The guide, which the bootstrap tells the agent to follow, still named `env.doctor` as the next action. Now, while `<W>/intent` holds an interrupted plan, the guide asks the replay core which directions may run, through `replay_directions` in `packages/benchhand-core/src/benchhand_core/project/plan.py`. It reads, writing nothing, the checks `write.replay` makes before anything moves. The guide names:
  - `write.replay` with `direction: "resume"`, the default guidance of the owner's decision of 2026-12-24, with `needs_user` false, when resume may run;
  - `abort`, with `needs_user` false, when a killed abort already stored its reply, so only abort finishes the plan;
  - `abort`, with `needs_user` true, when resume is refused but the user can clear the refusal: after `git switch` (`write.checkout_changed`), or while a third file holds a retitled decision's id (`write.conflict`);
  - no action when neither direction may run, as after `git switch` once a resume stored its reply.

  The guide's findings carry each refusal. A reason or refusal names abort only while abort may run: once a restore stored its resume, the `write.checkout_changed` text says abort can't run. The guide also makes `write.replay`'s two other checks before the first move, through the same functions: it reads and validates the plan's recovery slots (`_before_moves` in `plan.py`), and it compares the folder's project and worktree with the session's binding (`stale_binding` in `write_replay.py`). A failed slot read refuses both directions, and a replaced worktree gets no action and `project.stale_open`. A named save and a one-path decision write have no write plan, and the next open settles them, so the guide never names a replay for them. Once the replay finishes, the guide names `env.doctor` again. The change is in `packages/benchhand-core/src/benchhand_core/tools/flow_guide.py`. The regressions are in `packages/benchhand-core/tests/api/test_version_store_tools.py` and `packages/benchhand-core/tests/project/test_decision_kills.py`. A restore and a retitle are each interrupted. A second process aborts the plan and is killed once the abort stored its reply, and a third opens the project. The guide names abort, and following it clears the intent and puts back the bytes the plan found. Two cases cover `git switch` before and after the result. A third file holding a retitled decision's id gets abort with the user. These five fail with the first head's `flow_guide.py`. A killed decision create gets no replay, which the first head also gave, since it named a replay only for a plan of more than one path: that test guards against a regression and tells the two heads apart in nothing. `rc6` asserts the resume case through the installed server.

## The M2 gate's release candidate

| | |
|---|---|
| Candidate | rc.6, `rc/v0.3.0-rc.6`, cut bead `bhn-nc2h` |
| Summary | this file, `docs/phases/phase-2.md` |
| Acceptance command | `uv run --locked pytest -m rc6 -p no:cacheprovider` (`acceptance-rc6`), which runs `tests/test_acceptance_rc6.py` |
| Owner scenario | `env BENCHHAND_GATE_TEST=<gate-test folder> uv run --locked pytest -m m2_gate -p no:cacheprovider` (`gate-m2`), which runs `tests/test_gate_m2.py`; see [The M2 gate](#the-m2-gate) |

`tools/release/release-gate.toml` holds all four, each with its trusted argv in `tools/release/release_gate/gate.py` (C-32). Only the full gate, `task release-gate -- rc/v0.3.0-rc.6`, runs the scenario. CI's `--commands-only` run doesn't, because CI never has the record.

`rc6` installs every workspace wheel into a fresh venv. A scripted stdio client starts that venv's `benchhand mcp` outside the checkout, on a copy of `lamp-fdm`, with a home folder of its own for the machine library. The record it copies has its `spec.md` linked to a file outside it. The copy resolves every link to a regular file, and the flow refuses a copy with any path that resolves outside it, so nothing it writes reaches the record or what the record links to. Each step is asserted on its payload and finding codes, never its prose.

Around every operation that writes, the flow also reads the copy's whole state: the bytes of every file, `<W>/head` and whether an intent exists, from the copy's own files and refs. Each state is compared with the one the operation should leave, derived from states read before it, never re-read after it:

- A save leaves every file but its own (`.gitignore` and `.benchhand/version/`) as it was, with `<W>/head` at its commit, whose tree holds every source file then.
- A restore leaves the source files the flow read when it saved the target.
- A one-path write leaves every file but its own as it was.

The steps:

1. `tools/list` is the v8 `mcp` view of the installed registry, and it holds every M2 write and version tool. `project.open` with `init` binds the session.
2. `machine.list` reports `machine.not_found` for `h2d`, which `benchhand.toml` names, with `machine.new` as its next action. `machine.new` with no fields is refused with `machine.field_missing` for each missing field and writes nothing. The call with each field's example creates it.
3. `version.save` saves 0.1.0.
4. `record.edit` raises LMP-0004's `knuckle_r` from 9.0 to 9.5, and `machine.edit` lowers `hotend_max_c` from 350 to 300.
5. `version.save` saves 0.1.1, a patch, with `machine.changed`, `semver.interface_part_touched` and `semver.parameter_changed`. `version.list` lists both. `version.diff` from 0.1.0 to 0.1.1 gives the parameter's old and new value and the machine field's, each with its reasons.
6. An unsaved `record.edit` to 9.75. `version.diff` from 0.1.1 to `@working` gives that change alone.
7. `record.write_decision` writes `DR-001`, proposed. Its file holds the title, status and body the call gave, and `record.read` gives the file's path, sha256 and text.
8. `version.restore` to 0.1.0. Right after it, every source file is the one saved as 0.1.0, so `DR-001` is gone, and `<W>/head` names 0.1.0's commit with no intent. The unsaved edit and `DR-001`, which 0.1.0 lacks, are kept under `.benchhand/recovered/`. A retry of its op_id gives the same reply and changes nothing.
9. M2.12: a second decision is written, and it is `DR-001` again, since the restore took the first one's file away. It is approved with `record.approve_decision`, using the `decision_sha256` that `record.read` gave. Its file holds every field it had, with the status `accepted` and an `[approval]` holding the call's fields, a timestamp and that digest. The reply's digest is the file's, and `record.read` of it gives the approval's digest again, so the approval is current. A third is written, and `spec.md` links to it, an edit of the user's own: `record.edit` edits only files with a contract. Then the third is retitled, which leaves one file of its id, at the new title's path, holding every field but the title it had. `spec.md` differs in the link line alone, the reply's digest is the new file's, and `<W>/head` moves to the plan's goal, whose tree holds the files then. Nothing is saved: `version.diff` from 0.1.1 to `@working` gives the part's field back at 0.1.0's value and both decisions as added entities, with their titles and statuses.
10. The draft is copied, git dir included, and a restore to 0.1.1 runs in each copy, in a server stopped with `SIGKILL`: in the first at `installed(parts/LMP-0004/part.toml)`, and in the second at `checked(decisions/DR-001-approve-the-m2-flow.md)`, once the first decision's slot is checked. Each kill leaves the paths before its point, in path order, at 0.1.1, that path installed or gone, and every other file as the draft held it. At the check, the first decision is gone and the second still there. `<W>/head` names the restore's start, whose tree holds exactly the draft's source files. Each killed copy is copied again.
11. In each killed copy, the next server's `project.open` warns `write.interrupted`. `flow.guide` names `write.replay` with `resume`. `version.save` is refused with `write.interrupted` and changes nothing. `write.replay` with `resume` finishes at 0.1.1: every source file is 0.1.1's, both decisions are kept under `.benchhand/recovered/`, `<W>/head` names 0.1.1's commit, and the intent is gone. In the first, `version.diff` from 0.1.1 to `@working` is then empty, with 0.1.1's exact side and no reasons. `record.read` gives the part at 0.1.1, text included, and `flow.guide` names `env.doctor` again.
12. In each second copy, `write.replay` with `abort` puts every file back as the draft held it, the first decision included, with `<W>/head` at the restore's start and no intent. A retry of the restore's op_id is `restore.aborted` and changes nothing.

End of input ends each server with exit status 0, and nothing but replies reached stdout. Each killed server's status is `-SIGKILL`.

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

### The lead's gate run

The lead ran it on 2026-12-24 at 10:45Z, on `main` at `74240744b` (#1165 merged), with the wheels the tests build from that commit and install into a clean venv. `BENCHHAND_GATE_TEST` named a fresh copy of `gate-test` outside any checkout.

- `pytest -m m2_gate tests/test_gate_m2.py`: 1 passed.
- `pytest -m rc6 tests/test_acceptance_rc6.py`: 2 passed.
- The sha256 over every file of the source `gate-test` folder was the same before and after the run.

The rc.6 wheels from the release workflow aren't built yet: they come with the rc.6 tag, after the owner's sign-off.

## Claude Code transcript

The lead ran it on 2026-12-24 at 10:53Z, with Claude Code 2.1.354, against benchhand from wheels built from `main` at `74240744b` and installed into a clean venv. The `gate-test` copy sat outside any checkout. Because `gate-test` is private, its part details are left out here.

- **The command:** `claude -p --mcp-config mcp.json --strict-mcp-config --allowedTools mcp__benchhand --output-format stream-json`. The `mcp.json` runs `<venv>/bin/benchhand mcp --project <copy of gate-test>`.
- **The prompt:** step 4 of [the owner scenario](#owner-scenario-in-claude-code). It adds: use only the benchhand tools, use sensible FDM defaults if benchhand asks for a machine's fields and say which, and initialise the project if benchhand asks.
- **The session:** the server `benchhand` connected, offering the M2 tools: the `project`, `flow`, `record`, `version`, `machine`, `jobs`, `env`, `result` and `sdk` tools.
- **The calls,** in order, with their statuses:
  1. `flow.guide`: `ok`, the open-project guide.
  2. `project.open`: `refused`, `project.not_found`, since the copy's `benchhand.toml` has no project id. Its next action was `project.open` with `init: true`.
  3. `project.open` with `init: true`: `ok`.
  4. `flow.guide`: `ok`, stage `ground`.
  5. `machine.list`: `ok`, with `machine.not_found` for the FDM machine `benchhand.toml` names. Its next action was `machine.new`.
  6. `version.list`: `ok`, no versions. `record.read` of `benchhand.toml`: `ok`.
  7. `machine.new` with no fields: `refused`, naming the three missing fields with their types, help and examples, and writing nothing. Then `record.read` of `assembly.toml`.
  8. `machine.new` with the fields: `ok`, `written: true`. The agent took the examples benchhand gave, and noted in the machine's `notes` that they weren't checked against a spec sheet.
  9. `record.read` of both made parts' `part.toml`.
  10. `version.save`: `ok`, 0.1.0, with every save check `pass`.
  11. `record.edit` of one made part's `part.toml`, changing `finish` from `as printed` to `bead blasted`: `ok`.
  12. `version.save`: `ok`, 0.1.1.
  13. `version.diff` from 0.1.0 to 0.1.1: `ok`, one change, the part's `finish` from `as printed` to `bead blasted`, with `semver.part_changed` and a patch bump.
  14. `version.restore` to 0.1.0: `ok`.
  15. `version.diff` from 0.1.0 to `@working`: `ok`, no changes. Then `record.read` of the part (`finish` is `as printed` again) and `version.list` (both versions still saved).
- **The answer:** Claude reported the project back at 0.1.0, with an empty diff against the working files, and both versions still saved. It gave a table of the one change and named the patch bump. It also said which part and finish it had picked, and which machine defaults it had chosen. Exit status 0.
- **Against the pass line:** it passed. The agent created the machine through `machine.new` after asking benchhand for its fields, saved 0.1.0, edited the part with `record.edit`, saved 0.1.1, reported the change from `version.diff`, and the restore left the files at 0.1.0.
- **Found:** nothing new. As at M1, a folder without a project id is refused first, and initialised on the next call. `benchhand_version` reads `0.0.0` in wheels built from an untagged commit; the rc.6 tag's wheels carry the tag's version.

## Hold cost (M2.8)

M2.8's hold cost and §21's lock-cost condition: how long a save holds `HEAD.lock`. #1077 left it for this gate, and `bhn-v5uvu` built the instrument (#1168), which this branch carries.

### What the instrument is

- **`BENCHHAND_HOLD_LOG`**, read in `project/git_locks.py` when a lock is taken. Unset, a save reads that one variable and writes nothing. Set to a file, each lock the process releases appends one JSON line, `{"lock": "HEAD.lock", "link_ns": ..., "unlink_ns": ...}`, two `time.monotonic_ns()` readings. The first is read just before the `link()` and the second just after the unlink. The line is written after the unlink, so the log adds nothing to the hold and never understates it.
- **`tests/test_hold_cost.py`** (`pytest -s -m hold_cost`, also marked `wheel`) installs every workspace wheel in a clean venv and runs the installed `benchhand mcp` on a copy of `lamp-fdm` with the variable set. It saves once, then 20 times, each after one change of LMP-0004's `knuckle_r` (9.0 to 9.1, and so on). It asserts one positive `HEAD.lock` hold for each save and prints a `HOLD COST` line with the median and maximum of the 20. It asserts no duration.
- **macOS** runs the same test as a step of `.github/workflows/macos.yml`; the `HOLD COST` line is in that step's log.

### Numbers

The hold of `HEAD.lock`, from the `link()` to the unlink, over 20 saves, each after one parameter change:

| Host | Median | Maximum | Run |
|---|---|---|---|
| Linux x86-64 (w1, a shared development host; the file system wasn't recorded) | 244.2 ms | 264.6 ms | the first run of `tests/test_hold_cost.py`, from wheels built at #1168's head |
| Linux x86-64 (the same host) | 253.5 ms | 300.7 ms | a second run, for the spread between runs |
| macOS arm64 (GitHub's `macos-latest`) | 158.9 ms | 204.5 ms | the `HOLD COST` line of `macos.yml`'s step, [run 51561840486](https://github.com/benchhand/benchhand/actions/runs/51561840486), from wheels built at fix round 2's head |

The Linux host ran other lanes at the same time. The syncs a save makes while it holds the lock, of the git dir and of the files it writes, take most of the hold, so the number depends on the disk. It is no figure for another machine.

## What was left out and why

- **Asking at save**: `[git] branch = "ask"`, or unset, still saves tag only, with a warning that says to set `always` (#1119).
- **`project.open`'s `new_id` and `relocate` over MCP**: they need a contract change, left for the MCP bead (#1124).
- **Drafts as a diff side, the geometry and text levels, `cursor` and paging** stay in M4 and M6, as in design-v8.7 §8 (#1140, #1146).

## Known gaps

From the beads' pull requests:

- **Named save** (#1077, #1105, #1111): generated documents are still built whole before their total is checked, though a cap bounds their inputs. A tag written before #1105 whose folder was later renamed still refuses with `save.saved_elsewhere`. A retagged own tag whose reply has also expired gives `save.result_expired`. The tag scan doesn't handle a dangling symbolic ref (pre-existing), and local settlement compares a raw target, which can discard a pending record but never credits one. CEL bundle publication has no regression test of its own.
- **Branch and index** (#1119): the slots a reply names are cut to one per plan path; `benchhand recovered list` still names every slot.
- **Restore** (#1124): a path whose bytes match T but whose mode differs isn't restored. `new_id`'s pending-work check reads the refs before it takes a lock. After a relocate, a restore of a version saved before the move gives `restore.version_unknown`. A `git worktree move` during a plan's own writes is outside ADR-0026.
- **Decisions** (#1133, #1142): `_no_paths` skips B1 for `plan.written`; no caller reaches it. A live retitle that settles back leaves its `write.goal_kept` notes out of the reply. An editor backup such as `DR-003-x.md~` blocks a resume.
- **Version tools** (#1140, #1146): the F8 editor-save orderings of `version.save` and `version.restore` are skipped by name, because the seeded fuzz project is the prototype's layout. The `@working` side's path set is a named save's: the paths of the current `benchhand.toml` and of the trees of `<W>/head` and git's `HEAD`. The machine side reads the library of the run's environment, so one project can diff differently on two hosts.
- **Replay** (#1157): a `git worktree move` timed to a pause during classification isn't covered (ADR-0026). A replay that stops with no error finding would read `error` with no findings; the core always attaches one.

From this gate's run:

- **`project.open` after a kill gives no next action.** Its `write.interrupted` warning names `write.replay` in its message, and its envelope's guidance reads "Nothing blocks: no finding is an error", though every write is blocked. `flow.guide` now names the replay (see [Seams found](#seams-found)).
- **A restore removes what the target lacks.** A restore to a version older than a decision removes the decision file from the folder, as it does any source file the version doesn't hold (design-v8.7 §5 Restore). The bytes stay in the restore's draft and under `.benchhand/recovered/`, which `rc6` asserts.
- **A restore's removed decision frees its number.** Once the restore to 0.1.0 took the unsaved `DR-001` away, the next decision is `DR-001` too. The first one's bytes are only under `.benchhand/recovered/`, and no saved version holds that id.
- **A restore leaves the machine library alone.** The library is the user's, outside the project (§7), so after a restore to 0.1.0 the live `h2d` keeps `hotend_max_c = 300`, and a diff of 0.1.0 against `@working` shows that machine change.
- **`machine.new`'s refusal repeats the call** with `fields: {}` as its next action, not the missing fields' examples. The payload lists them.
- **The stage guide's text** still names tools a v8 session lacks (`bhn-sixqf`, from the M1 gate).
- **`rc6` saves tag only.** The copy's `benchhand.toml` sets no `[git] branch`, so `rc6` is no evidence for M2.9's branch and index path; its own tests cover that path.
- **Not verified here:** the rc.6 wheels from the release workflow. No rc.6 tag exists yet; it is cut after the owner's sign-off.

## How it was verified

Results of 2026-12-24 on the M2.R branch, on Linux, with the wheels built from the checkout.

Fix round 2, at this branch's head:

- `pytest -m rc6`: 2 passed, exit 0, the flow and the copy that links outside it.
- `pytest -m m2_gate` with `BENCHHAND_GATE_TEST` naming a copy of the lead's `gate-test` folder, made with links resolved: 1 passed, exit 0. The test checks every file's digest in the source after the flow, and a sha256 listing of the lead's folder and of the copy was the same before and after.
- Each new check fails when what it checks is broken. Each break below was made in a scratch worktree and run with this head's `rc6` and with fix round 1's (`93f3c0af6`):
  - a resume that skips the decision paths: `rc6` fails at the resume from the check kill, which leaves the second decision; fix round 1's passes, since its only kill came after both decisions were gone;
  - a first restore that truncates `spec.md`: `rc6` fails right after the restore to 0.1.0; fix round 1's passes, since the later resume puts `spec.md` back;
  - an approval that writes a new title but replies from the document it approved: `rc6` fails at the approved file's fields; fix round 1's passes. A plain title change is caught by both, since the reply then reads `proposed`;
  - a retitle that leaves only the rewritten link in `spec.md`: `rc6` fails at the retitle's state; fix round 1's passes;
  - a `version.diff` that leaves out decision entities: `rc6` fails at the diff from 0.1.1 to the draft; fix round 1's passes, since it never diffed while a decision existed;
  - fix round 1's flow on the record whose `spec.md` links outside it appends the gate's link line to the linked file, outside the copy, and then fails. This head's leaves that file's bytes unchanged.
- The guide's new regressions fail on fix round 1's head, `93f3c0af6`, and pass here:
  - a malformed slot record refuses both directions;
  - after a stored resume and `git switch`, no text says to abort;
  - a session whose folder now holds another project gets no replay action, in both binding cases.
- After #1168's port: `packages/benchhand-core/tests/project/test_git_locks.py`, `test_named_save.py`, the release-gate and workflow tests and `tests/test_behaviour_inventory.py`: exit 0. `tests/test_hold_cost.py` holds only its wheel run, which ran twice on Linux for the numbers above and wasn't run again here. `rc6` and `m2_gate` passed again on that head.
- `packages/benchhand-core/tests/api`, `guide`, `flow`, `project` and `test_codes.py`, `packages/benchhand/tests`, the release tests with `tests/test_behaviour_inventory.py`, and `test_findings_catalogue.py`: exit 0.
- `pytest -m fuzz -p no:xdist` over f01, f05, f06 (both files), f07 and f08: exit 0.
- `uv run --locked pyright`: 0 errors. `task hooks`: exit 0.

Fix round 1:

- `uv run --locked pytest -m rc6 -p no:cacheprovider`: 1 passed, exit 0.
- `uv run --locked pytest -m m2_gate -p no:cacheprovider` with `BENCHHAND_GATE_TEST` naming a copy of the lead's `gate-test` folder: 1 passed, exit 0. A sha256 listing of the lead's folder was the same before and after.
- The new checks fail when what they check is broken. Each break below was made in a scratch worktree:
  - a `write.replay` that skips moving `<W>/head` but still replies with the target: `rc6` fails at the resume's `<W>/head`, and the first head's `rc6` passes;
  - a `record.read` that returns empty text for a decision, with the right digest: `rc6` fails at the decision's read, and the first head's `rc6` passes.
- Five of the guide's new tests, in `test_version_store_tools.py` and `test_decision_kills.py`, fail with the first head's `flow_guide.py` and pass here: the restore and the retitle whose abort was killed after its result, `git switch` before and after the result, and the third file holding a retitled decision's id. The sixth, the killed decision create, passes on both heads: the first head also named no replay for a one-path plan.
- `packages/benchhand-core/tests/api`, `guide`, `flow`, `project` and `test_codes.py`, `packages/benchhand/tests`, the release tests with `tests/test_behaviour_inventory.py`, and `test_findings_catalogue.py`: exit 0.
- `pytest -m fuzz -p no:xdist` over f01, f05, f06 (both files), f07 and f08: exit 0.
- `uv run --locked pyright`: 0 errors. `task hooks`: exit 0.

The first head, `fcf40d945`:

- `rc6`: 1 passed. Before the seam fix it failed at the guide's next action.
- `m2_gate` with `BENCHHAND_GATE_TEST` unset: 1 failed, "not run". With it naming `tests/fixtures/lamp-fdm`: 1 failed, "not run", because the lamp holds 6 parts. With it naming the lead's `gate-test` folder: 1 passed.
- `-m rc5` and `tests/test_acceptance_m2_11.py` (`-m wheel`), whose client `tests/_rc_mcp.py` this branch changes: exit 0. `-m m1_gate` on the lead's `gate-test`: 1 passed.
- `macos.yml` on macOS: [run 51538342147](https://github.com/benchhand/benchhand/actions/runs/51538342147), [run 51548455310](https://github.com/benchhand/benchhand/actions/runs/51548455310) and [run 51561840486](https://github.com/benchhand/benchhand/actions/runs/51561840486) (the merged head), each success.
