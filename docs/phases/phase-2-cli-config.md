<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Phase 2: the configuration loader run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-mol-rk7c.4`, spec 009, `specs/009-cli-setup-doctor/quickstart.md` scenarios 2 and 10). Written 2026-12-18 against `main` at `7d9972e27`. The run used a copy of the test project's record. The original was only listed, never opened for writing. This page gives commands, exit codes, counts and digests, and no file name, value or line from the record (constitution X).

## Verdict

- **The loader reads a user file next to a copy of the record and changes nothing.** The tree sha256 of the copy is the same before and after the run.
- **The test project holds no `design/` folder and no `benchhand.toml`.** The copy is therefore empty, and the loader has no project file to read. The gate's project-file cases (merge, unknown table) ran on a synthetic project beside the copy. This is the main limit of the gate; see "Not covered".
- **The loader gives each expected outcome.** The user file's value is kept when no project file exists. The project file wins over the user file. An unknown table gives one finding that names the file, its line and the key. With no files, every limit sits at its default of 30 days.
- **No bug found.** The loader returned no unexpected finding and raised no error.

## Commands and exit codes

`$SCRATCH` is a folder from `mktemp -d`. The scripts `treehash.py` and `run.py` sat in it. `treehash.py` prints the sha256 of a sorted manifest with one line per file: its relative path, its type and the file's own sha256 (a link's target text for a link). `run.py` calls `benchhand_core.config.load_config` with `ConfigPaths(user_file, project_file, home=$SCRATCH)` and then `resolve_limits` on the layers.

| # | Command | Exit |
|---|---|---|
| 1 | `mktemp -d`, then copy the test project's `design/` and `benchhand.toml` to `$SCRATCH/project`, leaving out everything under `.git` | 0; neither exists, so nothing was copied |
| 2 | `python3 $SCRATCH/treehash.py $SCRATCH/project` (before) | 0 |
| 3 | `uv run python $SCRATCH/run.py $SCRATCH project user`, with a user file of `[audit] retention_days = 14` | 0 |
| 4 | `python3 $SCRATCH/treehash.py $SCRATCH/project` (after) | 0 |
| 5 | Scenario 2 step 1: project file `retention_days = 7`, user file `retention_days = 14`, `run.py` on `$SCRATCH/synthetic` | 0 |
| 6 | Scenario 2 step 2: add an unknown table `[audti]` to the project file, run again | 0 |
| 7 | Scenario 2 step 3: remove both files, run again | 0 |
| 8 | Scenario 2a steps 1 and 2: `run2a.py`, which loads the synthetic project and user files, calls `resolve_limits` on the layers and `limit_refusals` for `jobs.journal_retention_days` | 0 |
| 9 | `slopvac lint docs/phases/phase-2-cli-config.md --format json` | 0, 0 errors |
| 10 | `mise x -- just hooks` | 0 |
| 11 | `rm -r` of `$SCRATCH` by its exact path | 0 |

Commands 3 and 5 to 8 print their outcome and exit 0 whether the loader found a problem or not, because the loader returns its findings. The Outcomes section reads those findings.

## Outcomes

| Case | Setup | Expected | Result |
|---|---|---|---|
| Record copy | user file only | no finding, value 14 | pass: no finding, one layer, value 14 |
| 2, step 1: merge | project 7, user 14 | merged value 7 | pass: no finding, two layers, 7 from the project file |
| 2, step 2: unknown table | project adds `[audti]` | one finding with file, line and key | pass: `settings.unknown_key`, severity error, `benchhand.toml line 4: audti is not a setting`; value stays 7 |
| 2, step 3: no file | neither file | defaults of 30 days | pass: no finding, no layer; `audit.retention_days` and `jobs.journal_retention_days` are 30 from `default` |
| 2a, step 1: project raise | user `rotate_bytes` 16 MiB, project 32 MiB and `retention_days` 7 | project values win, no warning | pass: 33,554,432 and 7 from the project file; no finding; `journal_retention_days` 14 from the user file |
| 2a, step 2: out of range | project `journal_retention_days` 999999 | `settings.limit_out_of_range`, and the reader refuses | pass: one finding at line 2 with the key and the range 1 to 480 days; `limit_refusals` returns it |
| 2a, step 2: in range, retired key | project 90, user `result_max_bytes` | no finding for 90, one `settings.retired_key` warning | pass: 90 from the project file; one warning at `~/…` line 2 that names the key and the fixed 8 MiB cap |

Each finding names the project file as `benchhand.toml` and the user file as `~/…`, never a full host path (FR-065).

## The tree digest of the copy

The copy held 0 files. Its tree sha256 was the same before the run and after it, and is the sha256 of the empty manifest:

```text
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
```

The user file sat in a separate folder of `$SCRATCH`, so the loader had nothing in the copy to change. The check says the loader doesn't write beside the file it reads, and no more than that.

## Not covered

- **The record has no `benchhand.toml`.** The loader had no project file to read from the record, so the run doesn't show how it handles a real one. The project-file cases used a synthetic file.
- **The copy is empty by the gate's rule.** The task copies `design/` and `benchhand.toml` only. The test project holds neither, so the tree digest is the digest of an empty tree.
- **Scenario 2a steps 3 to 6** (`config list`, `config set`, `doctor --limit`) need the CLI commands of Phase 3 and weren't run. Scenario 10 asks for steps 1 and 2 only in Phase 2.
- **One run on one machine.** The run had no user configuration directory of its own: the user file was passed by path.

## Rerun on the real record (lead, 2026-12-18)

The first run copied the test project's top level, which holds no record, so its copy was empty. The test project keeps its record in `hw/`. The lead reran the loader on a copy of `hw/`, without `versions/`, `checks/`, `releases/` and `.cad/`, which is 1,298 files and no `benchhand.toml`. It ran with the same user file (`[audit] retention_days = 14`).

| Check | Result |
| --- | --- |
| `load_config(ConfigPaths(user_file, None, home=$SCRATCH))` | No finding. One layer, the user file, with `audit.retention_days` 14. |
| Tree hash before | `4be76840fbe568dd92e37e744e10fc5da5390d82fcadb26ce496f3117d435cd8` |
| Tree hash after | The same value. The loader wrote nothing to the copy. |

The scratch folder was deleted by its exact path.
