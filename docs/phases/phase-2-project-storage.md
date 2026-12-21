<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Phase 2: the storage run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-nsrm`, spec 003, `specs/003-project-storage/quickstart.md` scenario 11). Written 2026-12-19 against `main` at `707c9ffc2`, which holds Phase 2 parts B1 to B10 of spec 003 and the swap `bhn-fz5a`. The run used a copy of the test project's record. The original was only read. The gate was rerun the same day on `impl/bhn-nsrm`, after `main` was merged and option A was built, and again after the last review round on option A (fix 4, on top of `d71642048`); the outcomes and timings below are the last rerun's. This page gives commands, exit codes, counts, codes and timings, and no value or line from the record (constitution X).

## Verdict

- **The gate rerun passes: all 14 steps of the tool give the expected outcome on the real record copy**, the clone's verification included. The rerun ran on 2026-12-19 after `main` was merged into `impl/bhn-nsrm` and the owner's option A was built. See [Outcomes](#outcomes-on-the-record-copy).
- **The owner chose option A on 2026-12-19.** A file that the record's own ignore rules (a `.gitignore` inside `design/`) exclude is not part of the record. The seal's snapshot and setup's tracking check leave it out, and the seal's record-changed comparisons ignore it on both sides, the build's inputs included. Git names the deciding rule (`git check-ignore --no-index --verbose`). In and outside git alike, the record's own `.gitignore` files are judged alone in an isolated scratch repository, so the snapshot is the same in and outside git (FR-017). Only a file the record reader never opens may be left out: a record rule that excludes a record document refuses setup and the seal with `ignores.record_document_ignored`. FR-071's `ignores.shadowed` still applies to a rule outside the record that hides `.benchhand/` or the sealed copy. Spec 003 FR-015, FR-019 and FR-071 and `data-model.md` record the decision.
- **Before option A, the rerun refused at the seal** with `ignores.shadowed`, from a folder rule in the record's top `.gitignore`. The first run, before `main` placed the record's rule files in the tracking check, had sealed every file and failed in the clone. See [Findings](#findings), item 1.
- **The record copy was converted first.** The test project's record is a prototype `hw/` record. Unconverted, the setup refuses it with `record.version_unsupported`. The run passes `--convert-prototype`, which writes migrate's dry-run changes to `design/` although migrate refused one file. See [Findings](#findings), item 3.
- **The staged-build writer wrote the build.** Phase 2 has no kernel provider, so no kernel ran. The build holds one text output and one generated binary that the tool makes up.
- **The seal now meets the plan's estimate, on a record larger than the one it assumes.** See [Timings](#timings).

## Commands and exit codes

`$D` is a folder from `mktemp -d`. The tool made its own work folder with `mktemp` too.

| # | Command | Exit |
|---|---|---|
| 1 | `rsync -a --exclude versions --exclude checks --exclude releases --exclude .cad <test project>/hw/ "$D/record/"` | 0 |
| 2 | `PYTHONPATH=tools/storage_run uv run python -m storage_run --record-copy "$D/record" --convert-prototype`, run twice | 0 and 0: `all 14 steps gave the expected outcome` |
| 3 | `uv run --all-packages pytest tests/test_storage_run.py -n 4` | 0 (26 passed) |
| 4 | `uv run pytest tests/storage tests/env -n 4` in `packages/benchhand-core` | 0 (1,168 passed, 2 skipped) |
| 5 | The tests of the last review round on the source of `d71642048` | each fails |
| 6 | Earlier round, not rerun: `uv run pytest -n 4 -rf` on the 9 test files that import `record_support` | 0 (340 passed) |
| 7 | Earlier round, not rerun: command 3 with `verify-after-edit` moved before `edit` in the tool's step list | 1: `test_every_step_runs_in_order_and_gives_its_expected_outcome` fails |
| 8 | Earlier round, not rerun: command 3 with each check of [the tool](#the-tool) taken out, one at a time. The checks: those of the first fix round that remain, the carried list, the check binding and the storage-choice stop. Also the cut reply's status and verdict, and its payload findings | 1 each: the test of that check fails |
| 9 | `uvx slopvac lint docs/phases/phase-2-project-storage.md --format json` | 0, 0 errors |
| 10 | `mise x -- just hooks` | 0 |
| 11 | `rm -r` of `$D` and of the tool's work folders, by their exact paths | 0 |

The brief's smoke command names neither `PYTHONPATH` nor the flag. The tool needs `PYTHONPATH=tools/storage_run`, as `chain_run` does, because it isn't installed or packaged. Without `--convert-prototype`, command 2 stops at `setup` with `record.version_unsupported`. `just check` runs in CI on the pull request.

Command 2 ran twice, with the same outcomes. The first run, just after a fresh copy, gave the [first-run timings](#timings). The output below is from the second.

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
- the record's own ignore rules exclude a folder, which the seal leaves out while every step passes;
- a binary is tracked under `ignored`, or is present in the clone;
- a whole envelope disagrees with the storage service, or a cut one gives another verdict or shows a finding the service doesn't give;
- the record sets `lfs` or `git`.

It also checks a cut reply, a record with its own main line, a prototype record with and without the flag, a refused conversion with and without the opt-in, and the exit codes. Commands 7 and 8 show that each check's test fails without it.

## Outcomes on the record copy

This rerun used the tool and the storage code at the head of `impl/bhn-nsrm` with option A built.

The copy holds 1,298 files. 1,292 of them are record files in `design/`; the hashing skips the other 6, all `.DS_Store` files, as junk. The record's own ignore rules exclude 1,114 of the 1,292, so the snapshot holds 178.

| Step | Outcome | Expected |
|---|---|---|
| convert | migrate `refused`: 68 changes, 1 refusal, `migrate.copy_too_large` on a motion result file; 1,292 record files in `design/` | yes |
| repository | a first commit on `main` | yes |
| setup | set up, `ignores.restored` | yes |
| build | a build digest | yes |
| result-1, result-2 | each staged, and carried in the state database | yes |
| seal | `v1`, 2 carried, 0 not carried, 1 staged build removed, 178 inputs read, no finding; published as staged | yes |
| verify | status `ok`, verdict `pass`, no storage finding; the envelope holds `chain.result.over_bound` and `chain.provenance.stamp_saved` and no bundle | yes |
| edit | one record file changed; its sealed snapshot unchanged | yes |
| verify-after-edit | as `verify` | yes |
| commit | git tracks 188 paths under `.benchhand/`: 178 of 178 record snapshot files, 7 of 7 other sealed text files, 0 of 1 generated binary, 0 outside `sealed/` and the managed files | yes |
| clone | the sealed manifest is in the clone | yes |
| verify-clone | status `ok`, verdict `not_assessed`; storage findings: 1 `version.bytes_absent` info, on the generated binary | yes |
| git-status | 0 entries in each repository | yes |

## Timings

The plan's performance goals are estimates (`specs/003-project-storage/plan.md`, Performance Goals). The first run ran just after a fresh copy. The second ran on a warm file cache.

| Step | Plan estimate | Second run | First run |
|---|---|---|---|
| convert (two copies of the record and migrate's dry run) | none | 27.9 s | 12.3 s |
| repository (`git add` and commit of the copy) | none | 0.9 s | 0.9 s |
| setup | none | 0.45 s | 0.50 s |
| build (the writer hashes `design/` at start and at completion) | none | 2.2 s | 2.3 s |
| each staged result | none | 0.03 to 0.04 s | 0.03 to 0.04 s |
| seal | under 2 s, for a lamp-arm-sized record with about 400 outputs | 1.7 s | 1.6 s |
| `version.verify` call on the original | under 1 s | 0.16 s and 0.13 s | 0.15 s and 0.10 s |
| `version.verify` call in the clone | under 1 s | 0.16 s | 0.12 s |
| commit, clone | none | 0.6 s, 0.4 s | 0.5 s, 0.4 s |
| the whole tool | none | 36 s | 21 s |

Both goals are met. The seal goal isn't a fair test of its estimate: the seal walks and asks git about all 1,292 record files, and the 178 it seals are over 4 times lamp-arm's 41. The second run's convert step took three times the first's, and the whole tool 36 s; the other steps took about as long in both runs. Before option A it sealed every file, about 1.1 GB, in 17.4 s on a warm cache. The tool doesn't measure the database open or the lock goals; the storage tests and the API test cover those.

## Findings

1. **Resolved by option A. Nested ignore rules in the record hid its sealed snapshot from git (FR-026 to FR-031, SC-002, SC-003).** Nested ignore rules in the record hid snapshot files. The seal copies them into `.benchhand/sealed/versions/v1/record/`, where they apply below the snapshot. A deeper ignore file overrides a parent's rule in git, so the managed rule that tracks every file under `sealed/versions/*/record/` loses. Git offers 178 of the 1,292 snapshot files. The clone lacks the other 1,114, and `version.verify` fails there with `version.file_missing`. The storage tests don't catch this, because no fixture carries an ignore file in its record. Once `main` placed the record's rule files in the tracking check, the seal refused instead, with `ignores.shadowed`. The owner's option A, of 2026-12-19, leaves a file the record's own rules exclude out of the record: those files weren't tracked in the design record either. `tests/test_storage_run.py` runs a synthetic record with such a folder through every step.
2. **On a large record, `version.verify`'s envelope can't say why it failed.** With 1,292 record files, the result is over its size bound (`chain.result.over_bound`), and the provenance stamp is saved apart (`chain.provenance.stamp_saved`). The fallback result holds the verdict, but no bundle and none of the storage findings. In the clone the envelope says `fail` and gives no `version.file_missing`. The saved result holds the rest, through `result.retrieve` (spec 011). Whether a verify result should name its failures within the bound is a question for specs 003 and 011.
3. **The test project's record doesn't migrate cleanly (ADR-0021).** In the first run, migrate refused the assembly on schema validation with `record.schema`. That is the hand edit `docs/phases/phase-2-assembly-kinds.md` foresaw, a record-format gap outside storage. In this rerun, on the merged `main`, the one refusal is `migrate.copy_too_large` on a motion result file instead. The storage steps ran on the converted copy. No storage step parses the assembly record. The build and the seal read its bytes like every other record file, to hash and snapshot them.
4. **Resolved. The seal timing missed the plan's estimate** in the first rerun, at 3.0 s and 3.5 s; the last rerun's seal took 1.6 s and 1.7 s. See [Timings](#timings).

Option A changed the seal, setup's tracking check, `ignores.record_ignored` and the probe runner, which now takes the paths `git check-ignore --stdin` reads. The last review round added the refusal of an excluded record document, the refusal of a build input key that isn't a relative path below `design/`, and the isolated scratch repository in both modes.

## Open stubs

`git grep -n "STUB(bhn-" -- packages tools`, for the storage area:

- `packages/benchhand-core/src/benchhand_core/storage/collection.py:243`, `bhn-t5xe`: part sourcing supplies the sealed files of borrowed library parts to the collection. The Phase 4 gate runs the collection with a borrowed part.
- `packages/benchhand-core/src/benchhand_core/tools/wiring.py:138`, `bhn-90es`: `version.parts` is a placeholder.
- `packages/benchhand-core/src/benchhand_core/tools/wiring.py:139`, `bhn-mol-9jv.4`: `version.seal` is a placeholder. The Phase 3 gate runs `version.parts` and `version.seal` through the chain.

## Not covered

- **One real record on one machine.** The record sets no storage choice, so the default `ignored` held. The tool stops at `setup` under `lfs` and `git`, so neither was run.
- **Collection, the state database's loss and the kill and race cases** (quickstart scenarios 6 to 8) aren't in the tool. The storage suite (command 4) and the API test cover them on the lamp-arm fixture.
