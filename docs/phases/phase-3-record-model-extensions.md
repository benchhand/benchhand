# Phase 3: record model extensions review gate

Status: gate run done on 2026-12-20 against `main` at `bebf5d85b`. It waits for the owner's review. The run changes no product code.

The final review gate of spec 005 (`specs/005-record-model-extensions`) is bead `bhn-bohp`. It calls the three profile tools through spec 011's chain with `benchhand debug call` on a copy of a real record, and checks that the one recording wrote one decision and left the source untouched.

The record is the public lamp-arm fixture (`reference/examples/lamp-arm`), converted to `record_version 3` as Phase 2 of spec 007 did. The test project's record isn't part of this run. The page names no part number, step id, file name or value of the record (constitution X): it gives counts, tool names, finding codes and hashes.

## Verdict

- **All three smoke commands ran and returned `ok`.** `project.questions`, `project.check_profile` and `project.record_profile` each returned an `ok` envelope. `bhn-li5a` is closed, so the bead's smoke commands ran as written and the fallback test wasn't needed.
- **`check_profile` exits 1 before the recording and 0 after.** Its envelope status is `ok` both times. The verdict is in the payload: `fail` before (`profile.not_asked`, error, and `profile.storage_superseded`, warning), `pass` after with no finding. Spec 009 FR-048 maps `ok` with a `fail` verdict to exit 1.
- **The recording wrote exactly one decision.** One new decision file appeared, `product.yaml` changed, and no other file of `design/` changed. The source fixture is byte-identical before and after.
- **Each stamp lists FR-078's inputs that this record has.** The one it doesn't have is the FEA case files: lamp-arm holds none, so that input is untested ([G2](#gate-findings)).
- **`just check` exited 0.** All 19 recipes reported `ok` on the first run, so no flaky-test rerun was needed.
- **No product code was changed.** Nothing failed that needed a fix.

## How the copy was made

1. `reference/examples/lamp-arm` was hashed, then copied with `cp -R` into a `mktemp -d -p /local/home/sjors/dev/wt/bohp` folder (51 files).
2. The copy went through migrate's dry run as in Phase 2 of spec 007: `service._plan`, then `inventory.copy_for_validation` with each change's `after` text. `migrate()`'s write is refused (`migrate.deprecated`), so the dry run's validation copy is the converted record. The dry run was `ready`, from version 2, with 10 changed files and 0 findings. The converted project holds 40 files under `design/`.
3. `design/` of the converted project was hashed before the first call.
4. The calls ran with `--project` on the converted project, from the repository root. `answers.json` was written outside the project.

The scripts were scratch and aren't committed.

An earlier trial copy ran the same three calls with a different answer set. It is not counted below. See [G4](#gate-findings).

## The answers

`answers.json` settles all 13 applicable fields: 10 by accepted default and 3 by a value:

| Field kind | How settled | Count |
| --- | --- | --- |
| FEA, orientation, overhang, bridge, minimum wall, minimum feature, warp, cosmetic faces, print-in-place, sealed binaries | `accepted_default` | 10 |
| stack-up, critique, supports | `value` | 3 |

The two print-in-place clearances don't apply, because print-in-place isn't offered, so the file leaves them out.

## Commands and exit codes

Each command ran from the repository root as `uv run benchhand debug call TOOL INPUT --project <converted copy> --json`.

| # | Tool | Exit | Status | Verdict | Findings |
| --- | --- | --- | --- | --- | --- |
| 1 | `project.questions '{}'` | 0 | `ok` | none | none |
| 2 | `project.check_profile '{}'` | 1 | `ok` | `fail` | `profile.not_asked` (error) 1, `profile.storage_superseded` (warning) 1 |
| 3 | `project.record_profile "$(cat answers.json)"` | 0 | `ok` | none | none |
| 4 | `project.check_profile '{}'`, an extra call after the recording | 0 | `ok` | `pass` | none |

Command 4 isn't one of the bead's three. It ran to show the profile that command 3 wrote passes its own check.

The findings of command 2 sit in the payload, not in the envelope's `findings`, which is empty for every call.

### What each result held

- **`project.questions`:** 8 questions, all applicable, with the fields each fills and each field's default. Question 4 (the printer) fills no field. Question 7's two print-in-place clearances read `applies: false` with the reason `print_in_place_not_offered`.
- **`project.check_profile` before:** the lamp-arm record predates the profile. It holds the old yes or no for storage and no `storage.sealed_binaries`, so FR-008 and FR-087 fire.
- **`project.record_profile`:** the payload names the new decision (the next free id) and one `asked` entry for each of the 13 fields written: 3 `user` and 10 `asked-accepted-default`. The envelope has no next action and `warm_reason` "no provider ran".
- **`project.check_profile` after:** `pass`, no finding.

## Provenance stamps

Every stamp holds `tool`, `benchhand_version`, `contracts` (the input and payload ids with version `0.1.0`), `arguments_sha256`, `inputs` (a path and a sha256 for each file), `providers` (empty) and `cached` (false).

| Call | Inputs | Breakdown |
| --- | --- | --- |
| `project.questions` | 26 | `product.yaml` 1, `part.yaml` 11, decisions 6, requirements 1, interfaces 1, assembly 1, BOM 1, verification matrix 1, manufacturing documents 3 |
| `project.check_profile` before | 26 | the same 26 paths |
| `project.record_profile` | 26 | the same 26 paths |
| `project.check_profile` after | 28 | the 26, plus the new decision, plus `.benchhand/record-txn/generation` |

Checked against FR-078:

- **`product.yaml`, each part file, the requirements and the interfaces:** listed by all four calls. All 11 `part.yaml` files are there.
- **The cited decision:** listed after the recording (the new decision is one of the 7 decision files in the last stamp). Before it, the profile cites none.
- **`project.record_profile`'s earlier bytes:** the recording rewrites `product.yaml`. Its stamp lists `product.yaml` with the sha256 of the bytes before the write, and the stamp of command 4 lists the sha256 after. Every one of the 26 paths in the recording's stamp carries the hash the file held before the run. The decision index is neither read nor rewritten, and isn't listed.
- **The FEA case files:** none. lamp-arm holds no FEA case file, so the rule isn't exercised here.
- **Beyond FR-078's list:** each stamp also names the assembly, the BOM, the verification matrix, the manufacturing documents and every existing decision. The last stamp names the transaction's generation marker. FR-078 says "every input file it read", so this is within it.

## Audit entries

The run added 4 audit lines, one per call, to `.benchhand/logs/audit/` of the converted project (spec 011 FR-045). Each line holds the call id, the tool, its access class, the arguments digest, the status (`ok` on all four), the finding codes (an empty list on all four), the duration and the provenance. Durations were 259, 235, 585 and 263 ms. The bead's three commands account for 3 of the 4 lines.

## The one-decision check

Hashes are `sha256`, over `find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum`, shown to 12 hex digits.

| Tree | Before | After |
| --- | --- | --- |
| source `reference/examples/lamp-arm` | `43691f4e7207` | `43691f4e7207` |
| the `cp -R` copy of it | `43691f4e7207` | `43691f4e7207` |
| `design/` of the converted project | `5de5984f686c` | `483c10562dca` |

A per-file manifest of the converted project, taken before and after:

- 40 files before, 44 after.
- **One file changed:** `design/product.yaml`.
- **One decision added:** the new file under `design/decisions/`. The existing decision files and the index are identical.
- **Three files added outside `design/`:** `.benchhand/lock`, `.benchhand/record-txn/generation` and the audit log. The first two are the writer lock and the transaction's marker.
- `git status --short reference` lists nothing: the repository's fixture is untouched.

## `just check`

`just check` ran from the worktree with `TMPDIR` in a `mktemp -d -p /local/home/sjors/dev/wt/bohp` folder, as a `systemd-run --user` unit with a log. Exit 0, about 17 minutes wall time. All 19 recipes reported `ok`: `test` (454 s), `test-fuzz` (1019 s), `test-wheel`, the two provider checks, `test-go`, the four CEL checks, `cel-bundles-check`, `contracts-check`, `typecheck`, `reuse`, `lint`, `spell`, `lint-toml`, `lint-workflows` and `dead-code`. None of the known load flakes (`test_tool_bounds[timeout]`, `test_cancel_after_admission_wait`, the `test_job_limits` writer-hold test) failed, so no single test was rerun.

## Gate findings

Each is a finding of this gate run. None is fixed here.

- **G1: a `check_profile` failure is visible in the payload and the exit code only.** The envelope's `findings` and the audit line's `finding_codes` are empty for command 2, which exits 1. A reader who looks at the envelope's `findings` or the audit log sees no code. The codes are in `payload.findings`. This follows the tool's result rule, where an `ok` envelope carries the verdict and the payload holds the findings. The audit trail still names no profile finding. The owner may want the payload's codes copied into the audit line.
- **G2: the FEA case-file input isn't exercised.** lamp-arm holds no FEA case file, so FR-078's last input isn't shown in any stamp. No other test of it was run for this gate (untested).
- **G3: the converted fixture, not the test project.** The brief allows lamp-arm. The real test project's record needs its own migration, and Phase 2's G1 still holds for it. The profile tools weren't run on it.
- **G4: a profile can conflict with its own answers.** An earlier trial copy answered critique `light` and accepted FEA's default. Its `check_profile` after the recording failed with `profile.conflict` (rule `fea_without_critique`, error) and exit 1. The recording itself returned `ok`. The check is doing its job, and the trial's answers caused it, so the final run answers critique `full`. The record holds the incoherent profile until the owner answers again; the recording tool doesn't refuse it.
- **G5: `debug call` exits 1 on an `ok` envelope with a `fail` verdict.** A reader of the exit code alone can't tell a refused call from a passing call with a failing verdict. Spec 009 FR-048 sets this, as in Phase 3 of spec 007 (G4).

## Constitution X

This page holds none of the record's content. The fixture is public, and the page still names no part, step, file or value of it. It gives counts, tool names, finding codes, field kinds and hashes.
