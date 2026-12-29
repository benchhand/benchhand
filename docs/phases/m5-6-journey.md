<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M5.6: The installed-wheel journey, backups and large files (partial)

Bead bhn-dvcjf.6. Design-v8.7 §1 (Backup), §3 (Large files), §10 (Recipient test) and §14 M5.6; C-29, C-35, K-7. M4.6 (`release.compose`), M4.7 (`version.verify`), M4.16 (sheet parts in the handover) and M5.3 were on main first.

This phase is partial. The `lamp-fdm-full` release needs the lamp's part sheets (bhn-hdcaj.36), which wait on the owner, so its case is a strict xfail. Everything else in the bead is built.

## What landed

- **The journey** (`tests/test_acceptance_journey.py`, a `wheel` test). It runs the candidate as the release tooling builds it, with the host wheels in a venv outside the checkout and the candidate's wheel folder as `BENCHHAND_WHEELHOUSE`. Nothing in it depends on the host's OS. On `sheet-bracket`:
  1. The user's new git repository holds an empty project folder. `project.open` there is `project.not_found`, with the `init` call as its next action.
  2. The agent's own editor writes the brief as `spec.md` and the record's files. `project.open` with `init` is `git.enclosing_repo`, and its next action adds `adopt_repository`, which opens the folder. `record.edit` of `requirements.toml`, which isn't written yet, is `record.missing` [C-29].
  3. Through the installed `benchhand mcp`: `version.save` of 0.1.0, then `model.build` as a job on the installed kernel and sheet-flatmat, followed to its end.
  4. `release.prepare`, then `release.approve` with a waiver for each waivable pair, then `release.compose`. `version.verify` runs plain and with `recompose`.
  5. A `version.restore` of 0.1.0 over an unsaved edit of `spec.md` moves the edit into `.benchhand/recovered/`.
  6. The owner runs the installed `benchhand verify --json` in the folder.
  7. The recipient extracts a copy of the zip under a path with spaces. It uses an isolated Python (`-I -S`) with a home of its own and no `PATH`, and only the standard library.
  8. The backup: the repository is copied while no benchhand process runs, then copied again into a clean folder, where the installed `benchhand verify` runs.
- **The backup tests** (`packages/benchhand-core/tests/release/test_backup.py`). The lamp is built with the large-file threshold lowered, so its viewer is a large output under `<C>/large/`. It is released, and a restore leaves a recovered file. The workspace's `benchhand verify --json` then runs as a process of its own on the restored backup. A third case kills a restore at its named step `installed(spec.md)` before the backup, with no sleep.
- **The guide** `site/src/content/docs/guides/backup-and-large-files.md`: where a project's state lives, what a large file is, and how to make, restore and check a backup.

## Acceptance

| Acceptance | Test | On origin/main |
| --- | --- | --- |
| The journey starts from an empty folder and a brief, and the agent's editor writes new files [C-29] | `tests/test_acceptance_journey.py::test_the_agent_starts_from_an_empty_folder_and_a_brief_and_its_own_editor_writes_the_new_files` | passes |
| The installed candidate builds `sheet-bracket` | `::test_the_installed_candidate_builds_the_bracket_with_its_cut_files` | passes |
| Prepare, approve and compose the `sheet-bracket` release [K-7] | `::test_the_release_is_prepared_approved_and_composed_with_a_waiver_of_each_waivable_pair` | passes |
| Verify, through MCP and the owner's `benchhand verify` | `::test_version_verify_and_the_owner_s_benchhand_verify_pass_every_check_of_the_release` | passes |
| The §10 recipient test, outside benchhand [K-7] | `::test_the_recipient_opens_the_bracket_s_zip_with_no_benchhand` | passes |
| A backup by §1's rule, restored into a clean folder, passes `benchhand verify` [C-35] | `::test_a_backup_by_the_rule_restored_into_a_clean_folder_keeps_the_recovered_edit_and_passes_benchhand_verify`, and `release/test_backup.py::test_a_backup_holding_a_released_large_output_and_a_recovered_file_restored_into_a_clean_folder_passes_verify` | passes |
| A backup without the large files fails verify | `release/test_backup.py::test_a_backup_that_left_out_the_large_files_fails_verify_and_never_passes` | passes |
| A backup taken after an interrupted write loses no data | `release/test_backup.py::test_a_backup_taken_after_a_restore_killed_at_a_named_step_finishes_there_and_keeps_the_edit` (resume and abort) | passes |
| The `lamp-fdm-full` release | `::test_the_lamp_fdm_full_release_holds_its_steps_sheets_and_document_and_the_recipient_opens_it` | strict xfail: needs bhn-hdcaj.36 |

Every row passes on origin/main (2202bd6d7), because the change adds tests and documentation and no production code. `release/test_backup.py` ran there in a scratch worktree and passed. The journey runs the same code on both. The tests now guard behaviour that M4.3, M4.6, M4.7 and M2's write plans built.

## Verified against a copy of a real record

The journey is that check: a copy of `tests/fixtures/sheet-bracket` runs through the installed candidate on Linux arm64 (w2), from an empty folder. Run there:

1. `exports/sheet-bracket-v0.1.0-<sha8>.zip` holds exactly its manifest's entries plus `manifest.json` and `okh.toml`, each with its sha256 and size. `cut/BRK-0001.dxf` is a DXF, `cut/BRK-0001.bends.json` has K 0.42 and `report.pdf` is a PDF. Every link of each page is local.
2. Six pairs needed a waiver: `cad.document` (no FreeCAD on w2), `drift_accepted`, and `sheet.bend_sequence`, `sheet.hole_to_bend`, `sheet.min_flange` and `sheet.other_rules` for BRK-0001 (`bend.tooling_missing`, because `brake-a`'s v12 isn't flatmat's catalogue die).
3. `version.verify` and `benchhand verify` passed `manifest`, `machines`, `build`, `reuse`, `release_tag`, `zip` and `entries`, and `recompose` gave `zip.recomposed: equal`. The same passed in the restored backup.

The journey passed 5 runs in a row, and `release/test_backup.py` passed 5 runs in random order.

## Decided where the design is open

- **The empty folder is a project folder in the user's new git repository.** A project at a repository's root has no name, so its build has no FreeCAD document, and its zip is `project-<tag>-<sha8>.zip`. `lamp-fdm-full` needs its `cad/<project>.FCStd`, so both journeys open a named folder, and the adoption question is part of the journey.
- **The recipient's machine** is a separate process on the same host: an isolated interpreter with its own home and folder, no `PATH` and no benchhand importable. A second physical machine is the owner's run.
- **The large output** is in the core test, with the threshold lowered. A real 50 MB output in the wheel journey would make every run slower and add nothing that the pointer path doesn't already cover.

## Known gaps

- **`lamp-fdm-full`** waits on bhn-hdcaj.36, the lamp's part sheets. Its case is written against `tests/fixtures/lamp-fdm-full`, the lamp with its steps, sheets and FCStd, which is committed with those sheets. It also needs FreeCAD on the host for its FCStd.
- **The owner's run** of the journey, from an empty folder through an agent host on a second machine, is manual. The CLI has no write command on a v8 project, so the owner's own command in the test is `benchhand verify`.
- **macOS.** The journey has no OS-specific code. CI's macOS job runs `-m rc9` and the `hold_cost` test, not `-m wheel`, so the journey needs a macOS job entry (see the PR).
- **`test_acceptance_rc4.py` isn't retired yet.** It is the acceptance of release candidate 4 (`tools/release/release-gate.toml`, `acceptance-rc4`). The gate runs `pytest -m rc4`, which exits 5 when the marker selects nothing. Removing it changes the release gate's trusted commands, which waits for the whole journey.
- **Restoring from `git push --mirror`** isn't tested. The guide describes that route by what it leaves out.
- **`benchhand doctor` doesn't report the size of `recovered/`**, as §1 says it should. The guide points to `benchhand recovered list`, which does.
