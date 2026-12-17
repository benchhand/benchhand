# Phase 2: decisions and approvals run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-6m8f0`, spec 012, `specs/012-decisions-approvals/quickstart.md` section 7). Written 2026-12-17 against `main` at `2d8dc4177`. The flow and record code the run used is unchanged between `63a103e13` (the code the run started from) and `2d8dc4177`. The run used a copy of the test project. Its original was only read: the metadata digest of every file under `hw/` (path, size, mtime; 8,294 files) and the digest of `git status --short` are identical before and after the run. This page gives counts, gate names and command results, and no record content.

The owner ruled that cuts don't wait for owner sign-off, so the security cut (ADR-0026) was in force. The full `just check` was not run for this page (the lead's override for this run). The phase stops here for the owner's approval.

## Verdict

- **The services work on a real record once it reads.** After a hand edit of 4 lines of the copy, the gate decision is written through the writer, the unconfirmed-items service lists and clears the migrated approvals, and one changed interface is read back as `changed_since_approval`.
- **A prototype record does not get there unaided.** The migrate dry run of the test project is refused, and the migrated copy can't be read as a record, because 4 `bench` operations lack `sub_build` (F1).
- **The migrated record can't take its own next gate where it stands.** At its stage, `flow.transition` refuses with 4 `flow.stage.unapproved` before it shows the gate card that lists the former approvals (F2). The gate card and the confirmation only ran after the stage was put back by hand to `intent`.
- **The run stops at the second human gate.** The CEL host isn't built, so the `variant` gate's requirement can't be evaluated (F3). The freeze refusal and the next gate's confirmation of a removal weren't run on this record.
- **Counts:** 1 gate decision written, 4 migrated gate approvals found (of 18 prototype gate decisions), 4 listed and 0 left after the approval, 84 items in the scope, and 14 items moved by one interface edit.
- **The original record is untouched.**

## What the run used

- **The copy.** `rsync -a` of `hw/` without `versions/`, `checks/`, `motion/`, `renders/` and `drawings/` (1,592 files, 176 MB). The 4.3 GB `.cad-work/` and the original's `.git` weren't copied. For the evidence digest, one built version and the version one evidence entry cites were added (2 of 36 version folders), with the 9 check folders that the record cites or that belong to the latest version (67 MB in all).
- **The migrated copy.** `record migrate` is a dry run only (`record/migrate/service.py:386`, `--apply` refuses with `migrate.deprecated`). The run took the dry run's own steps to build the files of the migrated record: the inventory, the validation copy and the rewritten files, `scanning.copy_for_validation` plus each change's `after` text, written under `design/`. That is what the dry run validates, so the copy is what a future apply would write.
- **The services.** `flow.transition` as the function `transition(TransitionState)` with the `FlowDecisionWriter`, `current_unconfirmed_items` and `current_item_states`. No `flow.transition` tool is registered (`tools/` has none), so the run called the function the way `test_req16_flow.py` does. The run loaded the flow from the prototype flow fixture (`tests/fixtures/flow/prototype-412b5d9`) with the test suite's `SyntaxOnlyCel` and rule lists (`tests/flow/conftest.py`). That is the stand-in the suite uses until spec 002's host lands (`STUB(bhn-fl87)`, `flow/cel.py:71`). It is not a producer of this spec. The hand edits are stated under Commands.
- **The scripts.** The driver scripts were scratch (a `mktemp -d` folder) and aren't committed. The calls are listed under Commands so the run can be repeated.

## Commands and results

Each driver script exits 0 whatever the service answers, so the exit column says only that the script ran. The answer is in the result column.

| # | Command (paths shortened) | Exit | Result |
|---|---|---|---|
| 1 | `find hw -type f -print0 \| xargs -0 stat -f '%N %z %m' \| shasum -a 256`, and `git status --short \| shasum`, on the original, before | 0 | digest `5320079103f4…`, git status digest `2a862bad83f6` |
| 2 | `rsync -a --exclude hw/versions --exclude hw/checks --exclude hw/motion --exclude hw/renders --exclude hw/drawings <test project>/hw <scratch>/proj/` | 0 | 1,592 files |
| 3 | `uv run python migrate_dry_run.py <scratch>/proj`: `benchhand_core.record.migrate.migrate(root)` | 0 | status `refused`, from version 2, 67 changed files, 18 `migrate.gate_decision` notes, 1 `record.schema` error: `design/assembly.yaml`, `'sub_build' is a required property` (F1) |
| 4 | `uv run python materialize.py <scratch>/proj <scratch>/mig`: `scanning.copy_for_validation`, then each change's `after` written under `design/` | 0 | 1,592 files, 67 rewritten, 63 decisions |
| 5 | `uv run python bench_sub_build.py <scratch>/mig/design/assembly.yaml`: hand edit, one line `sub_build: sb-<operation id>` after the `part` of each `bench` operation | 0 | 4 operations edited. Without it the record doesn't read (`read_evaluation_record` gives `record.schema`). |
| 6 | `cp -R` of the 2 built versions and 9 check folders to `<scratch>/mig/hw/` | 0 | 67 MB |
| 7 | `uv run python unconfirmed_before.py <scratch>/mig`: `read_evaluation_record`, `current_unconfirmed_items(root, record, legacy_record=True)` | 0 | record read; 63 decisions; **0 items, 4 migrated decisions, 0 evidence blockers, 0 unscoped, no finding** |
| 8 | `uv run python walk.py <scratch>/mig intent 12`: hand edit `flow.stage: detail` to `intent` in `design/product.yaml`, then `transition(state, version="v36", request=…)` in a loop | 0 | see the walk below |
| 9 | `uv run python after.py <scratch>/mig`: read the written decision, `current_item_states`, change the first interface's description in `design/interfaces.yaml`, `current_unconfirmed_items`, set the stage to `design_freeze` by hand and call `transition` | 0 | see below |
| 10 | The digest of command 1 again, on the original | 0 | identical |
| 11 | After step 5 and before step 8, `transition(state, request=…)` on the migrated copy at its own stage `detail`, with an approval request and no version named | 0 | refused: 4 × `flow.stage.unapproved` for the gates `intent`, `variant`, `layout_freeze` and `parts`; nothing written (F2) |

### The walk (command 8)

| Call | Result |
|---|---|
| `intent`, no approval | `refused`, `decision.approval_missing` |
| `intent`, approval without a listing digest | `refused`, `approval.view_stale`, with the gate view: **84 items, 4 migrated decisions, 0 evidence blockers** |
| `intent`, approval with the view's `listing_sha256` | `ok`, stage `specify`. **DR-064 written**: kind `gate`, channel `chat`, transition `intent` to `specify`, an evidence digest, `confirms` of the 4 migrated decisions, and a scope of 84 items |
| `specify`, no approval | `ok`, stage `concept`, nothing written |
| `variant`, approval without and then with the listing digest | `refused`, `flow.merge.no_value`: the human step doesn't hold, a requirement can't be evaluated (F3). The view had 0 items and 0 migrated decisions. |

The 84 items of DR-064 by kind: 1 concept, 1 envelope, 15 interfaces, 26 joints, 21 parts, 9 requirements, 9 verifications, 1 variant and 1 scores.

### After the approval (command 9)

| Step | Result |
|---|---|
| Unconfirmed items after DR-064 | 0 items, **0 migrated decisions**, 0 evidence blockers, 0 unscoped; 64 decision files |
| Item states | 84 `approved` |
| One interface edit (the first interface, description text), the file read again from disk | **14 items** `changed_since_approval`, all against DR-064: 2 interfaces, 10 joints and 2 parts. `flow.stage` is unchanged (`concept`). A rewrite of the file with no edit changes none (checked on a second copy). (F4) |
| `design_freeze` by hand, then `transition` | `refused`, `flow.stage.unapproved`: the stage is past gate `variant`, whose decision doesn't exist. Nothing written (F5) |

## Counts

| What | Count |
|---|---|
| Decision files in the record, before and after the run | 63, and 64 |
| Prototype gate decisions migrated to `migrated_gate` | 18 |
| Migrated gate approvals found by the unconfirmed-items service | 4 |
| Gate decisions written | 1 (DR-064) |
| Items in its scope | 84 |
| Unconfirmed items before the approval, after it, after one interface edit | 0, 0, 14 |
| Migrated decisions unconfirmed before the approval and after it | 4, 0 |
| Evidence blockers | 0 |

## Findings

| # | Where | Finding |
|---|---|---|
| F1 | `contracts/record/assembly.tsp:430` (`sub_build` required for `bench`); `record/migrate/rules.py` has no rule for `bench` or `sub_build` | The migrate dry run of the real record is refused, and the migrated copy doesn't read as a record. 4 `bench` operations have no `sub_build`. This is the open work of `docs/phases/phase-2-assembly-kinds.md` (the migrate rules for the new kinds, spec 006), not of spec 012. Without it no approval of a migrated record can run. The hand edit in command 5 was needed. |
| F2 | `flow/transition.py:316-337` (`_closed`, `unapproved_edges`) and `:363` (`_check_order`); `tests/flow/test_migrated_confirmation.py:106-112` | A migrated record at `detail` can't take its next human gate: its past gates are closed only by migrated decisions, which grant no consent, so `transition` refuses with 4 `flow.stage.unapproved` before it builds the gate card (FR-040, FR-041). The suite never builds this case: its record's one live past gate has a real approval (DR-011), and no migrated decision stands for a past gate. To confirm the 4 former approvals the run had to put the stage back to `intent`. Needs a ruling: either the first approval of a migrated record is meant to re-walk its gates, or a migrated decision should close a past gate's edge for the order check only. FR-040 and FR-041 name the next human gate, which for this record is `detail`. |
| F3 | `flow/cel.py:71` (`STUB(bhn-fl87)`), `flow/merge.py:72` (`STUB(bhn-jyf5)`) | With the suite's syntax-only CEL stand-in, a gate whose requirement is an expression gives `flow.merge.no_value`. The run reached only the first human gate. The freeze refusal (FR-042) and the confirmation at the freeze (FR-061) weren't run on a real record. Spec 002's host is the producer. |
| F4 | `tests/flow/test_item_states.py:74-78` | One interface edit moved 14 items on the real record: the interface, a second interface that shares a part with it, the joints and the parts that cite them. That is spec 007's per-domain fingerprints, as the test comment says. The quickstart's "only that one is changed" (section 5) holds on a record whose interfaces sit outside its parts. On a real record the owner reads a list of 14. |
| F5 | `specs/012-decisions-approvals/quickstart.md` section 6 | The freeze refusal naming a changed item wasn't run on the copy, only its refusal for an unapproved earlier gate (F2, F3). `test_freeze_check.py` and `test_migrated_confirmation.py` cover it on synthetic records. |
| F6 | `flow/transition.py:45-48`, `:461`, `:466` | `flow.transition` still refuses a staged gate's provisional and full steps (`STUB(bhn-glzn)`), and a VOID or the release step (`STUB(bhn-bq8)`). The writer's provisional step, user VOID and release digest (FR-016 to FR-023, FR-062) are reached through the decision-request functions in the suite only, so this run didn't touch them. |

None of F1 to F6 was fixed here (the brief says to report them). F2 is the one that changes what the owner sees at the gate.

## Open stub beads

`git grep -n 'STUB(bhn-' -- packages/benchhand-core/src/benchhand_core/flow` on `2d8dc4177` finds these beads, each one a stub marker in code that spec 012's services run through. The run had no `bd`, so whether each bead is open or closed wasn't checked. Check each before relying on the list.

| Bead | What the stub leaves | Where |
|---|---|---|
| `bhn-glzn` | A staged gate's provisional and full steps through `flow.transition`. | `flow/transition.py:45, 466` |
| `bhn-bq8` | A VOID and the release step through `flow.transition`. | `flow/transition.py:46, 461` |
| `bhn-bnny` | The gate decision's transition is the one edge through its gate, until spec 016 names it. | `flow/transition.py:48, 294` |
| `bhn-bdbzh` | The unconfirmed decisions and commitment states in the activation, `accepts_unproved_intervals`, the profile's settings. | `flow/activation.py:91, 148, 156, 238, 265, 335`, `flow/decision_request.py:227` |
| `bhn-2pbd` | Sweep and drawing assessment, and the sealed-version reader behind the fast checks. | `flow/activation.py:94, 101, 228, 256` |
| `bhn-fl87`, `bhn-6dy`, `bhn-jyf5` | Spec 002's CEL host, rule lists and the `flow.merge.no_value` code. | `flow/cel.py:71`, `flow/merge.py:72`, `flow/data/*.yaml` |
| `bhn-bmzl`, `bhn-p7y1`, `bhn-8vwk` | Contract stubs: `provisional_checks` in the activation, the blockers and commitments of `flow/view`, and the trial fields. | `contracts/flow/activation.tsp:106, 261, 594`, `contracts/flow/view.tsp:42` |

Spec 012's own tasks T001 to T011 are on `main` (PRs #343, #344, #348, #350, #352, #357, #363, #367, #373, #379, #387, #406, #514, #516, #528, #535, and the commits of `bhn-cy7`, `bhn-0mn`, `bhn-og48l`, `bhn-s500q`, `bhn-570ki`, `bhn-3jc`, `bhn-4ic`, `bhn-gtik9`, `bhn-h9tl1`, `bhn-1gxbe`). No stub marker names a spec 012 swap bead any more. The `STUB(bhn-6en6)` writer stub is gone.

## Not covered

- One run, on one copy, at one stage. The copy leaves out the sealed history that no evidence entry cites.
- The release action, the provisional step on the hybrid profile and a user VOID weren't run (F6).
- `just check` wasn't run for this page. The phase's pull request carries only this document.
- The hand edits in commands 5 and 8 are what a person could do. The edit of command 5 is a stand-in for the migrate rule of F1.

## Checklist for the lead

- [ ] The original test project is byte-identical to before the run (command 10).
- [ ] Decide F2: re-walk the gates, or let a migrated decision close a past gate for the order check. File a bead for whichever is chosen.
- [ ] File or confirm a bead for F1 (the migrate rules for `bench`, `place` and `instructions` of spec 006).
- [ ] Confirm the open and closed state of each bead in the stub table with `bd`.
- [ ] Decide whether the review-gate driver becomes a committed tool, as `tools/jobs_smoke` is, so that the run can be repeated. It would also need the CEL host (F3) to reach the freeze.
- [ ] Decide whether the quickstart's section 5 sentence needs the F4 wording (a changed interface reopens every item that cites it).
- [ ] Run `just check` on the PR for this page, and read the last line of the log.
- [ ] The owner approves this phase, or names the changes. Nothing of phase 3 is merged or ticked before that.
