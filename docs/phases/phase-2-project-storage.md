<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Phase 2: the storage run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-nsrm`, spec 003, `specs/003-project-storage/quickstart.md` scenario 11). Written 2026-12-19 against `main` at `707c9ffc2`, which holds Phase 2 parts B1 to B10 of spec 003 and the swap `bhn-fz5a`. The run used a copy of the test project's record. The original was only read. This page gives commands, exit codes, counts, codes, folder kinds and timings, and no value or line from the record (constitution X).

## Verdict

- **The gate doesn't pass: a clone of the real record copy fails verification.** The record carries its own top-level `.gitignore`. The seal copies it into the record snapshot, where its rules hide most of the snapshot from git. The clone lacks 1,114 of the 1,292 snapshot files, and `version.verify` gives `fail` there. See [Findings](#findings), item 1.
- **Every step before the clone gives the expected outcome on real data.** The storage setup, the staged build, the two staged results, the seal, both verifications of the original, and the edit between them work. So do the commit and the clone.
- **The record copy was converted first.** The test project's record is a prototype `hw/` record. Unconverted, the setup refuses it with `record.version_unsupported`. The run passes `--convert-prototype`, which writes migrate's dry-run changes to `design/` although migrate refuses the assembly record. See [Findings](#findings), item 3.
- **The staged-build writer wrote the build.** Phase 2 has no kernel provider, so no kernel ran. The build holds one text output and one generated binary that the tool makes up.
- **The seal is slower than the plan's estimate, and the estimate assumes a smaller record.** See [Timings](#timings).

## Commands and exit codes

`$D` is a folder from `mktemp -d`. The tool made its own work folder with `mktemp` too.

| # | Command | Exit |
|---|---|---|
| 1 | `rsync -a --exclude versions --exclude checks --exclude releases --exclude .cad <test project>/hw/ "$D/record/"` | 0 |
| 2 | `PYTHONPATH=tools/storage_run uv run python -m storage_run --record-copy "$D/record" --convert-prototype` | 1: `verify-clone` gave an unexpected outcome |
| 3 | `git status --porcelain=v1 --untracked-files=all` in the work folder's repository and in its clone, by hand, since the tool stops before its own `git-status` step | 0 and 0, with 0 entries each |
| 4 | `uv run pytest tests/test_storage_run.py -n 4 -rf` | 0 (8 passed) |
| 5 | `uv run pytest packages/benchhand-core/tests/storage -n 4 -rf` | 0 (858 passed) |
| 6 | `uv run pytest -n 4 -rf` on the tests that convert a prototype record through `record_support.convert`: the migrate, evidence-upgrade, no-`hw/`-write, version-lifecycle, flow-migration and rc2 acceptance tests | 0 (138 passed) |
| 7 | Command 4 with `verify-after-edit` taken out of the tool's step list | 1: `test_every_step_runs_in_order_and_gives_its_expected_outcome` fails |
| 8 | Command 4 with the seal's check of the carried results taken out | 1: `test_a_seal_that_carries_one_result_instead_of_two_stops_the_run_at_the_seal` fails |
| 9 | `uvx slopvac lint docs/phases/phase-2-project-storage.md --format json` | 0, 0 errors |
| 10 | `mise x -- just hooks` | 0 |
| 11 | `rm -r` of `$D` and of the tool's work folder, by their exact paths | 0 |

The brief's smoke command names neither `PYTHONPATH` nor the flag. The tool needs `PYTHONPATH=tools/storage_run`, as `chain_run` does, because it isn't installed or packaged. Without `--convert-prototype`, command 2 stops at `setup` with `record.version_unsupported`. `just check` runs in CI on the pull request.

Command 2 ran twice, with the same outcomes. The first run, on a cold file cache, gave the [first-run timings](#timings). The output below is from the second.

## The tool

`tools/storage_run/` is a dev tool, modelled on `tools/chain_run/`. It runs these steps in order and stops at the first one whose outcome isn't the expected one:

1. `copy`: the record copy becomes `design/` of a new project. With `--convert-prototype`, `convert` takes its place. It writes the record with migrate's dry-run changes, which is the copy rule `record_support.convert` follows, and prints migrate's status, the change count and each refusal's code and path. That rule now lives in `tools/storage_run/storage_run/convert.py`, and the tests' `record_support.convert` calls it.
2. `repository`: `git init` on `main`, then a first commit.
3. `setup`: the storage setup entry point, `storage.project_setup.setup`. Expected: a `SetupResult`.
4. `build`: a staged build by `BuildWriter`, one text output and one generated binary. Expected: a build digest.
5. `result-1` and `result-2`: two staged check results of that build, by `write_staged_result`.
6. `seal`: expected `v1` of that build, with both results carried, none left out, and the staged build removed.
7. `verify`: `version.verify` of `v1` through the shipped registry, wiring and chain. Expected: status `ok`, verdict `pass`, and no finding from the storage service's own verification.
8. `edit`: a line appended to the product record. Expected: its sealed snapshot unchanged.
9. `verify-after-edit`: as `verify`.
10. `commit`: what git offers under `.benchhand/`, then a commit. Expected: nothing outside `sealed/` and the two managed files.
11. `clone`: `git clone`. Expected: the sealed manifest in the clone.
12. `verify-clone`: `version.verify` in the clone. Expected: status `ok`, and every storage finding a `version.bytes_absent` info; then the verdict is `not_assessed`, else `pass`.
13. `git-status`: expected no entry in either repository.

Each verify step also runs `verify_version_bundles` itself and counts its findings by code, severity and folder kind. On a large record the envelope is cut to the chain's fallback result, which holds none of the storage findings (Findings, item 2), so the steps judge those counts.

`tests/test_storage_run.py` runs the tool on small synthetic records under `tmp_path`. It checks the exact step list and each outcome, and the stop when a result goes missing, a sealed byte changes, or the record's own `.gitignore` hides a snapshot folder. It also checks a prototype record with and without the flag, and the exit codes. Commands 7 and 8 show that the test fails when a step is skipped and when the seal's check is loosened.

## Outcomes on the record copy

The copy holds 1,298 files. 1,292 of them are record files to the snapshot; the hashing skips the other 6, all `.DS_Store` files, as junk.

| Step | Outcome | Expected |
|---|---|---|
| convert | migrate `refused`: 67 changes, 1 refusal, `record.schema` on `design/assembly.yaml`; 1,292 record files in `design/` | yes |
| repository | a first commit on `main` | yes |
| setup | set up, `ignores.restored` | yes |
| build | a build digest | yes |
| result-1, result-2 | each staged, and carried in the state database | yes |
| seal | `v1`, 2 carried, 0 not carried, 1 staged build removed, 1,292 inputs read, no finding | yes |
| verify | status `ok`, verdict `pass`, no storage finding; the envelope holds `chain.result.over_bound` and `chain.provenance.stamp_saved` and no bundle | yes |
| edit | one record file changed; its sealed snapshot unchanged | yes |
| verify-after-edit | as `verify` | yes |
| commit | git offered 188 paths under `.benchhand/`: 178 record snapshot files, 0 of 1 generated binary, 0 outside `sealed/` and the managed files | yes, by the step's rule; but see Findings, item 1 |
| clone | the sealed manifest is in the clone | yes |
| verify-clone | status `ok`, verdict `fail`; storage findings: 1 `version.bytes_absent` info (the generated binary), and `version.file_missing` errors on 702 files in drawings, 358 in motion and 54 in renders | **no** |
| git-status | not run by the tool; by hand, 0 entries in each repository | yes |

Git tracks only 178 files of the design record itself too, because the record's own rules ignore those folders.

## Timings

The plan's performance goals are estimates (`specs/003-project-storage/plan.md`, Performance Goals). The second run ran on a warm file cache. The first run ran just after a fresh copy.

| Step | Plan estimate | Second run | First run |
|---|---|---|---|
| convert (two copies of the record and migrate's dry run) | none | 7.8 s | 25.9 s |
| repository (`git add` and commit of the copy) | none | 0.9 s | 5.2 s |
| setup | none | 0.14 s | 0.44 s |
| build (the writer hashes `design/` at start and at completion) | none | 2.4 s | 12.2 s |
| each staged result | none | 0.04 to 0.05 s | 0.04 to 0.06 s |
| seal | under 2 s, for a lamp-arm-sized record with about 400 outputs | **17.4 s** | **31.5 s** |
| `version.verify` call on the original | under 1 s | **1.33 s and 1.23 s** | **4.17 s and 3.14 s** |
| `version.verify` call in the clone (1,114 files missing, so less hashed) | under 1 s | 0.39 s | 0.74 s |
| commit, clone | none | 0.6 s, 0.4 s | 1.6 s, 1.5 s |
| the whole tool | none | 35 s | 88 s |

Neither goal is met, and neither is a fair test of its estimate. The copy holds about 1.1 GB in 1,292 record files, against lamp-arm's 41. The seal hashes the record and copies it into the snapshot. Its time grows with the bytes sealed, as research R3 expects. The tool doesn't measure the database open or the lock goals; the storage tests and the API test cover those.

## Findings

1. **A record's own `.gitignore` hides its sealed snapshot from git (FR-026 to FR-031, SC-002, SC-003).** The test project's record has a top-level `.gitignore` with anchored rules that ignore three folder kinds: drawings, renders, and versioned folders under motion. The seal copies it into `.benchhand/sealed/versions/v1/record/`. There its rules apply below the snapshot. A deeper `.gitignore` overrides a parent's rule in git, so the managed rule that tracks every file under `sealed/versions/*/record/` loses. Git offers 178 of the 1,292 snapshot files. The clone lacks the other 1,114, and `version.verify` fails there with `version.file_missing`. The storage tests don't catch this, because no fixture carries a `.gitignore` in its record. A fix needs a design choice, such as leaving git's control files out of the snapshot or tracking the snapshot some other way, so this run doesn't make one. `tests/test_storage_run.py` reproduces the failure on a synthetic record.
2. **On a large record, `version.verify`'s envelope can't say why it failed.** With 1,292 record files, the result is over its size bound (`chain.result.over_bound`), and the provenance stamp is saved apart (`chain.provenance.stamp_saved`). The fallback result holds the verdict, but no bundle and none of the storage findings. In the clone the envelope says `fail` and gives no `version.file_missing`. The saved result holds the rest, through `result.retrieve` (spec 011). Whether a verify result should name its failures within the bound is a question for specs 003 and 011.
3. **The test project's record doesn't migrate cleanly (ADR-0021).** Migrate's dry run refuses `design/assembly.yaml` with `record.schema`: its `bench` operations lack the `sub_build` key that `bench` now requires. That is the hand edit `docs/phases/phase-2-assembly-kinds.md` foresaw, a record-format gap outside storage. The storage steps ran on the converted copy. No storage step parses the assembly record. The build and the seal read its bytes like every other record file, to hash and snapshot them.
4. **The seal and verify timings miss the plan's estimates** on a record of 1.1 GB. See [Timings](#timings).

No storage code was changed by this gate.

## Open stubs

`git grep -n "STUB(bhn-" -- packages tools`, for the storage area:

- `packages/benchhand-core/src/benchhand_core/storage/collection.py:243`, `bhn-t5xe`: part sourcing supplies the sealed files of borrowed library parts to the collection. The Phase 4 gate runs the collection with a borrowed part.
- `packages/benchhand-core/src/benchhand_core/tools/wiring.py:138`, `bhn-90es`: `version.parts` is a placeholder.
- `packages/benchhand-core/src/benchhand_core/tools/wiring.py:139`, `bhn-mol-9jv.4`: `version.seal` is a placeholder. The Phase 3 gate runs `version.parts` and `version.seal` through the chain.

## Not covered

- **One real record on one machine.** The record sets no storage choice, so the default `ignored` held, and the `lfs` choice wasn't run. Its STEP files sit in two folder kinds, manufacturing and motion. The clone verified those in manufacturing. Those in motion's ignored folders are among the missing files of Findings, item 1.
- **Collection, the state database's loss and the kill and race cases** (quickstart scenarios 6 to 8) aren't in the tool. The storage suite (command 5) and the API test cover them on the lamp-arm fixture.
- **The tool stops at the first unexpected outcome**, so its own `git-status` step didn't run; command 3 stands in for it.
