<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Phase 2: the storage run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-nsrm`, spec 003, `specs/003-project-storage/quickstart.md` scenario 11). Written 2026-12-19 against `main` at `707c9ffc2`, which holds Phase 2 parts B1 to B10 of spec 003 and the swap `bhn-fz5a`. The run used a copy of the test project's record. The original was only read. This page gives commands, exit codes, counts, codes and timings, and no value or line from the record (constitution X).

## Verdict

- **The gate doesn't pass: a clone of the real record copy fails verification.** Nested ignore rules in the record hid snapshot files: the seal copies them into the record snapshot, where they hide most of the snapshot from git. The clone lacks 1,114 of the 1,292 snapshot files, and `version.verify` gives `fail` there. See [Findings](#findings), item 1.
- **Every step before the clone gives the expected outcome on real data.** The storage setup, the staged build, the two staged results, the seal, both verifications of the original, and the edit between them work. So do the commit and the clone.
- **The record copy was converted first.** The test project's record is a prototype `hw/` record. Unconverted, the setup refuses it with `record.version_unsupported`. The run passes `--convert-prototype`, which writes migrate's dry-run changes to `design/` although migrate refused the assembly record on schema validation. See [Findings](#findings), item 3.
- **The staged-build writer wrote the build.** Phase 2 has no kernel provider, so no kernel ran. The build holds one text output and one generated binary that the tool makes up.
- **The seal is slower than the plan's estimate, and the estimate assumes a smaller record.** See [Timings](#timings).

## Commands and exit codes

`$D` is a folder from `mktemp -d`. The tool made its own work folder with `mktemp` too.

| # | Command | Exit |
|---|---|---|
| 1 | `rsync -a --exclude versions --exclude checks --exclude releases --exclude .cad <test project>/hw/ "$D/record/"` | 0 |
| 2 | `PYTHONPATH=tools/storage_run uv run python -m storage_run --record-copy "$D/record" --convert-prototype` | 1: `verify-clone` gave an unexpected outcome |
| 3 | `git status --porcelain=v1 --untracked-files=all` in the work folder's repository and in its clone, by hand, since the tool stops before its own `git-status` step | 0 and 0, with 0 entries each |
| 4 | `uv run pytest tests/test_storage_run.py -n 4 -rf` | 0 (25 passed) |
| 5 | `uv run pytest packages/benchhand-core/tests/storage -n 4 -rf` | 0 (858 passed) |
| 6 | `uv run pytest -n 4 -rf` on the 9 test files that import `record_support` | 0 (340 passed) |
| 7 | Command 4 with `verify-after-edit` moved before `edit` in the tool's step list | 1: `test_every_step_runs_in_order_and_gives_its_expected_outcome` fails |
| 8 | Command 4 with each check of [the tool](#the-tool) taken out, one at a time. The checks: those of the first fix round that remain, the carried list, the check binding and the storage-choice stop. Also the cut reply's status and verdict, and its payload findings | 1 each: the test of that check fails |
| 9 | `uvx slopvac lint docs/phases/phase-2-project-storage.md --format json` | 0, 0 errors |
| 10 | `mise x -- just hooks` | 0 |
| 11 | `rm -r` of `$D` and of the tool's work folder, by their exact paths | 0 |

The brief's smoke command names neither `PYTHONPATH` nor the flag. The tool needs `PYTHONPATH=tools/storage_run`, as `chain_run` does, because it isn't installed or packaged. Without `--convert-prototype`, command 2 stops at `setup` with `record.version_unsupported`. `just check` runs in CI on the pull request.

Command 2 ran twice, with the same outcomes. The first run, on a cold file cache, gave the [first-run timings](#timings). The output below is from the second.

## The tool

`tools/storage_run/` is a dev tool, modelled on `tools/chain_run/`. It runs these steps in order and stops at the first one whose outcome isn't the expected one:

1. `copy`: the record copy becomes `design/` of a new project. With `--convert-prototype`, `convert` takes its place. It writes the record with migrate's dry-run changes, even under a migrate refusal, and prints migrate's status, the change count and each refusal's code and path. That copy rule now lives in `tools/storage_run/storage_run/convert.py`. The tests' `record_support.convert` calls it without the opt-in to a refused conversion, so a refusal there still fails the test before anything is written.
2. `repository`: `git init` on the record's `storage.main_line`, or `main` when it records none, then a first commit.
3. `setup`: the storage setup entry point, `storage.project_setup.setup`. Expected: a `SetupResult`. The tool checks only the default `ignored` storage choice, so a record that sets `lfs` or `git` stops here with `storage_run checks only the ignored storage choice`, and the tool exits 1.
4. `build`: a staged build by `BuildWriter`, one text output and one generated binary. Expected: a build digest.
5. `result-1` and `result-2`: two staged check results of that build, by `write_staged_result`. Expected: each carried in the state database; else the step prints the writer's finding codes.
6. `seal`: the step first takes the sha256 of every record file, build output and staged result file. Expected: `v1` of that build, with both results carried, none left out, and the staged build removed. The version manifest must list exactly the staged inventory, and its `carried` list must name the staged results by kind and subject, sorted (FR-072). Each carried result's manifest and published bytes must match its staged result, and its `version_manifest_sha256` must be the sha256 of the published version manifest.
7. `verify`: `version.verify` of `v1` through the shipped registry, wiring and chain. Expected: status `ok`, verdict `pass`, and no finding from the storage service's own verification, with each bundle `pass`.
8. `edit`: a line appended to the product record. Expected: its sealed snapshot unchanged.
9. `verify-after-edit`: as `verify`.
10. `commit`: a commit, then `git ls-files` under `.benchhand/`. Expected: nothing outside `sealed/` and the two managed files; every record snapshot file and all other sealed text that the manifests list is tracked; the generated binaries are untracked, as `ignored` says.
11. `clone`: `git clone`. Expected: the sealed manifest in the clone.
12. `verify-clone`: `version.verify` in the clone. Expected: status `ok`, verdict `not_assessed`, and exactly one `version.bytes_absent` info on each generated binary's path, the version bundle `not_assessed` and each check bundle `pass`.
13. `git-status`: expected no entry in either repository.

Each verify step also runs `verify_version_bundles` itself and judges its result. A whole envelope must give the same bundle paths, bundle verdicts and findings, by code and path, as that result. A large record's envelope holds `chain.result.over_bound` and is cut to the chain's fallback result, which holds none of the storage findings (Findings, item 2). The tool credits a cut envelope with its status and verdict only, which must equal those the storage service's result gives, and judges the bundles and findings by that result alone. Any payload finding a cut envelope shows, by code and path, must still be in that result.

`tests/test_storage_run.py` runs the tool on small synthetic records under `tmp_path`. It checks a step order of its own and each outcome. It also checks the stop at each failure a check exists for:

- a result goes missing or can't be carried;
- the seal publishes other than what was staged, drops its `carried` list, binds a check to another version manifest, or a sealed byte changes;
- the record's own ignore rules hide a snapshot file;
- a binary is tracked under `ignored`, or is present in the clone;
- a whole envelope disagrees with the storage service, or a cut one gives another verdict or shows a finding the service doesn't give;
- the record sets `lfs` or `git`.

It also checks a cut reply, a record with its own main line, a prototype record with and without the flag, a refused conversion with and without the opt-in, and the exit codes. Commands 7 and 8 show that each check's test fails without it.

## Outcomes on the record copy

This run used the tool at `e3c69397`, before the `commit`, `seal`, result and verify steps checked what [the tool](#the-tool) now lists. By the new `commit` rule, the run would stop at `commit` on its 1,114 untracked snapshot files; it wasn't rerun.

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
| verify-clone | status `ok`, verdict `fail`; storage findings: 1 `version.bytes_absent` info (the generated binary), and `version.file_missing` errors on 1,114 files | **no** |
| git-status | not run by the tool; by hand, 0 entries in each repository | yes |

Git tracks only 178 files of the design record itself too, because the same ignore rules apply there.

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

1. **Nested ignore rules in the record hide its sealed snapshot from git (FR-026 to FR-031, SC-002, SC-003).** Nested ignore rules in the record hid snapshot files. The seal copies them into `.benchhand/sealed/versions/v1/record/`, where they apply below the snapshot. A deeper ignore file overrides a parent's rule in git, so the managed rule that tracks every file under `sealed/versions/*/record/` loses. Git offers 178 of the 1,292 snapshot files. The clone lacks the other 1,114, and `version.verify` fails there with `version.file_missing`. The storage tests don't catch this, because no fixture carries an ignore file in its record. A fix needs a design choice, such as leaving git's control files out of the snapshot or tracking the snapshot some other way, so this run doesn't make one. `tests/test_storage_run.py` reproduces the failure on a synthetic record.
2. **On a large record, `version.verify`'s envelope can't say why it failed.** With 1,292 record files, the result is over its size bound (`chain.result.over_bound`), and the provenance stamp is saved apart (`chain.provenance.stamp_saved`). The fallback result holds the verdict, but no bundle and none of the storage findings. In the clone the envelope says `fail` and gives no `version.file_missing`. The saved result holds the rest, through `result.retrieve` (spec 011). Whether a verify result should name its failures within the bound is a question for specs 003 and 011.
3. **The test project's record doesn't migrate cleanly (ADR-0021).** Migrate refused the assembly on schema validation: its dry run refuses `design/assembly.yaml` with `record.schema`. That is the hand edit `docs/phases/phase-2-assembly-kinds.md` foresaw, a record-format gap outside storage. The storage steps ran on the converted copy. No storage step parses the assembly record. The build and the seal read its bytes like every other record file, to hash and snapshot them.
4. **The seal and verify timings miss the plan's estimates** on a record of 1.1 GB. See [Timings](#timings).

No storage code was changed by this gate.

## Open stubs

`git grep -n "STUB(bhn-" -- packages tools`, for the storage area:

- `packages/benchhand-core/src/benchhand_core/storage/collection.py:243`, `bhn-t5xe`: part sourcing supplies the sealed files of borrowed library parts to the collection. The Phase 4 gate runs the collection with a borrowed part.
- `packages/benchhand-core/src/benchhand_core/tools/wiring.py:138`, `bhn-90es`: `version.parts` is a placeholder.
- `packages/benchhand-core/src/benchhand_core/tools/wiring.py:139`, `bhn-mol-9jv.4`: `version.seal` is a placeholder. The Phase 3 gate runs `version.parts` and `version.seal` through the chain.

## Not covered

- **One real record on one machine.** The record sets no storage choice, so the default `ignored` held. The tool stops at `setup` under `lfs` and `git`, so neither was run.
- **Collection, the state database's loss and the kill and race cases** (quickstart scenarios 6 to 8) aren't in the tool. The storage suite (command 5) and the API test cover them on the lamp-arm fixture.
- **The tool stops at the first unexpected outcome**, so its own `git-status` step didn't run; command 3 stands in for it.
