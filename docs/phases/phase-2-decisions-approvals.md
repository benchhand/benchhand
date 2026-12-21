# Phase 2: decisions and approvals run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-6m8f0`, spec 012, `specs/012-decisions-approvals/quickstart.md` section 7). Written 2026-12-17 against `main` at `2d8dc4177`. The flow and record code the run used is unchanged between `63a103e13` (the code the run started from) and `2d8dc4177`. The run used a copy of the test project. Its original was only read: the metadata digest of every file under `hw/` (path, size, mtime; 8,294 files) and the digest of `git status --short` are identical before and after the run. This page gives counts, gate names and command results, and no record content.

The owner ruled that cuts don't wait for owner sign-off, so the security cut (ADR-0026) was in force. The full `just check` was not run for this page (the lead's override for this run). The phase stops here for the owner's approval.

A second run on 2026-12-19 (section "Second run", bead `bhn-px53.3`) adds the unassisted migration, the freeze refusal, the confirmation of a removal and a full `just check` run. Where the second run overtakes a statement above, the section "What changed since the first run's findings" says so.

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

## Second run: the steps the first run left out (bead `bhn-px53.3`)

Status: run 2026-12-19 against `main` at `9279b147a`, which holds the assembly migration (#661) and the CEL host. It covers the four steps that the first run didn't reach: the unassisted migration, the freeze refusal, the confirmation of a removal, and the full check. The run used a second copy of the test project. Its original was only read: the digest of command 1 is identical to the first run's, and no file under `hw/` is newer than the start of the run. This section gives commands, exit codes, finding codes and counts only.

### What the second run used

- **The copy.** `rsync -a` of `hw/` without `versions/`, `checks/`, `releases/` and `.cad/`: 1,298 files, 1.1 GB, of which 1.0 GB lies under `motion/`.
- **The CLI.** `uv run benchhand record migrate` is the only record command the CLI has. It is a dry run, so there is no freeze or removal command. Both steps ran through `flow.transition` as the function `transition(TransitionState)` with the `FlowDecisionWriter`, as the first run did, because no tool is registered for it.
- **The flow and the CEL host.** The shipped `flow/data/flow.yaml` loaded on the real `CelHost`. The `FlowCel` between them is a 20-line scratch adapter, because spec 002's adapter isn't built (F3, `flow/cel.py:71`). Its rule lists are the suite's stand-ins (`STUB(bhn-6dy)`). No `CelHostUnavailable` or syntax-only stand-in ran.
- **The sealed version.** Every real sealed version that was tried is unreadable for an approval (finding G3). The approvals were bound to `v37`, which `build_legacy` of the test suite sealed from the migrated copy. It stands in for a build. The evidence digest also needs the one real version that the record's evidence entries cite, so that folder (32 MB) was copied under `hw/versions/`.
- **The scripts.** The driver scripts were scratch (a `mktemp -d` folder) and aren't committed. The calls are listed so the run can be repeated. The scratch folder and the copies were deleted at the end.

### Commands and results

| # | Command (paths shortened) | Exit | Result |
|---|---|---|---|
| 1 | `find hw -type f -print0 \| xargs -0 stat -f '%N %z %m' \| shasum -a 256` on the original, after the run | 0 | 8,294 files, digest `5320079103f4…`, the same as before the first run; 0 files newer than the start of the run |
| 2 | `uv sync -q --all-packages --all-groups`, then `rsync -a --exclude versions --exclude checks --exclude releases --exclude .cad <test project>/hw <scratch>/` | 0, 0 | 1,298 files |
| 3 | `uv run benchhand record migrate <scratch>/hw`, as shipped | 1 | `feature.disabled record-migration`; nothing changed |
| 4 | The same, with `flags.record-migration.defaultVariant` set to `"on"` in `packages/benchhand/src/benchhand/flags.yaml` for the run (the file was restored with `git checkout`, and the diff of this page holds only the doc) | 1 | `refused`, 68 files, 18 `migrate.gate_decision` notes and 1 error: `migrate.copy_too_large` (G1) |
| 5 | The command of 4 again, with `motion/` moved out of the copy (940 files, 75 MB) | 1 | `refused`, 68 changed files, 18 `migrate.gate_decision` notes and 5 errors: 3 `assembly.place_unretained`, 1 `assembly.place_interface_end`, 1 `assembly.sub_build_joint_end` (G2) |
| 6 | `uv run python materialize.py <scratch> <mig>`: `service._plan`, then `scanning.copy_for_validation` with each change's `after` text | 0 | 934 files under `design/`, 68 rewritten |
| 7 | `uv run python hand_edit.py <mig>`: 6 text edits, which answer the 5 errors of command 5 | 0 | 3 `retained_by` open facts (`status: unknown` with a reason), 1 interface citation removed from a `place` step, 1 joint added, 1 `verify_joint` added |
| 8 | `uv run python validate.py <mig>`: `record.validate.validate` | 0 | 0 findings: the record reads |
| 9 | `uv run python seal.py <mig> v37`: `build_legacy`; then the first approval call at `intent` with `v37` and no cited version | 0 | `v37` sealed from the migrated copy. The digest doesn't form: `approval.evidence_unavailable`, with the files of the one real version that the evidence entries cite missing. That folder was copied, 32 MB, and the digest then forms |
| 10 | `uv run python run1.py <mig>` and `run2.py <mig> v37` at the stage `detail` that the migration left, before any hand edit of the stage | 0 | refused: `approval.provisional_version_missing` (no version), `approval.provisional_checks_unknown` (`v37` named). No `flow.stage.unapproved`: the 4 migrated gates close their edges (F2 is fixed) (G5) |
| 11 | Stage put back to `intent` by hand, then `walk.py <mig> 8`: `transition(version="v37")`, then the same with an approval and the card's `listing_sha256` | 0 | card: `decision.approval_missing`, 85 items, 4 migrated decisions; approval: `ok`, stage `specify`, DR-064 |
| 12 | The same call at `specify` | 0 | refused: the guard of the edge `specify` to `concept` doesn't hold, no finding code (G6) |

### Step 1: the unassisted migration

The migration doesn't give a readable record unaided. Commands 4 and 5 refuse, and the 5 errors of command 5 are the whole of what stands between the dry run and a record that reads. The first run's F1 (4 `bench` operations without `sub_build`) is gone: the row `assembly-bench-unit` of #661 added 4 subassemblies and a `sub_build` to 24 operations. Of the 5 errors, `assembly.place_unretained` is the documented hand edit (`docs/contract/record-migration.md:60`). The other two (G2) aren't. After the 6 hand edits of command 7 the record validates with 0 findings, and the services run as the first run's did.

### Step 2: the freeze refusal

The record is at `detail`, and both staged gates after it (`detail`, `analysis`) take no step (G5). The run wrote their two approved gate decisions by hand, from DR-064's scope with no `confirms`, and put the stage at `design_freeze` by hand. Each case below is a copy of the state after command 11.

| Case | Call | Exit | Result |
|---|---|---|---|
| A. Nothing changed since DR-064 | `freeze.py`: `transition(version="v37")`, then with an approval | 0 | card: `decision.approval_missing`, **0 items, 0 migrated decisions**. The approval is refused with no finding code: "the human step of gate design_freeze doesn't hold", requirements 0 to 2 of 4 (staged gates approved, made parts complete, no profile findings); requirement 3, the approval, isn't among them |
| B. DR-064's `confirms` removed by hand | The same | 0 | card: **0 items, 4 migrated decisions**. The approval is refused the same way |
| C. One interface edit (one description line) | The same | 0 | card: **14 items** (the count of F4). The approval at `v37`: 2 `approval.evidence_unavailable`, because `v37` doesn't hold the edited record. `flow.stage` stays `design_freeze`, nothing is written |

The freeze is refused in every case and never granted. The cards list what the owner would confirm (FR-042, FR-061). No refusal carries an item name in its reason or its findings: the items are in the card. The refusal that stops the approval is the flow's own human step, and it holds for the 3 reasons above on this record whatever the items are. Case C wasn't replayed against a fresh sealed version, so the confirmation of changed items at the freeze itself (FR-061) wasn't run to its end. The same confirmation ran at the `intent` gate in step 3.

### Step 3: the removal confirmation

Start from the state after command 11 (DR-064 written), with the stage put back to `intent` by hand again. One joint of 27 is deleted by hand, with `rm_joint.py`. The record still validates with 0 findings.

| What | Result |
|---|---|
| Item states before the next approval | 75 `approved`, 9 `changed_since_approval`, 1 `removed`; the unconfirmed-items service lists 10 |
| The card at `intent` (`transition(version="v38")`, `v38` sealed from the edited copy) | `decision.approval_missing`, 10 items |
| The approval with the card's `listing_sha256` | `ok`, stage `specify`, **DR-065**: scope of 84 items, `removes` 1 joint, `reapproves` 9 items, `confirms` none |
| Item states and unconfirmed items after DR-065 | 84 `approved` and 1 `removed`; **0 unconfirmed items**, 0 migrated decisions, 0 evidence blockers |
| The freeze card, with the two by-hand gate decisions copied from DR-065 (stage `design_freeze`) | **0 items**. The same record without DR-065 lists 10 |
| The freeze approval on that record | refused as in step 2: the human step doesn't hold |

The removal is confirmed by the next human gate, and the freeze card is clear afterwards (FR-056). The freeze itself still doesn't pass, for the flow's own requirements.

### Step 4: the full check

| # | Command | Exit | Result |
|---|---|---|---|
| 13 | `mise x -- just check` in the worktree, from `main` at `9279b147a`, before this page was changed | 1 | **Failed**, on this Mac. Of 19 recipes 15 passed (test-fuzz, test-wheel, provider-conformance, provider-sheet-flatmat, test-go, cel-conformance, cel-extensions, cel-crosscheck, cel-bundles-check, typecheck, lint, spell, lint-toml, lint-workflows, dead-code). 4 failed: `test` (15 failed, 4 errors, 17,096 passed, 74 skipped, 2 xfailed in 19 min), `cel-spec`, `contracts-check` and `reuse`. The failures group as follows. 5 in `cel/test_rule_lists.py` give `infra.celcheck.version` where the test expects a compile timeout code. 8 in `tests/test_cel_spec.py` and the `cel-spec` recipe: cel-expr-python fails 237 spec tests against a baseline of 236, one new failure. 4 errors in `tests/test_jobs_tools_contract.py` and the `contracts-check` recipe: `contracts/node_modules/.bin/tsp` is missing, so `pnpm --dir contracts install --frozen-lockfile` wasn't run on this machine. 1 in `tests/test_ci_runner_routing.py` and 1 in `freecad/test_freecad_lock.py`. `reuse` reports `build/celcheck/benchhand-celcheck`, a binary that the tests built, with no license header. The run changed no code, and none of the failing tests reads the decision or flow code of spec 012. Whether CI passes on Linux wasn't run (checklist) |

### Counts

| What | Count |
|---|---|
| Files changed by the migration dry run | 68 (by the rule of each diff header: 45 decision front matter, 18 gate decision, and 1 each of verification column, record version, heat-set keys, bom columns and assembly bench unit) |
| Errors of the unassisted migration | 5, and 1 more (`migrate.copy_too_large`) with `motion/` present |
| Hand edits to make the migrated copy read | 6 |
| Real sealed versions tried for an approval, and refused | 7 of 7 |
| Decisions written by the services | 2 (DR-064, DR-065) |
| Decisions written by hand | 2 (detail, analysis), copied from DR-064's scope |
| Items in DR-064's scope | 85 (1 more joint than the first run: the one hand edit added) |
| Items in DR-065's scope | 84, with 1 removal and 9 reapproved |
| Unconfirmed items: after an edit, after a removal, after the confirming approval | 14, 10, 0 |

### Findings of the second run

| # | Where | Finding |
|---|---|---|
| G1 | `record/migrate/inventory.py:140` (`MAX_COPY_BYTES`) | The dry run refuses the real record as it stands: 1.0 GB lies under `motion/`, and the validation copy is bounded at 512 MiB with no limit to raise it. The first run's copy left `motion/` out, so it never met this bound. |
| G2 | `record/migrate/sub_builds.py` (the row `assembly-bench-unit`) | After the bench conversion one `place` step cites an interface whose ends hold the unit's base part and not the unit (`assembly.place_interface_end`), and one `join` step of a unit has no `verify_joint` and the record has no joint whose child is the unit's base (`assembly.sub_build_joint_end`). Not triaged: either the rule should carry the citation over, or the finding is the hand edit. |
| G3 | `flow/transition.py:872` (`_snapshot`), `record/migrate/sealed.py` | All 7 real sealed versions tried (`v36`, `v35`, `v34`, `v30`, `v25`, `v20`, `v10`) refuse an approval with `approval.evidence_unavailable`: the sealed snapshot doesn't upgrade (an `interfaces.yaml` upgrade refusal for 6, `migrate.fit_limits_mm` as read in full for `v36`, and an `assembly.yaml` upgrade refusal for `v10`). Sealed history can't be edited, so no approval of this record can bind to a real version until a new one is built. |
| G4 | `flow/cel.py:71` (`STUB(bhn-fl87)`), `cel/host.py:510` | `CelHost` cast to `FlowCel` loads the flow and then fails in `eval` with `TypeError: eval takes a Program from CelHost.program`. The run needed a scratch adapter. |
| G5 | `flow/activation.py` (`STUB(bhn-bdbzh)`; the sweep and drawing placeholders, now `bhn-mol-g7o.20` and `bhn-mol-g7o.21`) | A staged gate's step on the real record is refused with `approval.provisional_checks_unknown`, so the gates `detail` and `analysis` couldn't be approved by the services. |
| G6 | `flow/data/flow.yaml:264-268` | The guard of `specify` to `concept` doesn't hold on the migrated record. Which of its three terms fails wasn't diagnosed. |

### What changed since the first run's findings

| First run | At `9279b147a` |
|---|---|
| F1: 4 `bench` operations lack `sub_build` | Fixed by #661; 5 other errors remain (G2, and the documented `place` hand edit) |
| F2: a migrated record at `detail` can't take its next gate | Fixed: command 10 shows no `flow.stage.unapproved`; the migrated gates close their edges (`transition.py:732-761`) |
| F3: no CEL host | The host is built, the adapter isn't (G4) |
| F4: one edit moves 14 items | Same: case C of step 2 |
| F5: the freeze refusal wasn't run | Run in step 2, with the limits stated there |
| F6: provisional steps and the release through `flow.transition` | Still stubbed; G5 is the same stub seen from the `detail` gate |

## Open stub beads

`git grep -n 'STUB(bhn-' -- packages/benchhand-core/src/benchhand_core/flow` on `2d8dc4177` finds these beads, each one a stub marker in code that spec 012's services run through. The run had no `bd`, so whether each bead is open or closed wasn't checked. Check each before relying on the list.

| Bead | What the stub leaves | Where |
|---|---|---|
| `bhn-glzn` | A staged gate's provisional and full steps through `flow.transition`. | `flow/transition.py:45, 466` |
| `bhn-bq8` | A VOID and the release step through `flow.transition`. | `flow/transition.py:46, 461` |
| `bhn-bnny` | The gate decision's transition is the one edge through its gate, until spec 016 names it. | `flow/transition.py:48, 294` |
| `bhn-bdbzh` | The unconfirmed decisions and commitment states in the activation, the profile's settings. | `flow/activation.py:91, 148, 156, 238, 265, 335`, `flow/decision_request.py:227` |
| `bhn-2pbd` | Sweep and drawing assessment, and the sealed-version reader behind the fast checks. | `flow/activation.py:94, 101, 228, 256` |
| `bhn-fl87`, `bhn-6dy`, `bhn-jyf5` | Spec 002's CEL host, rule lists and the `flow.merge.no_value` code. | `flow/cel.py:71`, `flow/merge.py:72`, `flow/data/*.yaml` |
| `bhn-bmzl`, `bhn-p7y1`, `bhn-8vwk` | Contract stubs: `provisional_checks` in the activation, the blockers and commitments of `flow/view`, and the trial fields. | `contracts/flow/activation.tsp:106, 261, 594`, `contracts/flow/view.tsp:42` |

Spec 012's own tasks T001 to T011 are on `main` (PRs #343, #344, #348, #350, #352, #357, #363, #367, #373, #379, #387, #406, #514, #516, #528, #535, and the commits of `bhn-cy7`, `bhn-0mn`, `bhn-og48l`, `bhn-s500q`, `bhn-570ki`, `bhn-3jc`, `bhn-4ic`, `bhn-gtik9`, `bhn-h9tl1`, `bhn-1gxbe`). No stub marker names a spec 012 swap bead any more. The `STUB(bhn-6en6)` writer stub is gone.

## Not covered

- One run, on one copy, at one stage. The copy leaves out the sealed history that no evidence entry cites.
- The release action, the provisional step on the hybrid profile and a user VOID weren't run (F6).
- `just check` wasn't run for the first run. The second run ran it (command 13).
- The second run reached no freeze approval: the flow's own human step doesn't hold on this record, and a changed item at the freeze wasn't replayed against a fresh sealed version (step 2, case C).
- The hand edits in commands 5 and 8 are what a person could do. The edit of command 5 is a stand-in for the migrate rule of F1.

## Checklist for the lead

- [ ] The original test project is byte-identical to before the run (command 10).
- [ ] Decide F2: re-walk the gates, or let a migrated decision close a past gate for the order check. File a bead for whichever is chosen.
- [ ] File or confirm a bead for F1 (the migrate rules for `bench`, `place` and `instructions` of spec 006).
- [ ] Confirm the open and closed state of each bead in the stub table with `bd`.
- [ ] Decide whether the review-gate driver becomes a committed tool, as `tools/jobs_smoke` is, so that the run can be repeated. It would also need the CEL host (F3) to reach the freeze.
- [ ] Decide whether the quickstart's section 5 sentence needs the F4 wording (a changed interface reopens every item that cites it).
- [ ] Run `just check` on the PR for this page, and read the last line of the log.
- [ ] File or confirm a bead for each of G1 to G6 (the migration's copy bound, the bench-unit rule's two findings, the sealed snapshots that don't upgrade, the `FlowCel` adapter, the staged gates' fast checks, and the guard of `specify` to `concept`).
- [ ] The owner approves this phase, or names the changes. Nothing of phase 3 is merged or ticked before that.
