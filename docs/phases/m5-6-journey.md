<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M5.6: The installed-wheel journey, backups and large files

Bead bhn-dvcjf.6. Design-v8.7 §1 (Backup), §3 (Large files), §10 (Recipient test) and §14 M5.6; C-29, C-35, K-7. M4.6 (`release.compose`), M4.7 (`version.verify`), M4.16 (sheet parts in the handover) and M5.3 were on main first.

Part one (#1519) built the journey on `sheet-bracket`, the backup tests and the guide, with `lamp-fdm-full` as a strict xfail until the lamp's sheets drew (bhn-hdcaj.36). Part two lifts the xfail: the journey now also ends in the `lamp-fdm-full` release, from installed wheels on Linux. The owner's own run is owed, as the `gate-m5` scenario of rc.11.

## What landed

- **The journey** (`tests/test_acceptance_journey.py`, a `wheel` test). It runs the candidate as the release tooling builds it, with the host wheels in a venv outside the checkout and the candidate's wheel folder as `BENCHHAND_WHEELHOUSE`. Nothing in it depends on the host's OS. On `sheet-bracket`:
  1. The user's new git repository holds an empty project folder. `project.open` there is `project.not_found`, with the `init` call as its next action.
  2. The agent's own editor writes the brief as `spec.md` and the record's files. `project.open` with `init` is `git.enclosing_repo`, and its next action adds `adopt_repository`, which opens the folder. `record.edit` of `requirements.toml`, which isn't written yet, is `record.missing` [C-29].
  3. Through the installed `benchhand mcp`: `version.save` of 0.1.0, then `model.build` as a job on the installed kernel and sheet-flatmat, followed to its end.
  4. `release.prepare`, then `release.approve` with a waiver for each waivable pair, then `release.compose`. `version.verify` runs plain and with `recompose`.
  5. A `version.restore` of 0.1.0 over an unsaved edit of `spec.md` moves the edit into `.benchhand/recovered/`.
  6. The owner runs the installed `benchhand verify --json` in the folder.
  7. The recipient extracts a copy of the zip under a path with spaces. It uses an isolated Python (`-I -S`) with a home of its own and no `PATH`, and only the standard library. Every PDF must open with text on each page: the report names the version and the part, as M4's `check_pdfs` requires.
  8. The backup: the repository is copied while no benchhand process runs, then copied again into a clean folder, where the installed `benchhand verify` runs.
- **The backup tests** (`packages/benchhand-core/tests/release/test_backup.py`). The lamp is built with the large-file threshold lowered, so its viewer is a large output under `<C>/large/`. It is released, and a restore leaves a recovered file. The workspace's `benchhand verify --json` then runs as a process of its own on the restored backup. A third case kills a restore at its named step `installed(spec.md)` before the backup, with no sleep.
- **The lamp's journey** (part two), on `tests/fixtures/lamp-fdm-full`: `lamp-fdm-sheets` with `lamp-fdm-steps`' assembly and save checks (`tests/test_lamp_fixtures.py` pins that). The same steps, with the served `benchhand mcp` started by the venv's Python with one constant lowered, `attach.LARGE_BYTES` to 1 MB, so four of the release's entries are large outputs. The host's `freecadcmd` is passed to the build when there is one. The prepare reads every part of a gate view cut at the MCP result bound (`_rc_m4.whole_prepare`); before, the journey read only the first part, and the lamp's approval was refused with `release.view_unserved`.
- **The lamp's recipient** runs M4's checks (`tests/_rc_m4.py`): every PDF opens with text on each page, the report names the version and each shipped part, and each sheet names its part. `assembly.html` holds a section for each step `assembly.toml` authors, with its instructions (`check_guide`). The viewer opens offline in a Chrome, shows every made part and toggles one (`check_viewer`). The heavy tier's `wheels` job, `macos.yml` and the FreeCAD qualification install `ui/`'s packages for the viewer probe.
- **The owner scenario `gate-m5`** (`tests/test_gate_m5.py`, rc.11's `owner_scenario`): on the backup of the owner's own journey repository that `BENCHHAND_M5_OWNER_RUN` names, each project's `benchhand verify`, then the recipient's checks above on the zip that verify names, present and at its sha256 (`_rc_release.verified_zip`). It never picks a zip by its name, because a project's zip name holds its own tag prefix. The test prints each verified zip's name and sha256. It fails as "not run" until the owner runs the journey.
- **The FreeCAD qualification** (`freecad-qualification.yml`, `tools/ci/freecad_evidence.py`) runs the journey's three `lamp-fdm-full` cases on its one release: the guide, sheets and recipient; the FCStd; the restored backup. All three are required cases, so a leg that proves the FCStd alone is no pass. Before a cut, `freecad_evidence.py credit --head <sha>` checks the legs' records: each Linux leg needs a passing record of that commit.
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
| The `lamp-fdm-full` release: its assembly guide with the authored steps, both sheets readable, a STEP of each made part, verify, and the recipient test with the viewer opened offline [K-7] | `::test_the_lamp_fdm_full_release_holds_its_assembly_guide_and_both_sheets_and_the_recipient_opens_it` | passes (heavy tier) |
| The `lamp-fdm-full` release holds `cad/lamp-fdm-full.FCStd`, with `cad.document` unwaived | `::test_the_lamp_fdm_full_release_holds_the_freecad_document_its_build_made` | passes with a FreeCAD; skips without one, so it runs in `freecad-qualification.yml` with the other two `lamp-fdm-full` cases, all three required there |
| The lamp's backup, holding released large outputs and a recovered file, restored into a clean folder, passes the installed `benchhand verify` [C-35] | `::test_a_backup_of_the_lamp_holding_a_released_large_output_and_a_recovered_file_passes_benchhand_verify` | passes (heavy tier) |
| The owner's own run of the journey [C-29, K-7] | `tests/test_gate_m5.py`, the `gate-m5` scenario of rc.11 | passed on the owner's run, 2027-01-01 ([phase-5.md](phase-5.md)) |
| The gate opens the zip verify names, whatever the tag prefix, never another zip under `exports/` | `tests/test_rc_m5.py` | passes |
| A header-only sheet, a guide without the steps, and a blank viewer fail the recipient's checks | `tests/test_rc_m4.py::test_a_sheet_that_is_only_a_pdf_header_fails_the_recipient_step`, `::test_a_guide_without_the_authored_steps_fails_the_recipient_step`, `::test_a_blank_viewer_fails_the_recipient_step` | passes |
| A qualification leg without the journey's companion cases, or a record of another commit, qualifies no cut | `tests/test_freecad_evidence.py::test_a_leg_that_proves_the_fcstd_alone_is_no_pass`, `::test_the_cut_credits_only_passing_linux_records_of_its_head` | passes |

Part one's rows passed on origin/main (2202bd6d7), and part two's on origin/main (c7a84c2bf, and again after #1740 at 5efb9fb2a): both add tests, fixtures and documentation and no production code. The tests guard behaviour that M4.3, M4.6, M4.7, M4.10, M4.15b, M4.21 and M2's write plans built.

## Verified against a copy of a real record

The journey is that check: a copy of `tests/fixtures/sheet-bracket` runs through the installed candidate on Linux arm64 (w2), from an empty folder. Run there:

1. `exports/sheet-bracket-v0.1.0-<sha8>.zip` holds exactly its manifest's entries plus `manifest.json` and `okh.toml`, each with its sha256 and size. `cut/BRK-0001.dxf` is a DXF, `cut/BRK-0001.bends.json` has K 0.42 and `report.pdf` is a PDF. Every link of each page is local.
2. Six pairs needed a waiver: `cad.document` (no FreeCAD on w2), `drift_accepted`, and `sheet.bend_sequence`, `sheet.hole_to_bend`, `sheet.min_flange` and `sheet.other_rules` for BRK-0001 (`bend.tooling_missing`, because `brake-a`'s v12 isn't flatmat's catalogue die).
3. `version.verify` and `benchhand verify` passed `manifest`, `machines`, `build`, `reuse`, `release_tag`, `zip` and `entries`, and `recompose` gave `zip.recomposed: equal`. The same passed in the restored backup.

The journey passed 5 runs in a row, and `release/test_backup.py` passed 5 runs in random order.

Part two, on `lamp-fdm-full`, from installed wheels on Linux arm64 with FreeCAD 1.1.4 (`tools/ci/install_freecad.py`):

1. `exports/lamp-fdm-full-v0.1.0-<sha8>.zip`, tagged `refs/tags/release/v0.1.0`, has 39 entries, among them `assembly.html`, `drawings/LMP-0001.pdf`, `drawings/LMP-0004.pdf` and `cad/lamp-fdm-full.FCStd`. The recipient found every entry with its sha256 and size and every link local.
2. The gate view came in 2 parts. No check failed. 23 pairs needed a waiver, and none was `cad.document`: `assembly_order` (`place_head`'s open `retained_by`), `drawing.limit_source` (IF-005's unknown source), `drawing.sheet` for both sheets (the reference's open surface texture), the `fdm.*` checks the H2D's record leaves unknown, `no_interference` for the three declared fits, `readback` of LMP-0004 (the GLB comparison abstained), `references` (LMP-0010 isn't orderable) and four `requirements_met` with no quantity.
3. `<C>/large/` held 7 files. The release's `viewer.html`, `print/LMP-0004.3mf`, `print/LMP-0004.stl` and `print/plates/h2d-1.3mf` are among them. In the restored backup the installed `benchhand verify` passed every check, with the zip present and the restore's displaced `spec.md` in `.benchhand/recovered/`.

The whole journey module and `release/test_backup.py` each passed twice from installed wheels: once with FreeCAD and once without, when `cad.document` is waived and the FCStd case skips.

## Decided where the design is open

- **The empty folder is a project folder in the user's new git repository.** A project at a repository's root has no name, so its build has no FreeCAD document, and its zip is `project-<tag>-<sha8>.zip`. `lamp-fdm-full` needs its `cad/<project>.FCStd`, so both journeys open a named folder, and the adoption question is part of the journey.
- **The recipient's machine** is a separate process on the same host: an isolated interpreter with its own home and folder, no `PATH` and no benchhand importable. A second physical machine is the owner's run.
- **The large output** is in the core test, with the threshold lowered. A real 50 MB output in the wheel journey would make every run slower and add nothing that the pointer path doesn't already cover.

## Known gaps

- **The FCStd in CI.** The heavy tier's `wheels` job has no FreeCAD (an install is 3 GB), so there the lamp's `cad.document` is waived and the FCStd case skips. Only `freecad-qualification.yml`, which runs on a dispatch, checks the FCStd, and it counts the skip as a failure. The time the journey adds to a qualification leg is unmeasured: the Linux legs took 16 to 17 minutes before it, and the limit is 45.
- **Binding the owner's run.** `BENCHHAND_M5_OWNER_RUN` names a folder, as `BENCHHAND_GATE_TEST` does for the other gates. Nothing in the test ties that folder to the owner's run from an empty folder, or to the second machine: a backup of someone else's valid run passes too. The threat model (ADR-0026) doesn't ask for proof of who ran it, and the other gates take no approval record, so this one adds none. The test prints the two verified zips' sha256, for the lead to record with the owner's approval.
- **The large-file threshold** is lowered in the served process only, by setting one constant before the installed CLI starts. The installed wheels have no setting for it, and the lamp has no 50 MB output.
- **The owner's run** of the journey, from an empty folder through an agent host on a second machine, passed `gate-m5` on 2027-01-01. [phase-5.md](phase-5.md) records it. The CLI has no write command on a v8 project, so the owner's own command in the test is `benchhand verify`.
- **The recipient's machine** is an isolated process on the same host, not a second machine. The second machine is the owner's run.
- **macOS** is report-only (owner decision D22): `macos.yml`'s `rc9` job runs the journey nightly and never gates a candidate. It hasn't run there with the lamp yet.
- **`test_acceptance_rc4.py`** was retired in M5.7 slice (f2): the gate reports `acceptance-rc4` as `retired` (`tools/release/release-gate.toml`).
- **Restoring from `git push --mirror`** isn't tested. The guide describes that route by what it leaves out.
- **`benchhand doctor` doesn't report the size of `recovered/`**, as §1 says it should. The guide points to `benchhand recovered list`, which does.
