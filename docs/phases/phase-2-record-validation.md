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

# Phase 3: the tools through the chain on record copies

Status: run for the owner's review gate (bead `bhn-924f`, spec 007 task review T2; the integration of B1 to B12 and both swaps). Written 2026-12-20 against `main` at `1bff46cdc`. The run called `record.validate`, `evidence.assess` and `evidence.digest` through spec 011's chain from the installed packages (`uv run benchhand debug call TOOL '{}' --json`, run in the project folder), on a copy of the public lamp-arm fixture and a copy of the test project's record. It holds no record content (constitution X): no part number, requirement text, path, decision id or identifier of the real record appears here. Only the public lamp-arm fixture's tool names and the finding codes are named.

`just check` is reported in the pull request, not here. The phase stops here for the owner's approval.

## Verdict

- **The smoke command runs, and every envelope validates.** All 12 envelopes (6 from the shipped path, 6 from the labelled stand-in run) validate against the envelope contract and against the payload contract the envelope names.
- **On both copies, with no sealed version, both evidence tools return `refused` with `evidence.no_version`** and the next action `version.seal`. `record.validate` runs: `ok` with verdict `pass` on lamp-arm, `ok` with verdict `fail` (5 errors) on the test project, the same 5 as Phase 2.
- **No shipped path can seal a version (G1).** `version.seal` is a placeholder body (`tools/wiring.py:191`, `STUB(bhn-mol-9jv.4)`), so `debug call` doesn't offer it (exit 2). `model.build` and `jobs.start` are `_not_built` too. The "sealed copy" result below therefore comes from a stand-in seal that is not a shipped path, and is marked that way.
- **With the stand-in seal, lamp-arm returns payloads** (`ok`, exit 0), and the test project returns `error` with the same 4 `evidence.hash_mismatch` findings as Phase 2 F2.
- **The record copies are byte-identical after the run, except `.benchhand/logs/audit/`.** The chain appends one audit line per call there (spec 011). No file of the copy changed.

## What the run used

- **The copies.** The lamp-arm copy is `cp -R reference/examples/lamp-arm` into a `mktemp -d` folder: 51 files. The test-project copy is a second copy of the brief's copy of `hw/` (1,298 files, 1.1 GB, no `versions/`, `checks/`, `releases/` or `.cad/`). Nothing was committed from either.
- **The migration, as in Phase 2.** `migrate()`'s write is refused (`migrate.deprecated`), so each project is the dry run's validation copy: `service._plan`, then `inventory.copy_for_validation` with each change's `after` text, which writes the files under `design/`. lamp-arm: `ready`, 10 changed files, 0 findings, 40 files under `design/`. Test project: `refused` (the dry run, 68 changed files, 20 findings: 2 errors and 18 `migrate.gate_decision` notes, as in Phase 2), 1,292 files under `design/`. The calls ran in these migrated copies.
- **The envelope check.** `benchhand_contracts.validation.validate` with the bundled `schemas/envelope/envelope.schema.json` for each envelope, and for each payload the schema named in the envelope's own `provenance.contracts.payload.id`: `schemas/tool/descriptor.schema.json#/$defs/NoPayload` for `record.validate`, `schemas/record/evidence-assessment.schema.json` for `evidence.assess`, and `schemas/validation/tools.schema.json` (the digest output) for `evidence.digest`. An envelope with no payload has no payload to check.
- **The byte check.** `find . -type f -print0 | sort -z | xargs -0 shasum -a 256 | shasum`, over each copy before and after the run, with the envelopes written to a folder outside the copies. Digests before and after: lamp-arm source `aeb7ea38ab43…`, test-project source `5d10fc08749d…`, lamp-arm migrated `f688b9f87f42…`, test-project migrated `a322fd498233…`. All four are unchanged once `.benchhand/logs/audit/` is left out. With it in, the two migrated copies differ (G3).
- **The scripts.** The driver scripts were scratch and aren't committed. The calls are in the tables below so the run can be repeated.

## Commands and exit codes

`debug call` exits by the envelope's status (spec 009 FR-048, spec 011 FR-006): 0 for `ok` with a `pass` or no verdict, 1 for a `refused` or `error` envelope or for `ok` with a `fail` verdict.

| # | Command (run in the project folder) | Exit | Envelope |
|---|---|---|---|
| 1 | `benchhand debug call record.validate '{}' --json` on lamp-arm | 0 | `ok`, verdict `pass` |
| 2 | `benchhand debug call evidence.assess '{}' --json` on lamp-arm | 1 | `refused` |
| 3 | `benchhand debug call evidence.digest '{}' --json` on lamp-arm | 1 | `refused` |
| 4 | `benchhand debug call record.validate '{}' --json` on the test project | 1 | `ok`, verdict `fail` |
| 5 | `benchhand debug call evidence.assess '{}' --json` on the test project | 1 | `refused` |
| 6 | `benchhand debug call evidence.digest '{}' --json` on the test project | 1 | `refused` |
| 7 | `benchhand debug call version.seal '{}'` | 2 | none: the debug surface doesn't offer it (usage error, the offered names on stderr) |
| 8 | the stand-in run: the same three calls on the sealed lamp-arm copy | 0, 0, 0 | see the stand-in table |
| 9 | the stand-in run: the same three calls on the sealed test-project copy | 1, 1, 1 | see the stand-in table |

Each call took 1.0 to 1.7 s of wall time, `uv run` start-up included.

## Each tool's reported inputs and envelope outcome, with no sealed version

`Inputs` is the number of files in the envelope's `provenance.inputs`, which the envelope reports as read.

| Tool | Copy | Status, verdict | Findings | Next action | Inputs | Payload |
|---|---|---|---|---|---|---|
| `record.validate` | lamp-arm | `ok`, `pass` | none | none | 27 | `{}`, valid against `NoPayload` |
| `record.validate` | test project | `ok`, `fail` | `assembly.place_unretained` 3, `assembly.place_interface_end` 1, `assembly.sub_build_joint_end` 1 (5 errors) | none | 95 | `{}`, valid against `NoPayload` |
| `evidence.assess` | lamp-arm | `refused` | `evidence.no_version` 1 (error), subject `version`, action "seal a version" | `version.seal` | 0 | none |
| `evidence.digest` | lamp-arm | `refused` | `evidence.no_version` 1 | `version.seal` | 0 | none |
| `evidence.assess` | test project | `refused` | `evidence.no_version` 1 | `version.seal` | 0 | none |
| `evidence.digest` | test project | `refused` | `evidence.no_version` 1 | `version.seal` | 0 | none |

The refusal envelopes are warm with `warm_reason` "no provider ran" and carry the guidance line that names the blocking finding. The five `record.validate` findings of the test project are the same five as Phase 2 command 7 (F1).

## The labelled stand-in: a sealed copy without a shipped seal path

The stand-in is **not** a shipped seal path. Each migrated copy was copied again, and `v1` was sealed under `.benchhand/sealed/versions/v1/` with the `build` helper of `packages/benchhand-core/tests/record/evidence/conftest.py`, the one Phase 2 used. It snapshots `design/` and writes a `manifest.json` that lists each file and its hash, with no staged build behind it. It stands in for a seal that spec 003's `version.seal` and a staged build would write, and gives no evidence that those work. The same three calls then ran through the chain.

| Tool | Copy | Status | Findings | Inputs | Payload |
|---|---|---|---|---|---|
| `record.validate` | lamp-arm | `ok`, `pass` | none | 28 | `{}`, valid |
| `evidence.assess` | lamp-arm | `ok` | none | 58 | valid against the evidence-assessment schema: version `v1`, `build_staleness` `computed`, 167 statuses (all `unknown`), 33 facets, 0 findings, `complete` true, acceptance `formed` |
| `evidence.digest` | lamp-arm | `ok` | none | 58 | valid against the digest output: an `evidence_sha256` and an inventory of 2 entries |
| `record.validate` | test project | `ok`, `fail` | the same 5 as above | 96 | `{}`, valid |
| `evidence.assess` | test project | `error` | `evidence.hash_mismatch` 4, `evidence.digest_unavailable` 1 (errors) | 187 | valid against the evidence-assessment schema: `build_staleness` `computed`, 439 statuses (346 `unknown`, 65 `waived`, 17 `pass`, 11 `not_applicable`), 91 facets, 11 findings (the 4 mismatches and 7 `evidence.unexpected_obligation`), acceptance `refused` |
| `evidence.digest` | test project | `error` | the same 5 | 187 | none |

The test project's results are Phase 2 F2 again: four ledger entries cite built-version files under `hw/versions/`, which the copy doesn't hold, so the acceptance digest is refused. The status counts differ by three from Phase 2 (346 against 343 `unknown`, 11 against 14 `not_applicable`). This run didn't find the cause; the test project or the evidence code may have changed since 2026-12-19 (assumption, untested).

## Findings

| # | Severity | Where | Finding |
|---|---|---|---|
| G1 | P2 | `tools/wiring.py:191`, `STUB(bhn-mol-9jv.4)`; `model.build` `STUB(bhn-ktmb)`; `jobs.start` `STUB(bhn-3ca0.1)` | No shipped path can seal a version, so the brief's "on a sealed copy they return a payload" can't be shown through shipped code. The stand-in above shows what the evidence tools return on a sealed copy, and shows nothing about sealing. Not P0 or P1: no honest input is lost or credited falsely. |
| G2 | P3 | `cli/debug.py:23`, `STUB(bhn-mol-rk7c.2)` | `debug call` can't wait for a job's final result, so a job tool such as the seal job would print `pending` on stderr and exit 1 even once `version.seal` ships. `evidence.assess` ran as a sync call on both copies and never answered `pending`. |
| G3 | P3 | spec 011 audit (`.benchhand/logs/audit/<date>.jsonl`) | A call in a project folder writes one audit line (time, call id, tool, arguments digest, status, finding codes, duration, provenance) under `.benchhand/logs/audit/`, so "byte-identical" holds for the record and not for the folder as a whole. 3 lines per copy, no record content. Spec 011 FR-045 requires this write. |
| G4 | P3 | `record.validate` on the migrated test project | The envelope is `ok` with verdict `fail` and exit 1, which is the mapping. A reader of the status alone sees `ok`, so read the verdict as well. The 5 errors are Phase 2 F1's documented hand edits. |
| G5 | P3 | `evidence.assess` and `evidence.digest`, `error` envelopes | The one next action is the same tool, with the reason "fix the named findings". The findings name no edit the user can make, because the mismatches come from the copy having no sealed history. This is the copy, not the tool. |

None of G1 to G5 is P0 or P1, and no code was changed.

## Open stub beads

`git grep -n 'STUB(bhn-' -- packages tools tests` gives 137 lines across 56 beads, most of them other specs'. The `bd` tool wasn't available to this run, so no bead's status was read: each is listed because its marker is still in the code on `main`. These are the ones that spec 007, or the run above, reaches.

| Bead | Where | What the code says |
|---|---|---|
| `bhn-mol-9jv.4` | `tools/wiring.py:191` | `version.seal` is a placeholder body. G1. |
| `bhn-90es` | `tools/wiring.py:69`, `:190` | `version.parts` and the marker for an unbuilt tool. |
| `bhn-mol-rk7c.2` | `cli/debug.py:23`; `packages/benchhand/tests/test_cli_debug_call.py:240` | `debug call` doesn't wait for a job. G2. |
| `bhn-ktmb` | `tools/wiring.py` (10 lines) | `model.build` and the other `model.*` tools and `sdk.describe`: no staged build, so nothing to seal. |
| `bhn-3ca0.1` | `tools/wiring.py` (5 lines) | `jobs.start`, `status`, `result` and `cancel` are `_not_built`. |
| `bhn-i1k9` | `record/rules/criteria_drift.py:56` | The `verification.criteria_drift` message doesn't yet quote both criteria texts through the FR-040 safe-text helper. |
| `bhn-sqtk` | `record/rules/trials.py:86` | `validate` passes `UNSERVED_SEALS`, which reads every seal as absent, so every trial is refused as `trial.identity_unverified`. Neither copy holds a trial, so it didn't show. |
| `bhn-vcmi` | `record/rules/stage_documents.py:121` | The packaged flow is read directly; it moves to `load_flow` once `bhn-fl87` and `bhn-6dy` land. |
| `bhn-9fbb` | `flow/transition.py:91`, `:987`; `flow/next_actions.py:67` | The release step doesn't yet check that a trial due before issue names the exact revision (FR-073). |
| `bhn-cv54` | `record/evidence/assess.py:14` | Stated limit: the assessment still forms a digest after a `packet.invalid` finding, and its reader skips a sources folder that does not read (FR-039). |
| `bhn-dwdc` | `record/evidence/scope.py:24` | Stated limit: the shipped service-scope table is trusted as part of the installed package, with no release-digest check. |
| `bhn-5gsb`, `bhn-ektj` | `tests/test_limit_stubs.py:41`, `:42` | The spec's limit stubs. Only the test names them. |

`bhn-f9nh`, the bead of the three tool bodies, no longer has a marker in `tools/wiring.py`: `record.validate`, `evidence.assess` and `evidence.digest` are built bodies.

## Checklist

- [x] The smoke command ran on a lamp-arm copy and a test-project copy, each migrated as in the Phase 2 gate.
- [x] Each envelope validates against the envelope contract and its payload contract.
- [x] With no sealed version, both evidence tools return `refused` with `evidence.no_version` and the next action `version.seal`.
- [ ] On a sealed copy the evidence tools return a payload: shown only with a stand-in seal, because no shipped path seals (G1).
- [x] Each copy is byte-identical after the run, `.benchhand/logs/audit/` aside (G3).
- [x] This page holds no record content.

## G1 rerun 2026-12-21

Bead `bhn-79vg8`, the deferred item G1 of the Phase 3 gate above. Written 2026-12-21 against `main` at `a74191578`, which holds the `version.seal` tool body (PR #840, bead `bhn-mol-9jv.4`). The run called `record.validate`, `evidence.assess` and `evidence.digest` through spec 011's chain from the installed packages (`uv run benchhand debug call TOOL ARGS --project "$P" --json`) on a copy of a project sealed through `version.seal`. It holds no record content (constitution X): only the public lamp-arm fixture's counts and the finding codes appear here. The phase stays open for the owner's approval.

### What the run used

- **The sealed copy.** It is the project of the spec 003 Phase 3 gate run ([phase-3-version-tools.md](phase-3-version-tools.md)): the lamp-arm fixture, converted as in Phase 2 (`ready`, 10 changed files, 40 files under `design/`), then sealed twice through the chain's `version.seal`. `v1` was sealed in the call, with two check results carried. `v2` was sealed as a job, with none carried. Both seals ran under a labelled stand-in stage check, as `STUB(bhn-ibwg)` leaves no shipped stage check that allows a seal (G6 below). The project was copied again to `$P` before the calls.
- **The staged build.** It came from the staged-build writer and not a kernel, with one placeholder binary for each of the record's 11 part folders. The two check results of `v1` are made up and are not required-check packets (G7 below).
- **The envelope check.** `benchhand_contracts.violations` with the bundled `envelope/envelope.schema.json` for each envelope, and with the schema named in the envelope's own `provenance.contracts.payload.id` for each payload, as in Phase 3 above.
- **The byte check.** `find . -path ./.git -prune -o -path ./.benchhand/logs -prune -o -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum` over `$P`, before and after the calls. The digest is `0cb721e2ad97ba26` both times. With `.benchhand/logs/` in, it changes: the chain appended one audit line for each call (G3 above). The digest of `design/` alone is `3b0777043300f9a9` before and after.

### Commands and exit codes

`debug call` exits by the envelope's status, as in Phase 3 above.

| # | Command | Exit | Envelope |
|---|---|---|---|
| 1 | `cp -R <sealed project> "$P"` | 0 | none |
| 2 | `benchhand debug call record.validate '{}' --project "$P" --json` | 0 | `ok`, verdict `pass` |
| 3 | `benchhand debug call evidence.assess '{}' --project "$P" --json` | 0 | `ok` |
| 4 | `benchhand debug call evidence.digest '{}' --project "$P" --json` | 0 | `ok` |
| 5 | `benchhand debug call evidence.assess '{"version":"v1"}' --project "$P" --json` | 1 | `error` |
| 6 | `benchhand debug call evidence.digest '{"version":"v1"}' --project "$P" --json` | 1 | `error` |
| 7 | `benchhand debug call version.parts '{}' --project "$P" --json` | 0 | `ok` |
| 8 | `benchhand debug call version.seal '{}' --project "$P" --json` | 1 | `refused` |

Commands 3, 4 and 7 name no version, so each resolves the latest sealed version, `v2`, once before any other work.

### Statuses and codes

`Inputs` is the number of files in the envelope's `provenance.inputs`. Every envelope validates against the envelope contract and its payload contract.

| Tool | Version | Status, verdict | Finding codes | Inputs | Payload |
|---|---|---|---|---|---|
| `record.validate` | none | `ok`, `pass` | none | 32 | `{}`, valid against `NoPayload` |
| `evidence.assess` | `v2` | `ok` | none | 97 | valid against the evidence-assessment schema: version `v2`, `build_staleness` `computed`, 167 statuses (all `unknown`), 33 facets, 0 findings, `complete` true, acceptance `formed` |
| `evidence.digest` | `v2` | `ok` | none | 97 | valid against the digest output: an `evidence_sha256` and an inventory of 2 entries |
| `evidence.assess` | `v1` | `error` | `packet.invalid` 2, `evidence.digest_unavailable` 1 (errors) | 101 | none |
| `evidence.digest` | `v1` | `error` | the same 3 | 101 | none |
| `version.parts` | `v2` | `ok` | none | not counted | valid: 11 parts |
| `version.seal` | none | `refused` | `chain.policy.stage_unknown` 1 | not counted | none; next action `flow.guide` |

The `v2` payload counts equal those of the stand-in seal in Phase 3 above: 167 statuses, 33 facets and 2 digest entries. The seal wrote the sealed copy through a shipped body, so G1 is met for both evidence tools on a copy of lamp-arm.

### Findings

| # | Severity | Where | Finding |
|---|---|---|---|
| G6 | P2 | `middleware/policy.py:65`, `STUB(bhn-ibwg)` | The shipped stage check refuses every seal (command 8), so the sealed copy comes from a seal under a stand-in stage check. The seal body, its job and its finaliser are the shipped ones. The stage rules are not shown. G1 is met except for that. |
| G7 | P3 | `version.seal` carry-forward, `evidence.assess` | `v1` carries two check results that the run made up, which are not required-check packets, so both evidence tools refuse `v1` with `packet.invalid` (commands 5 and 6). That is the evidence tools' correct answer to a bad packet, and not a seal defect. `v2` carries none and passes. A real kernel-built version with real check packets isn't run here. |
| G8 | P3 | the real test project | The bead's acceptance also names a copy of the real test record. That record isn't on the host that ran this rerun, so only the lamp-arm copy ran. G1 stays open for the test record until it runs on a host that has it. |

G2 of the first run, `debug call` waiting for a job, still holds (`STUB(bhn-mol-rk7c.2)`): the seal job ran from the storage run's own job service, not from `debug call`. G1 of the first run is resolved for lamp-arm by this rerun, apart from G6 to G8.

### Checklist

- [x] `record.validate`, `evidence.assess` and `evidence.digest` ran through the chain on a copy sealed by `version.seal`.
- [x] `evidence.assess` and `evidence.digest` return `ok` for the latest version, and each envelope validates.
- [x] The regular files of the copy are byte-identical after the calls, with `.benchhand/logs/` and `.git` left out of the check.
- [ ] The same on the real test record: not run, the record isn't on this host (G8).
- [ ] A seal under the shipped stage check: refused until `bhn-ibwg` lands (G6).
- [x] This section holds no record content.
