# Phase 2: the provider catalogue against a copy of a real record

Status: run for the owner's review gate (bead `bhn-mol-psm3.4`, spec 010, `specs/010-provider-runtime/quickstart.md` section 1). Written 2026-12-17 against `main` at `33a5f3350`. The run used a copy of the test project's `hw/` record. The original was only read. This page gives counts, digests, exit codes and rule names, and no file name, value or line from the record (constitution X).

Phase 2 of spec 010 holds one task, T001 (B1): settle the `provider-job` open question, and check that spec 011's catalogue edits for `provider-host` and the provider subcommand mount landed.

## Verdict

- **The catalogue passes (FR-067, FR-068).** `provider-host` has phase 4 and is absent from `no-phase`. The `provider-job` question is gone from the catalogue. The `<provider> <cmd>` row has access `read`, and the `<provider> <admin-cmd>` row has access `admin` with its own descriptor. Both descriptors have stage-gate class `none`.
- **`just capabilities` exits 0 and leaves no diff.** Checked both without and with `--write`: `git status --short` stays empty.
- **The dry run of `record migrate` refuses the copy with exit 1, and writes nothing.** This is a finding about the record, not the catalogue (F1 below). The command is behind the `record-migration` flag; with the flag off it exits 1 with `feature.disabled`. The copy's tree hash is the same before, after the first run and after the second.
- **The gate is open.** The task's acceptance sentence asks for the dry run's exit code, and records 1. The owner decides whether a refused dry run is acceptable evidence for this gate.

## Producers on main

T001 waits on spec 011 B1 (bead `bhn-vwie`), which edits the same entries. Its edits are on main; T001 makes none of them a second time:

- `docs/architecture/capabilities.yaml:1531`: `provider-host`, phase 4, open questions `artifact-placement` only.
- `docs/architecture/capabilities.yaml:5083` and `:5095`: the two mount rows (`git log -S"<admin-cmd>"` names commit `f3bef3bce`, "split the provider subcommand mount into read and admin rows").
- `packages/benchhand-contracts/src/benchhand_contracts/tools/registry.json:386` and `:413`: the `provider.cli` and `provider.cli_admin` descriptors.

No stand-in was written.

## Commands and exit codes

| # | Command | Exit |
|---|---|---|
| 1 | `mktemp -d`, then `rsync` of the test project's `hw/` into `<temp>/copy/hw/`, leaving out `versions/`, `checks/`, `releases/` and `.cad/`, and keeping only `*.yaml`, `*.yml`, `*.csv`, `*.md` and `*.json` | 0 |
| 2 | `python3 treehash.py <temp>/copy` (the tree hash, before) | 0 |
| 3 | `just capabilities` | 0 |
| 4 | `just capabilities --write`, then `git status --short` | 0; no output from `git status` |
| 5 | `uv build --all-packages --wheel -o <temp>/wheels`, `uv venv <temp>/venv`, `uv pip install <temp>/wheels/*.whl`, then `sed` on the installed `benchhand/flags.yaml` to set `record-migration` to `"on"` | 0 for each |
| 6 | `<temp>/venv/bin/benchhand record migrate <temp>/copy/hw` (dry run, built code, flag on) | **1** |
| 7 | `uv run benchhand record migrate <temp>/copy/hw` (the worktree's flags file, flag off) | 1, `feature.disabled record-migration`, "nothing was changed" |
| 8 | `python3 treehash.py <temp>/copy` (after) | 0 |
| 9 | `uv run pytest -q tests/test_capability_catalogue.py` | 0 |
| 10 | `uvx slopvac lint docs/phases/phase-2-provider-runtime.md --format json` | see the validation checklist |

Command 6 differs from the task's text (`uv run benchhand record migrate`) in one respect. `uv run` uses the worktree's `flags.yaml`, where the flag is off, and command 7 shows that refusal. The flag's own message says to edit that file, which would leave the worktree changed. So command 6 runs the built wheels in a temp virtual environment whose copy of `flags.yaml` has the flag on, and the worktree is untouched. Commands 3, 4 and 9 ran on `33a5f3350`. Commands 5 to 8 ran twice: first on `63a103e13`, then again after merging main to `33a5f3350`. Both runs gave the same exit code, counts and tree hash.

The copy leaves out what the dry run skips or doesn't read: the sealed folders (`versions/`, `checks/`, `releases/`) and files that are neither YAML, CSV, Markdown nor JSON (STEP, STL, PNG, PDF, `.py` and similar). The copy holds 668 files, 935 entries with directories, 910 MB, almost all of it JSON under `motion/`. An earlier full copy of this record took minutes; this one is seconds.

## Catalogue entries checked

| Entry | Requirement | Found | Where |
|---|---|---|---|
| `provider-host` phase | FR-067: phase 4 | `phase: 4` | `capabilities.yaml:1531` onward |
| `provider-host` and `no-phase` | FR-067: removed from the open question | its `open_questions` is `artifact-placement` only; the one provider capability still under `no-phase` is `policy-provider`, a different capability | `capabilities.yaml` |
| `provider-job` | FR-067: settled by FR-047, no open question | no `provider-job` id and no reference to it in any capability | `capabilities.yaml` |
| `benchhand <provider> <cmd>` | FR-068: access `read`, class `none` | row `<provider> <cmd>`: access `read`, role `provider`, no own descriptor; descriptor `provider.cli`: access `read`, `stage_gate_class: none` | `capabilities.yaml:5083`; `registry.json:386` |
| `benchhand <provider> <admin-cmd>` | FR-068: access `admin`, class `none` | row `<provider> <admin-cmd>`: access `admin`, role `admin`, descriptor `provider.cli_admin`; that descriptor: access `admin`, `stage_gate_class: none` | `capabilities.yaml:5095`; `registry.json:413` |
| Catalogue check against `registry.json` | spec 011's check passes | `just capabilities` reports "98 capabilities, 113 tools, 35 CLI commands" and exits 0 | command 3 |

`tests/test_capability_catalogue.py` (command 9, exit 0) asserts the same entries at lines 860 to 868: phase 4, no `no-phase` on `provider-host`, and the two mount rows with `("read", "provider")` and `("admin", "admin")`.

## What the dry run did

- **Result:** `refused: 67 files`, exit code 1, nothing on stderr. The output holds 67 per-file change headers with their diffs, 18 `info migrate.gate_decision` findings, 3 `info record.check_skipped` findings and one error.
- **The one error is `record.schema`** on the migrated assembly document, operation 0: `sub_build` is a required property. The record has 45 operations. 4 of them have kind `bench`, and none of those 4 names `sub_build`. The contract requires it for a `bench` step (`contracts/record/assembly.tsp:430`).
- **The run wrote nothing.** The tree hash of the copy is `a09de05d335eb5ef9108a4640b5082710fb5be0229d6b828364c72592174b01e` over 935 entries before the run, after run 6 on the first commit, after run 6 on the second commit and after the `uv run` refusal. It is the same value each time. The hash is the sha256 of the sorted lines "sha256 and relative path" for each file and "dir and relative path" for each directory.
- **The record is not changed by the migration's own rules for `bench`.** `docs/phases/phase-2-assembly-kinds.md` says the 8 `bench` steps migrate mechanically from the keys they have. The dry run shows `sub_build` isn't among those keys.

## Findings

| # | Finding | Where | Severity |
|---|---|---|---|
| F1 | The dry run refuses the copy (exit 1): the migrated assembly document has `bench` steps without the required `sub_build`. The migrate rules don't add the key, and the validation after migration rejects the result. | `contracts/record/assembly.tsp:430` (the requirement); the migrate rules in `packages/benchhand-core/src/benchhand_core/record/migrate/rules.py` (no rule for `sub_build`) | Medium; the record is a prototype record and the command is off at the first release |
| F2 | `uv run benchhand record migrate` runs with the flag on only after an edit of `packages/benchhand/src/benchhand/flags.yaml`, which the refusal message tells the user to make. A review run uses a built copy instead. | `packages/benchhand/src/benchhand/cli/app.py:92` | Low; by design under the flag's rule that it is off at the first release |

Neither finding touches spec 010's catalogue acceptance. F1 belongs to spec 003's migrate rules and the assembly design (`docs/phases/phase-2-assembly-kinds.md`). The lead decides whether to file a follow-up bead; none was created, and `bd` was not run.

## Not covered

- The run reads one copy of one record, as the record stood on 2026-12-17.
- The copy has no sealed folders, no binary files and no `.cad/`. The dry run doesn't read sealed history; whether it reads other binary files is not shown by this run.
- `just check` was not run. The brief for this run excludes it, and the checklist below leaves it to the lead.
- The provider host and the CLI mount have no code in Phase 2. The run says nothing about them beyond their catalogue entries.

## Validation checklist for the lead

1. `docs/phases/phase-2-provider-runtime.md` is the only file this branch adds: `git diff --stat origin/main...HEAD`.
2. `just capabilities` exits 0 and `just capabilities --write` leaves `git status --short` empty.
3. `uv run pytest -q tests/test_capability_catalogue.py` exits 0.
4. `uvx slopvac lint docs/phases/phase-2-provider-runtime.md --format json` exits 0.
5. Read the catalogue table above against `docs/architecture/capabilities.yaml:1531`, `:5083` and `:5095` and `registry.json:386` and `:413`.
6. Decide F1: the dry run's exit 1 on the real record. Options: accept it as the gate's evidence, or file a bead for a `sub_build` migrate rule. The owner ruled that cuts don't wait for owner sign-off, so a catalogue-only gate need not hold for it.
7. Run `just check` on the merge commit. On this Mac, the known environment failures are `cel/test_rule_lists.py`, `env/test_setup_storage.py`, the evidence ledger cases and env-var lists; CI decides.
8. Close the Phase 2 gate and let Phase 3 start. Phase 3 is not merged here.
