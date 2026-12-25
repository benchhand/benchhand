<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.1b: the model.* tools read version trees (C-27)

Bead bhn-ni4ib.35, split from M3.1 (`m3-1-job-directory.md`). Design-v8.7 §2 (scene tree), §3 (Build tree), §5 (Build), §9 (Ownership) and §14 (M3.1), with C-27.

## What landed

- **A version reader for a v8 project** (`benchhand_core.kernel.built_version`). `model.export`, `model.inspect`, `model.interference`, `model.mass_props`, `model.measure` and `model.section` take a saved version's name, such as `0.1.0`, or `{staged: <job id>}`, the build job `model.build` returned. A name resolves to its commit (`saved_commit`), and the commit to the newest job directory, of the latest 64, whose receipt names it and which holds as a whole build (`build_evidence.built_version`, the check `jobs.result` credits a build by). The geometry is each part's STEP as the receipt lists it, with the receipt's sha256, so a STEP changed after the receipt is `build.evidence_missing` and nothing is sent.
- **The version's tree, not the working tree.** A part's material and process come from the `part.toml` that the job directory materialised from the version commit, a density from its `materials.toml`, and an interference's occurrences from the scene tree of its assembly (`load_scene`, design §2). An edit to the working tree after the save changes no answer. A saved version with no credited build is `kernel.geometry_missing` and names `model.build`: no tool builds a part itself, which would run past a call's 30 s.
- **Wiring.** Each tool body takes a `VersionReader`. The factory passes `resolved_built` when the session binds a v8 project (`session.v8_layout`), and the old-layout `resolved` otherwise, which refuses a name that isn't a sealed label with `kernel.version_unknown` where it would have raised. The six descriptors are `v8_layout`, so a v8 server lists them. `VersionSelector` gains `ManifestSemver` (`model/export` and `model/inspect` 0.3.0).

## Acceptance

| Acceptance | Test |
|---|---|
| The tools resolve parts through the version tree and the build's receipt, not the working tree | `packages/benchhand-core/tests/kernel/test_built_version.py::test_a_saved_version_is_read_from_the_steps_its_build_s_receipt_lists_and_not_the_working_tree` |
| A named build job is a version a call reads | `test_a_named_build_job_is_the_version_a_call_reads` |
| The newest build that names the version's commit is read | `test_a_version_resolves_to_the_newest_build_that_names_its_commit` |
| A saved version with no build is `kernel.geometry_missing` | `test_a_saved_version_with_no_build_is_geometry_missing_and_names_model_build` |
| A version never saved is `build.version_unknown` | `test_a_version_the_project_never_saved_is_build_version_unknown` |
| A build changed after its receipt gets no credit | `test_a_build_whose_step_changed_after_its_receipt_is_credited_nothing` |
| An interference places the saved assembly's scene tree | `test_an_interference_places_the_occurrences_of_the_saved_assembly_s_scene_tree` |
| The old layout refuses a saved version's name | `packages/benchhand-core/tests/api/test_model_tools.py::test_a_saved_version_s_name_is_no_sealed_version_of_the_old_layout` |

## Known gaps

- **The wheel acceptance is open.** `model.export` and `model.inspect` on a saved `lamp-fdm` from installed wheels, in a folder with no old layout, isn't run. The tests use the stand-in kernel of `test_build_job.py` and a recording link. `storage/` can't go (M5.7f) until it passes: the bodies still import `storage.layout` for `.benchhand/work` and `.benchhand/exports`, which `.benchhand/*` already ignores.
- **A part's GLB isn't credited.** The receipt lists no per-part GLB, and the protocol's `PartGeometry` requires one, so the reader hashes `part.glb` beside the part's `features.json` as it is on disk. The inspect and export operations don't read it. Crediting it is a change to the build's receipt.
- **The sweep of finished job folders is not built.** The stale sweep (`jobs/staging.py`, M3.7) removes a folder whose owner is gone and that holds no receipt. A folder with a receipt is the only copy of its build until attach (M4.3), and these tools read it, so removing it would lose the build. M4.3 takes it into a build tree and then removes it.
- **A version with several builds** reads the newest of the latest 64 job directories that holds. A build older than that isn't found.
- **No colour.** `part.toml` declares none, so an export's colour is absent.
