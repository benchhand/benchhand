# Phase 2: record validation and evidence run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-bnir`, spec 007, `specs/007-record-validation-evidence/quickstart.md`, section "Against a copy of a real record"). Written 2026-12-19 against `main` at `0b9e293eb`. The run used a copy of the test project and a copy of the public lamp-arm fixture. The original was only read: the metadata digest of every file under `hw/` (path, size, mtime; 8,294 files) and the digest of `git status --short` are identical before and after the run. This page gives counts, finding codes and command results. It holds no record content (constitution X): no part number, requirement text, path, decision id or identifier of the real record appears here.

`just check` was not run (the merge queue runs it). The phase stops here for the owner's approval.

## Verdict

- **Validate and the assessment run on both records.** Both calls ran with `validate(root, stage_outputs=shipped_stage_outputs())`, never without the map (analyze check C1). Nothing raised.
- **lamp-arm validates clean once migrated.** The dry run is `ready` with 10 changed files and no finding. `validate` gives 0 findings (SC-007). The assessment gives 167 obligations, all `unknown` (no check has run), 0 findings and a formed acceptance digest.
- **The test project does not validate unaided.** The dry run is `refused` with 2 errors, and `validate` of the migrated copy gives 5 errors. Six text edits, all named by `docs/contract/record-migration.md`, bring it to 0 findings (F1).
- **The assessment of the migrated test project refuses its acceptance digest.** Four ledger entries cite files of the sealed history under `hw/versions/`. The migrated record still names them there, and a read of `hw/` needs `legacy_record` (F2).
- **All four quickstart edits give the named finding.** Edit 1 gives none, as expected.
- **`validate` is fast.** The lamp-arm copy takes 95.5 ms (best of 3 repeats of 5 loops), against an estimate of under 1 s. The edited test-project copy takes 417 ms.
- **The tests pass.** 3,497 passed, 2 skipped, exit 0.
- **No code fix was needed.** Nothing on either copy was a clear one-line bug.

## What the run used

- **The copies.** The test project's `hw/` went through `rsync -a` without `versions/`, `checks/`, `releases/` and `.cad/`: 1,298 files, 1.1 GB, of which 1.0 GB lies under `motion/`. The lamp-arm copy is `cp -R reference/examples/lamp-arm`: 51 files. Both lie in one `mktemp -d` folder and were deleted at the end. Nothing was committed from them.
- **The migration.** `migrate()` is a dry run only (`record/migrate/service.py:577`, `apply` refuses with `migrate.deprecated`). The quickstart's `migrate(root, apply=True)` therefore can't run. The run used the dry run's own steps, as the spec 005 and 012 gates did: `service._plan`, then `scanning.copy_for_validation` with each change's `after` text, which writes the files under `design/`. That is the copy the dry run validates, so it is what a future apply would write. Lamp-arm has 10 rewritten files and 40 files in all. The test project has 68 rewritten files and 1,292 in all.
- **The assessment.** `assess` needs a built version, and the copies hold none. The run sealed `v1` from each migrated copy with the `build` helper of `tests/record/evidence/conftest.py`, then called `read_built_version(..., shipped_guidelines=None, legacy_record=False)` and `assess`, with the assessment date set to 2026-12-19.
- **The scripts.** The driver scripts were scratch and aren't committed. The calls are in the table below so the run can be repeated.

## Commands and results

Each driver script exits 0 whatever the service answers, so the exit column says only that the script ran. The answer is in the result column.

| # | Command (paths shortened) | Exit | Result |
|---|---|---|---|
| 1 | `find hw -type f -print0 \| xargs -0 stat -f '%N %z %m' \| shasum -a 256` and `git status --short \| shasum -a 256` on the original, before | 0 | 8,294 files, digest `5320079103f4…`, git status digest `2428ebc20689` |
| 2 | `rsync -a --exclude versions --exclude checks --exclude releases --exclude .cad <test project>/hw/ <work>/real/hw/` | 0 | 1,298 files. The brief's target `<work>/real/` would put the record's files at the project root. Migrate reads `hw/` below the root, so the target is `real/hw/`. |
| 3 | `cp -R reference/examples/lamp-arm <work>/` | 0 | 51 files |
| 4 | `uv run python dry.py <work>/lamp-arm`: `migrate(root)` | 0 | `ready`, from version 2, 10 changed files, 0 findings |
| 5 | `uv run python dry.py <work>/real`: `migrate(root)` | 0 | `refused`, from version 2, 68 changed files, 2 errors (1 `migrate.place_interface_end`, 1 `migrate.sub_build_joint_end`) and 18 `migrate.gate_decision` notes. No `migrate.copy_too_large`. |
| 6 | `uv run python mat.py <work>/<copy> <work>/mig-<copy>` for each copy | 0, 0 | lamp-arm: `ready`, 40 files under `design/`. test project: 68 changes, 1,292 files. |
| 7 | `uv run python val.py <work>/mig-<copy>`: `validate(root, stage_outputs=shipped_stage_outputs())` | 0, 0 | lamp-arm 0 findings, test project 5 errors (table below) |
| 8 | `uv run python handedit.py <work>/mig-real`: 6 text edits to `design/assembly.yaml` | 0 | 3 `retained_by` open facts (`status: unknown`, with a reason), 1 interface citation removed from a `place` step, 1 `fixed` joint added, 1 `verify_joint` set. Then `validate` gives 0 findings. |
| 9 | `uv run python assess.py <work>/mig-<copy>`: `build` of `v1`, `read_built_version`, `assess` | 0, 0 | see the assessment table |
| 10 | `uv run python edits.py <work>`: the four quickstart edits, each on a fresh copy of the migrated lamp-arm record | 0 | see the edits table |
| 11 | `python -m timeit -n 5 -r 3` over `validate(root, stage_outputs=...)` | 0, 0 | lamp-arm 95.5 ms, edited test project 417 ms, best of 3 |
| 12 | `uv run pytest -q -n 4 packages/benchhand-core/tests/record packages/benchhand-core/tests/record/evidence` | 0 | 3,497 passed, 2 skipped |
| 13 | The digests of command 1 again, on the original | 0 | identical; `find hw -type f -newer <first driver script>` lists 0 files |

Command 12 covers spec 007's record and evidence tests, which hold the migrate guard of FR-029 (`test_migrate_service.py`: both reference records migrate and validate with zero findings).

## Finding codes by copy

| Copy and state | Findings by code |
|---|---|
| lamp-arm, migrated, before any edit | none (0) |
| lamp-arm, after the edits | none (0): each edit ran on a fresh copy of the migrated record, so the migrated state is the "after" of the run |
| test project, migrated, before the hand edits | `assembly.place_unretained` 3, `assembly.place_interface_end` 1, `assembly.sub_build_joint_end` 1 (5 errors) |
| test project, after the 6 hand edits of command 8 | none (0) |

The migrate dry run's own refusals on the test project (command 5) are the same two forms as the last two codes, reported as `migrate.place_interface_end` and `migrate.sub_build_joint_end`. The third code, `assembly.place_unretained`, is the documented hand edit (`docs/contract/record-migration.md:62`).

## The four quickstart edits (lamp-arm)

Each edit ran on its own fresh copy of the migrated record. The record is at the `layout` stage.

| # | Edit | Expected | Found |
|---|---|---|---|
| 1 | Swap two columns of `design/verification.csv` and save with a byte-order mark | no finding | none (0) |
| 2 | Set one row to `pass` with an evidence path that doesn't exist | one `verification.evidence_missing` | `verification.evidence_missing` 1, at `/0/evidence` |
| 3 | Add a part folder that no occurrence uses | one `record.unused_part` | `record.unused_part` 1, with the new part as the subject |
| 4 | Set the stage to `parts` and remove the `torque` of one revolute | one `assembly.torque_undeclared` for the revolute, plus one for each undeclared fixed joint on its child | `assembly.torque_undeclared` 5: the revolute and 4 fixed joints: two whose parent is the revolute's child, and two one level further down |

Edit 3 first used a copy of an existing part folder, which gave `part.duplicate` because the copy kept the part number. The result above is for a folder with its own part number.

## The assessment

| What | lamp-arm | test project |
|---|---|---|
| Obligations | 167 | 439 |
| Result `unknown` | 167 | 343 |
| Result `pass` | 0 | 17 |
| Result `waived` | 0 | 65 |
| Result `not_applicable` | 0 | 14 |
| Build staleness | `computed` | `computed` |
| Findings by code | none | `evidence.hash_mismatch` 4 (error), `evidence.unexpected_obligation` 7 (warning) |
| Acceptance digest | `formed` | `refused` (F2) |
| Time for the read and `assess` | 0.17 s | 0.55 s |

## Findings

| # | Where | Finding |
|---|---|---|
| F1 | `docs/contract/record-migration.md:60-68`, `record/migrate/unit_install.py` | The migrated test project doesn't validate unaided: 5 errors, and the dry run refuses on 2 of them. The migrate doc names each form and its hand edit, so this is documented behaviour. The 2 unit-install refusals need design decisions (a joint for a unit, the interface a step cites) that no rule invents. |
| F2 | `record/evidence/reader.py` (`legacy_record`), `evidence.hash_mismatch` | Four ledger entries of the migrated test project cite built-version files under `hw/versions/`. The copy holds no sealed history by design, and the migrated record still names those paths under `hw/`, which are read only with `legacy_record`. So each entry gives `evidence.hash_mismatch`, and the acceptance digest is `refused`. With the history copied in and `legacy_record=True` the digest would form, as in the spec 012 gate. This run didn't copy it. The 4 entries come from the dry-run-only migration. The assessment reports them correctly. |
| F3 | `specs/007-record-validation-evidence/quickstart.md`, "Against a copy of a real record" | The quickstart script calls `migrate(root, apply=True)`, which refuses with `migrate.deprecated` and writes nothing. The script can't produce the migrated copy it validates. The run used the dry run's validation copy instead. The quickstart should say so. This run changed no spec file. |
| F4 | `evidence.unexpected_obligation` | The test project's evidence ledger holds 7 entries that name an obligation the record doesn't expect. Each credits nothing and reads `unknown`. This is data in the record, reported as a warning. |

None of F1 to F4 was fixed here. No finding was a clear one-line bug, so no test was added.

## Open stub and analyze beads

`git grep -n 'STUB(bhn-' -- packages tools tests` gives 160 lines across 48 beads, most of them other specs'. These are the ones that belong to spec 007, or that its `validate` and assessment reach. The `bd` tool wasn't available to this run, so no bead's status or `needs-analyze` label was read. The code carries no `needs-analyze` marker. The other analyze deferrals are in `specs/007-record-validation-evidence/analyze.md`.

| Bead | Where | What the code says |
|---|---|---|
| `bhn-i1k9` | `record/rules/criteria_drift.py:56` | `STUB(bhn-i1k9)`: the `verification.criteria_drift` message doesn't yet quote both criteria texts through the FR-040 safe-text helper. It names the requirement and the files only. |
| `bhn-f9nh` | `tools/wiring.py:142`, `:143`, `:167` | `STUB(bhn-f9nh)` on three tool bodies, `evidence.assess`, `evidence.digest` and `record.validate`. Each is `_not_built` until the B12 tool bodies land. |
| `bhn-cv54` | `record/evidence/assess.py:14` | Stated limit: the assessment still forms a digest after a `packet.invalid` finding, and its reader skips a sources folder that does not read (FR-039). |
| `bhn-dwdc` | `record/evidence/scope.py:22` | Stated limit: the shipped service-scope table is trusted as part of the installed package, with no release-digest check. Production wiring waits on it. |
| `bhn-sqtk` | `record/rules/trials.py:86` | `STUB(bhn-sqtk)`: `validate` passes `UNSERVED_SEALS`, which reads every seal as absent, so every trial is refused as `trial.identity_unverified`. A spec 001 bead. Neither copy holds a trial, so it didn't show. |
| `bhn-vcmi` | `record/rules/stage_documents.py:110` | `STUB(bhn-vcmi)`: the packaged flow is read directly. It moves to `load_flow` once `bhn-fl87` and `bhn-6dy` land. This is the source of `shipped_stage_outputs()`. |
| `bhn-9fbb` | `record/rules/trials.py:22` | Stated limit: the release step must check that a trial due before issue names the exact revision being issued (FR-073). |

The spec's limit stubs (`bhn-5gsb`, `bhn-ektj`) have no `STUB` marker in `packages/`. Only `tests/test_limit_stubs.py` names them.

## Checklist

- [x] `validate` and the assessment ran on a copy of a real record and on a copy of lamp-arm, both with the shipped stage-output map.
- [x] All four quickstart edits give the named finding.
- [x] `validate` on the lamp-arm copy takes 95.5 ms, under the 1 s estimate.
- [x] The record and evidence tests pass (exit 0).
- [x] The original test project is byte-identical to before the run (command 13).
- [x] This page holds no record content.
