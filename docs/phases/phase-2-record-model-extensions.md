# Phase 2: record model extensions review gate

Status: gate run done on 2026-12-19 against `main` at `c4ab1a201`. It waits for the owner's review. The run changes no product code.

The one review gate of spec 005 (`specs/005-record-model-extensions`) is bead `bhn-okxu`. It follows `quickstart.md` section 12: run `validate()` on a copy of a real record before and after the change, and list each new finding. FR-046 and SC-009 say every record that validated before still validates, with no migration step.

The run used a copy of the local test project in a `mktemp -d` folder, deleted at the end. It only read the original. This page holds none of the record's content (constitution X): it names folder kinds only, and no part number, step id, file name or value of the project.

## Verdict

- **No new finding comes from spec 005.** On the real record, `validate()` at this branch and at the commit just before spec 005's first Phase 2 merge give the same finding codes with the same counts, on every copy tried. No `record.unit_dimension_mismatch` and no `decision.manifest_unverified` appears.
- **The real record needs a migration to be judged at all.** It is a prototype record, `record_version 2`, and the current layout reads `record_version 3`. FR-046 holds for a record that validates now. This one doesn't validate now, so SC-009 isn't tested by it unless it is migrated first. The run migrated a copy with migrate's dry run, which writes nothing to the project. See [G1](#gate-findings).
- **FR-079's decision manifest rules are out of this release by decision.** No `decision.manifest_*` code and no `SealedManifests` exist on `main`, because the owner's security cut of 2026-12-06 closed `bhn-sqtk` and its swap `bhn-xwfx` as won't-do. See [G2](#gate-findings).
- **Two on-demand checks speak on the real record.** `fidelity.check` and `check_profile` give findings on it. Neither is part of `validate()`, and each is what the spec expects of a record that predates these fields. See [New findings](#new-findings).
- **Timing is unchanged.** `validate()` takes 402 ms on the migrated copy at this branch and at the base.
- **`just check` did not run**, by the lead's override. Its CI is the merge queue. The record test folder ran instead and exited 0.

## How the copies were made

The record is the prototype's `hw/` folder of the test project. It was copied with `rsync -a --exclude versions --exclude checks --exclude releases --exclude .cad`. Three copies stood in the temporary folder:

| Copy | Layout | Why |
| --- | --- | --- |
| original | the `hw/` folder as the prototype wrote it | what the real project holds, read with `legacy_record=True` |
| design copy | the same files under `design/` | the command in the bead, which expects `design/` |
| migrated | `migrate()`'s own validation copy of the record, kept before its removal | the same record at `record_version 3` |

`validate()` reads `design/` only. The project's record is under `hw/`, so the brief's one-liner on a `design/` copy judges an unmigrated record. The migrated copy is the one that the current rules actually read.

## Commands and exit codes

Every command ran from the repository root, or from the base worktree where noted. "Base" is `50ac97cc`, the last `main` commit before spec 005's first contract change (the base `bhn-qmve` records). "Base 2" is `f4061bc00`, the parent of `e9b064e13`, the first Phase 2 record merge. Base 2 is the closer comparison: spec 006's and spec 003's work was already in, and spec 005's Phase 2 was not.

| # | Command | Exit | Result |
| --- | --- | --- | --- |
| 1 | `rsync` of `hw/` to a temporary folder, three copies | 0 | |
| 2 | `uv sync --all-packages` here, and in a detached `git worktree add` at each base | 0 | |
| 3 | `validate(design copy)` here | 0 | 396 findings: 188 `decision.reference`, 198 `record.schema`, 6 `record.check_skipped` (info), 2 `record.csv_columns`, 1 `record.unreadable`, 1 `record.version_unsupported` |
| 4 | `validate(original, legacy_record=True)` here | 0 | the same 396 |
| 5 | `migrate(original)` with its validation copy kept | 0 | status `refused`, 68 file changes, 5 findings remain |
| 6 | `validate(migrated)` here | 0 | 5 findings: 3 `assembly.place_unretained`, 1 `assembly.place_interface_end`, 1 `assembly.sub_build_joint_end` |
| 7 | `validate(design copy)` and `validate(migrated)` at Base 2 | 0 | identical code counts to commands 3 and 6 |
| 8 | `validate(original)` at Base | 0 | 389 findings, see [the diff](#finding-code-diff) |
| 9 | `validate(migrated)` at Base, laid out under `hw/` | 0 | 39 findings: the base can't read a migrated record (G1) |
| 10 | `fidelity.check` and `check_profile` on the migrated copy, here | 0 | 14 and 2 findings, see [New findings](#new-findings) |
| 11 | `python -m timeit -n 5 -r 3` for each `validate()` call | 0 | see [Timings](#timings) |
| 12 | `uv run pytest -q -n 4 packages/benchhand-core/tests/record` | 0 | all tests pass |
| 13 | `uvx slopvac lint` on this page and the PR body | 0 | `summary.errors == 0` |
| 14 | `git worktree remove` of both base worktrees, and `rm -r` of the temporary folder | 0 | |

The imports are the ones the bead names. `fidelity.check` lives in `benchhand_core.record.fidelity` and `check_profile` in `benchhand_core.record.profile.check`. Both take the project root. No module name changed.

## Finding-code diff

### The migrated record

| Code | Base 2 | This branch |
| --- | --- | --- |
| `assembly.place_unretained` (error) | 3 | 3 |
| `assembly.place_interface_end` (error) | 1 | 1 |
| `assembly.sub_build_joint_end` (error) | 1 | 1 |

No difference. All five are spec 006 findings on the assembly document. Each is a hand edit the structure gate already listed (`phase-2-assembly-structure.md`, "Hand edits on the copy"). They belong to the record, not to this spec.

### The original record, with `legacy_record=True`

Base 2 and this branch give the same 396 findings, code for code.

Base gives 389, and three codes differ from this branch:

| Code | Base | This branch |
| --- | --- | --- |
| `record.check_skipped` (info) | 0 | 6 |
| `record.csv_columns` (error) | 0 | 2 |
| `record.unreadable` (error) | 2 | 1 |

All three come from spec 003's and spec 006's work on the matrix and BOM readers, merged between Base and Base 2. None is new from spec 005.

## New findings

None of the findings below comes from `validate()`. Each class is named against the bead's three:

| Finding | Count on the migrated copy | From | Class |
| --- | --- | --- | --- |
| `record.unit_dimension_mismatch` | 0 | `validate()` | FR-060's one allowed exception: none on this record |
| `decision.manifest_unverified` | 0 | `validate()` | FR-079: cut from this release (G2) |
| `part.dimension_source_missing` (error) | 14 | `fidelity.check` | FR-012 to FR-017's decision table, and FR-085 for the envelope |
| `profile.not_asked` (error) | 1 | `check_profile` | FR-008, the first rule of its list |
| `profile.storage_superseded` (warning) | 1 | `check_profile` | FR-087 |

- **`part.dimension_source_missing`** is the decision table's row for a bought part that has an envelope and no dimension source. The record's bought parts predate `bought_geometry`, so 14 of them have none. The check says the basis is "not cleared" and that is true. The fidelity basis is derived and the spec makes the check on-demand, so no `validate()` result changes.
- **`profile.not_asked`** says the project-start question for storage has no `asked` entry. The record predates the profile.
- **`profile.storage_superseded`** is FR-087's warning: the product holds the old yes or no for storage and no `storage.sealed_binaries`.

FR-046's two exceptions are a unit of the wrong dimension and a line break in a decision title or `people` item. Neither occurs on the real record: `validate()` gave no unit finding, and the migrated record read every decision.

## Timings

`python -m timeit -n 5 -r 3`, best of three, on this Mac. Each figure is one `validate()` call, including the read.

| Record | Base | Base 2 | This branch |
| --- | --- | --- | --- |
| migrated, read at `design/` | not readable (39 findings) | 402 ms | 402 ms |
| original, read with `legacy_record=True` | 551 ms, without the flag | 413 ms | 416 ms |

`fidelity.check` and `check_profile` together take 1.03 s on the migrated copy. They have no base figure, because neither exists at Base.

## Swap beads

All three are closed, per the brief. Each one's merge commit was looked up by its `Bead-Id` trailer in `git log`:

| Bead | Block | Merge |
| --- | --- | --- |
| `bhn-z9pz` | B9 swap: the profile decision through AP-1's writer inside the `RecordTransaction` | #704, `f955eb841` |
| `bhn-0hfs` | B10 swap: annotation references through spec 006's resolver | #709, `a9ecb9598` |
| `bhn-xwfx` | B6 swap: `SealedManifests` over spec 003's sealed versions | closed won't-do: owner security cut, 2026-12-06 (G2) |

`bhn-qmve`, the whole-change check against Base, merged as #698 (`92cd97372`).

## Gate findings

Each is a finding of this gate run. None is fixed here.

- **G1: the real record can't be judged without a migration.** The brief expects the record to validate on a copy as it stands. It doesn't: it is `record_version 2` in the prototype layout, so `validate()` reports `record.version_unsupported` and 198 schema findings, and the matrix and BOM don't read. FR-046 and SC-009 talk about a record that validates now, so this record falls outside them until it is migrated. Migrate is deprecated (owner answer 003-Q4): only its dry run exists, and nothing applies it. The run therefore used the dry run's own validation copy. That copy is what a future apply would write. The base can't read it, because spec 006's assembly keys and the decision gate shape aren't in its contracts, so the comparison to Base 2 is the one that counts. The owner may want a before-and-after record that validates at both ends. The lamp-arm example and the fixtures do, and the compatibility test of `bhn-qmve` covers them.
- **G2: FR-079's rules and SC-006 are out of this release by decision.** `git grep` finds no `decision.manifest_unverified`, `decision.manifest_mismatch`, `decision.manifest_integrity` or `SealedManifests` in `packages/`, and no `test_manifest_hash.py`. That matches the ledger: the owner's security cut of 2026-12-06 closed `bhn-sqtk` won't-do, and `bhn-xwfx`, which would swap its stub, closed won't-do with it. So SC-006 ("a manifest hash that differs in one hex digit gives 1 blocking finding") isn't met on `main`, and isn't meant to be in this release. `STUB(bhn-sqtk)` in `rules/trials.py` stays as the marker. Spec 005's FR-079 and SC-006 text still reads as required, so a wording follow-up should mark them deferred.
- **G3: a migrated record doesn't show the parameters, annotations or print-setting rules at work.** The real record holds none of the new fields, so those rules found nothing to judge. This gate shows they don't reject an old record. It doesn't show they fire on one. The tests of B8 to B12 do that.

## Suites run

- `uv run pytest -q -n 4 packages/benchhand-core/tests/record`: exit 0.
- `just check`: not run, by the brief.

## Constitution X

This page holds none of the record's content. It names folder kinds only (`hw/`, `design/`) and no file name inside them. It gives counts and codes, and no value, part number, step id or text of the project.
