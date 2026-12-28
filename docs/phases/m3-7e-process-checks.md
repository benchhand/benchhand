<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.7e: the process plugins' checks in the build, and lamp-fdm on the real kernel from installed wheels

Bead bhn-ni4ib.46, the last slice of M3.7. Design-v8.7 §5 (Build), §6 (Boundary, FDM) and §2 (Required outputs). It takes the two items M3.7d (bhn-ni4ib.42, PR #1225) left open: the process plugins running inside the build, and a repository test that builds the real lamp from installed wheels.

## What landed

- **The process stage** (`kernel/process_stage.py`). `BuildCall.processes` gives a build its plugins and the kernel that measures their parts. `model.build` gives the FDM plugin over its `HostKernel`. A build given none behaves as before: a made part's process pair is `unknown` with `process.unsupported`.
- **One resolved material.** `resolved_materials` reads each served made part's sub-table of its plugin's process from the record the build read once. `ProcessRegistry.check_registry` and the run's `BuildContext.materials` both take that one mapping. A part whose material entry has no such sub-table gets the plugin's built-in material in both.
- **The machine** comes from the version's snapshot, `.benchhand/version/machines/<process>.json` in the staged source, never from the live library. The build reads it once, before any part runs. It counts only when its bytes have the sha256 the manifest's `machines` lists and pass the published schema (`machines.snapshot.parse_snapshot`, which `part_key` uses too through `read_snapshot`), so a boolean axis or a format that doesn't match the process is refused, never coerced. Any other snapshot is a `build.process_unrun` warning, and the plugin gets no machine.
- **The materials** are the record's `materials.toml`, judged from the bytes the version's manifest lists. A staged file that isn't those bytes is `build.source_changed`, and no part is asked.
- **The plan.** `planned_outputs` replaces `core_outputs`, so `print/<pn>.3mf` and `print/<pn>.stl` are planned before any stage is sent.
- **Measurements.** Once the parts stages ran, each made part its kernel built in this build is measured on that kernel's provider. Each of the plugin's requests is one `kernel/inspect` request (`inspect`, `wall_thickness`, `mass_props`) over the part's verified STEP and GLB, in a new folder `process/<pn>/<n>/`. A part built in a distinct manufactured state is measured and exported from its verified manufacturing STEP. The assembly still gets its installed STEP. `mass_props` carries the part's density from its record. A reply counts only when it passes, its output meets the JSON Schema, and it holds exactly one entry for the part. Otherwise the plugin gets nothing for that key, so its check reads `unknown`, and the finding says why.
- **Print files.** Each `export` request is one `kernel/export` of one format, in the part's hinted rotation. The file counts only as the one verified artifact at its destination whose mesh check is closed and wound outward and that holds a mesh (`exporting.not_kept`, shared with `model.export`). The reply must also list exactly that file, with its destination, sha256 and size, and exactly one check, of the part and format asked. `run_processes` publishes it at its role through `publish_in_job`, create-only, in the job's own directory opened again with no link followed. The receipt names the kernel provider as its producer. A produce that fails leaves the role without bytes: `output.missing`, with the finding.
- **`print/hints.json`** is published for a build of every part, with a row for each FDM part.
- **Only this build's bytes.** A print role and `print/hints.json` count only as the sha256 and size this build published there. A file that was there first, one a refused write left, one replaced since, or one at the role of a reused part is kept as it is, but the role is `output.missing` and the receipt doesn't list it.
- **A part whose source changed while it built.** When the part cache's recheck finds a part's staged source changed while its kernel built it, the part fails with `build.source_changed`: its kernel may have built other source than the version's, so no receipt names it `source: built`.
- **Results.** The plugin's results join `checks.json` and the report's checks. A result counts only while its part is still built when the outputs are measured. `outputs_present` gets the run's unplanned outputs.
- **The wheel test.** `tests/test_release_providers.py::test_an_installed_candidate_builds_lamp_fdm_unpatched_on_cadquery_with_its_viewer_report_and_print_files` saves a copy of `tests/fixtures/lamp-fdm` as the fixture holds it and builds it through the installed `benchhand mcp`.

## Acceptance

| Acceptance | Test | On origin/main |
|---|---|---|
| Each made FDM part gets the plugin's checks, from measurements of its own verified geometry, with the version's machine | `packages/benchhand-core/tests/kernel/test_build_process.py::test_each_made_fdm_part_gets_the_plugin_s_checks_from_its_measured_geometry` | fails (no `process_stage`) |
| The expected set and the run read one resolved material, the project's, not the built-in one | `test_build_process.py::test_the_expected_set_and_the_run_read_the_project_s_own_material_and_never_the_built_in_one` | fails (no `process_stage`) |
| Each print file is the kernel's export in the part's orientation, listed with its producer, and `print/hints.json` is published | `test_build_process.py::test_each_print_file_is_the_kernel_s_export_in_the_part_s_orientation_and_the_receipt_lists_it` | fails (no `process_stage`) |
| A reply that isn't a pass, and an open mesh, credit nothing | `test_build_process.py::test_a_measurement_whose_reply_isn_t_a_pass_and_an_open_mesh_credit_nothing` | fails (no `process_stage`) |
| A build of some parts runs the plugin over them alone and publishes no hints | `test_build_process.py::test_a_build_of_some_parts_runs_the_plugin_over_them_alone_and_publishes_no_hints` | fails (no `process_stage`) |
| `model.build` through the job service and the provider host runs the plugin | `packages/benchhand-core/tests/api/test_build_tools.py::test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools` | fails (the receipt has no print roles) |
| A snapshot replaced as the parts reply returns doesn't turn the saved fit into a pass | `test_build_process.py::test_a_snapshot_replaced_as_the_parts_reply_returns_never_turns_the_saved_fit_into_a_pass` | fails on 5bbbe4dd (the fit reads `pass`) |
| A staged snapshot that isn't the manifest's bytes gives no machine, a valid one, a boolean axis and a sheet format alike | `test_build_process.py::test_a_staged_snapshot_that_isn_t_the_manifest_s_bytes_gives_no_machine` | fails on 5bbbe4dd (`pass`, or `fail` from a 1 mm axis) |
| A snapshot that breaks the published schema, by a boolean axis or a sheet format, is refused | `test_build_process.py::test_a_snapshot_that_breaks_the_published_schema_is_refused_not_coerced` | fails on 5bbbe4dd (no refusal) |
| A `materials.toml` replaced before the record is read credits nothing | `test_build_process.py::test_a_materials_file_replaced_before_the_record_is_read_credits_nothing` | fails on 5bbbe4dd (the build credits the permissive petg) |
| A part with a distinct manufactured state is checked and printed from its manufacturing STEP | `test_build_process.py::test_a_part_with_a_distinct_manufactured_state_is_checked_and_printed_from_its_manufacturing_step` | fails on 5bbbe4dd (the installed STEP fits) |
| A print file counts only as the bytes this build published | `test_build_process.py::test_a_print_file_counts_only_as_the_bytes_this_build_published`, `test_build_process.py::test_a_print_file_planted_for_a_part_reused_from_the_cache_counts_for_nothing` | fails on 5bbbe4dd (the foreign bytes are credited) |
| An export reply that contradicts its artifact credits no print file | `test_build_process.py::test_an_export_reply_that_contradicts_its_artifact_credits_no_print_file` | fails on 5bbbe4dd (the STL is credited) |
| A job directory swapped for a link while an export runs is never written through | `test_build_process.py::test_a_job_directory_swapped_for_a_link_while_an_export_runs_is_never_written_through` | fails on 5bbbe4dd (`print/` is made in the sibling) |
| A part whose source changed while its kernel built it fails | `packages/benchhand-core/tests/kernel/test_build_reuse.py::test_a_source_edit_while_the_kernel_builds_stores_nothing_under_the_key` | fails on 5bbbe4dd (the part is `source: built`) |
| lamp-fdm, unpatched, builds on kernel-cadquery from installed wheels, every part and the assembly built, with its viewer and report | `tests/test_release_providers.py::test_an_installed_candidate_builds_lamp_fdm_unpatched_on_cadquery_with_its_viewer_report_and_print_files` | not run on origin/main: it would fail on the print files, which origin/main never makes |

## Departures

- Only the FDM plugin runs in `model.build`. The sheet plugin's measurements and files are hooks of `sheet-flatmat`, which a build doesn't run. A sheet part keeps `process.unsupported`.
- A reused part isn't run through its plugin. Its part-cache entry holds the kernel's results alone, and `build_evidence` requires every output of a reused part to name its entry. So its process checks read `check.not_run` and its print files are `output.missing`. The part key still holds no plugin. Bead `bhn-lykus` closes this gap: the entry stores the measurements the plugin's run made, and a reused part's checks run again over them and its print files.
- Each print format is its own `kernel/export` request. So the export carries no `readback`, which needs both formats in one request. `fdm.print_readback` is M3.20's (bhn-ni4ib.21).
- The wheel test gives kernel-build123d's `kernel/inspect` a 60 s deadline in the copy's `benchhand.toml`, so the joint sweep may read `unknown`. The sweep on the real lamp is M3.12b's test (PR #1255).

## Known gaps

- Other edits of the staged source while a build runs, such as a part's `model.py` or `lib/` changed before dispatch with no part-cache key to recheck, are the hardening of bhn-vtrqj.
- `fdm.print_readback` isn't expected yet (M3.20).
- The receipt's `recipe.runtime.processes` isn't written. `ProcessRegistry.versions` gives it, and `store/receipt` has no field for it.
- The plugins' BOM columns and report sections aren't in the report.
- The plugin run is on the parent's thread, after the parts stages and before the assembly, as the other stages are.
- PR #1255 adds a lamp build helper to the same test module. The one that lands second must share one helper.
