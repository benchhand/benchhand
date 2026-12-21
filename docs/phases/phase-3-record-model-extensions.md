# Phase 3: record model extensions review gate

Status: the gate ran twice. The first run was on 2026-12-20 against `main` at `bebf5d85b`. The owner held the gate over two gaps (G1 and G4 below), and PR #825 fixed them. The rerun on 2026-12-21 is at the end of this page ([Rerun 2026-12-21 after #825](#rerun-2026-12-21-after-825)). It waits for the owner's review. Neither run changes product code.

Everything above the rerun section is the first run's record and is kept as it was written, apart from a pointer on G1 and on G4.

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

- **G1: a `check_profile` failure is visible in the payload and the exit code only.** The envelope's `findings` and the audit line's `finding_codes` are empty for command 2, which exits 1. A reader who looks at the envelope's `findings` or the audit log sees no code. The codes are in `payload.findings`. This follows the tool's result rule, where an `ok` envelope carries the verdict and the payload holds the findings. The audit trail still names no profile finding. The owner may want the payload's codes copied into the audit line. *Fixed by #825: see Gap 2 in the rerun.*
- **G2: the FEA case-file input isn't exercised.** lamp-arm holds no FEA case file, so FR-078's last input isn't shown in any stamp. No other test of it was run for this gate (untested).
- **G3: the converted fixture, not the test project.** The brief allows lamp-arm. The real test project's record needs its own migration, and Phase 2's G1 still holds for it. The profile tools weren't run on it.
- **G4: a profile can conflict with its own answers.** An earlier trial copy answered critique `light` and accepted FEA's default. Its `check_profile` after the recording failed with `profile.conflict` (rule `fea_without_critique`, error) and exit 1. The recording itself returned `ok`. The check is doing its job, and the trial's answers caused it, so the final run answers critique `full`. The record holds the incoherent profile until the owner answers again; the recording tool doesn't refuse it. *Settled by #825 as intended: see Gap 1 in the rerun.*
- **G5: `debug call` exits 1 on an `ok` envelope with a `fail` verdict.** A reader of the exit code alone can't tell a refused call from a passing call with a failing verdict. Spec 009 FR-048 sets this, as in Phase 3 of spec 007 (G4).

## Constitution X

This page holds none of the record's content. The fixture is public, and the page still names no part, step, file or value of it. It gives counts, tool names, finding codes, field kinds and hashes.

## Rerun 2026-12-21 after #825

The owner held the gate over two gaps of the first run. PR #825 (`bhn-nemb9`) fixed them and landed on `main` as `baef8c32a`. The rerun merged `origin/main` at `1e66b55d8` into `impl/bhn-bohp` and repeated the run above with the same fixture, the same migrate dry run, the same `answers.json` and the same four calls. It changes no product code.

### What changed since the first run

- **#825's own change is one line.** `project.check_profile` now puts its findings in the envelope as well as the payload (spec 005 FR-077, spec 011 FR-043, spec 008 FR-036). The envelope's guidance and the audit line's finding codes name them, as every other check tool's do.
- **#825 records a decision about recording.** A recording whose answers conflict with the record is intended: FR-003 refuses only an unanswered or doubly answered question, and FR-009 gives the conflicts to the check. A test pins it.
- **#765 came in with #825's merge.** It is not part of the two gaps, but it changes the recording's output. The accepted decision now carries `subject` (`product.flow.profile`) and `subject_digest` (FR-005, `record/decision` 2.4.0). A second recording marks the decision that bound the replaced profile `superseded`.
- **The first run's other findings are untouched.** G2, G3 and G5 still hold.

### The same run, again

| Item | First run | Rerun |
| --- | --- | --- |
| `main` | `bebf5d85b` | `1e66b55d8` (merge commit `c5187231d`) |
| migrate dry run | `ready`, from version 2, 10 changes, 0 findings | the same |
| files, source and copy | 51 | 51 |
| files under `design/` of the converted project | 40 | 40 |
| `answers.json` | 13 fields, 10 accepted defaults, 3 values | the same file |
| new decision id | the next free id | the next free id, `DR-011` |

### Commands and exit codes

Each command ran from the repository root as `uv run benchhand debug call TOOL INPUT --project <converted copy> --json`.

| # | Tool | Exit | Status | Verdict | Envelope findings | Payload findings |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `project.questions '{}'` | 0 | `ok` | none | none | none |
| 2 | `project.check_profile '{}'` | 1 | `ok` | `fail` | `profile.not_asked` (error), `profile.storage_superseded` (warning) | the same two |
| 3 | `project.record_profile "$(cat answers.json)"` | 0 | `ok` | none | none | none |
| 4 | `project.check_profile '{}'`, after the recording | 0 | `ok` | `pass` | none | none |

Exit codes and statuses match the first run. The one difference is the envelope column of command 2, which was empty.

The audit log took 4 lines, one for each call, with durations of 266, 249, 570 and 257 ms. The line of command 2 now lists `profile.not_asked` and `profile.storage_superseded` in `finding_codes`. The other three lines list none, as before.

### Provenance stamps

Each stamp holds the same keys as before, with `providers` empty, `cached` false and contracts at version `0.1.0`. The inputs match the first run's counts and breakdown:

| Call | Inputs | Breakdown |
| --- | --- | --- |
| `project.questions` | 26 | `product.yaml` 1, `part.yaml` 11, decisions 6, requirements 1, interfaces 1, assembly 1, BOM 1, verification matrix 1, manufacturing documents 3 |
| `project.check_profile` before | 26 | the same 26 paths |
| `project.record_profile` | 26 | the same 26 paths |
| `project.check_profile` after | 28 | the 26, plus the new decision, plus `.benchhand/record-txn/generation` |

- **The recording's earlier bytes:** the stamp of command 3 lists `product.yaml` with the sha256 it held before the write, and the stamp of command 4 lists the sha256 after. The two differ, as in the first run.
- **The FEA case files:** still none, because lamp-arm holds none (G2).

### One-decision check

| Tree | Before | After |
| --- | --- | --- |
| source `reference/examples/lamp-arm` | `43691f4e7207` | `43691f4e7207` |
| the `cp -R` copy of it | `43691f4e7207` | `43691f4e7207` |
| `design/` of the converted project | `5de5984f686c` | `2461f9d50d44` |

The hashes before are the first run's. The manifest of the converted project went from 40 to 44 files. One file changed (`design/product.yaml`), one decision was added, and 3 files appeared outside `design/` (`.benchhand/lock`, `.benchhand/record-txn/generation` and the audit log). The decision index and the existing decision files are identical. `git status --short reference` lists nothing.

`design/` hashes differently after the recording than in the first run, because the new decision file differs: its date is one day later and it carries `subject` and `subject_digest` (#765). `product.yaml` after the recording is byte-identical to the first run's.

### Gap 1: a conflicting profile is recorded and reported, not refused

The first run's trial (G4) recorded critique `light` with FEA's default accepted, and `check_profile` then failed with `profile.conflict`. The rerun repeated that trial on a second converted copy: the same `answers.json` with critique `light`.

| # | Tool | Exit | Status | Verdict | Envelope findings |
| --- | --- | --- | --- | --- | --- |
| 1 | `project.record_profile` with critique `light` | 0 | `ok` | none | none |
| 2 | `project.check_profile '{}'` | 1 | `ok` | `fail` | `profile.conflict` (error, rule `fea_without_critique`) |

**Which of the two outcomes:** reported consistently. `record_profile` still accepts the answers, and `check_profile` reports the conflict with both locations, in the payload, the envelope and the audit line. Spec 005 asks for this. FR-003 lists what a recording refuses: a question neither answered nor accepted, or both. FR-009 lists the conflicts the check reports, among them FEA on against light critique. A conflict between answers and the record is a check finding, and the two tools agree on it.

The recording returns no hint that the profile it wrote conflicts: its envelope has no finding and no next action. Spec 005 doesn't ask for one.

### Gap 2: a failed `check_profile` names its findings in the envelope

Command 2 of the main run exits 1 with the verdict `fail`. Its envelope's `findings` holds the two codes of the payload, and the two lists are equal field by field (code, severity, path, pointer, message). The audit line's `finding_codes` holds the same two codes. The trial's command 2 does the same for `profile.conflict`. A reader of the envelope or the audit log no longer needs the payload to see why the call exited 1.

### What the rerun leaves open

- **G2, G3 and G5 stand.** Nothing in #825 touches them.
- **The decision index isn't updated.** The recording writes the new decision file, and `design/decisions/index.md`, a generated file, doesn't list it. FR-006 names the decision's index among the writes a failure must roll back. This looks like a gap against that text, or the index is meant to be regenerated by its own script (untested).
- **The decision the old profile cited stays `accepted`.** The fixture's profile cited a decision that carries no `subject`. The recording doesn't supersede it, because FR-005 supersedes the decision that binds the replaced profile, and a decision without `subject` binds nothing. This looks consistent with FR-005.
- **`just check` wasn't rerun.** The rerun changes no product code. The rerun ran `just eval-inventory --check` (exit 0: `sources.json` current, 2567 items, 0 unbound items, 0 orphan bindings, 0 changed digests) and `mise x -- just hooks` (exit 0: the pre-commit and pre-push stages passed, with gitleaks, the contracts check and the unit tests skipped by the recipe).
