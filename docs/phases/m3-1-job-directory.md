<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.1: job directory, staged inputs and TOML-authoritative parameters

Bead bhn-ni4ib.1. Design-v8.7 §2 (Parameters, Input bindings, Manufactured state), §3 (Build tree, Shapes), §5 (Build) and §14 (M3.1), with C-22, C-27 and K-8.

## What landed

- **Contracts.** `project/part` 0.5.0 adds `manufacture`, `PartManufacture`, ported from `record/part`: `relationship`, and for `different` the `state`, the `reason` and at least one volume tolerance (C-22). `store/job-owner` 0.1.0 is `owner.json` (`format`, `pid`, `start_time`, `host`). `store/receipt` 0.1.0 is the receipt's `recipe`, with `version_commit` and `inputs`. M3.7 and M3.9 add the rest of the receipt. `provider/protocol` 2.8.0 gives `KernelPartRequest` the optional `parameters` and `inputs`.
- **The job directory** (`benchhand_core.project.job`). `open_job` resolves the version to its commit once, by its name or its tag. Under the store lock it creates `tmp/job-<ulid>/` and `owner.json`, then it materialises the project's tree of that commit into `source/` from git blobs. Every folder is opened from the one above it, and no link is followed. A `tmp` that is a link is `build.path_refused`. A link in the version is skipped with `build.link_skipped`. Each `[build.inputs]` file is hashed as staged and must match the manifest's sha256 (`build.input_mismatch`). `write_receipt` writes the recipe.
- **The part requests** (`benchhand_core.kernel.part_plan`). `part_stages` reads the staged TOML and gives one `parts` stage per kernel. A part's kernel is its `kernel`, else `[build] kernel`, else build123d. Each request has the exact `[parameters]` (a long form becomes its value), the `[inputs]` bindings with the staged copy's path and sha256, and the declared manufactured state. A `font_path` binding is the stage's pinned font. A part is refused alone with `build.kernel_unknown`, `build.input_unbound`, `build.font_conflict` or its `part.toml`'s own findings. The module needs no git, so a kernel's test environment runs it.
- **The kernel** (`benchhand_kernel.model`, `build`, `part`). The hooks get one `Parameters` mapping: the request's parameters, a verified copy of each bound input and the font copy when the part binds `font_path`. A model's `PARAMS` is no longer merged. Reading a missing name fails the part with `parameters.missing`, even when the hook catches the `KeyError`. A parameter that no hook reads is a `parameters.unused` warning in the record. A part that binds another font than the stage pins fails with `kernel.font_unusable`.
- **Fixtures.** The sweep, bracket and sheet fixtures relied on the kernel merging `PARAMS`, so their defaults move into `part.toml`. The lamp's models import `safe_cut`, `safe_fuse` and `safe_intersect` from `benchhand_sdk`, which every kernel environment holds, where the reference imported `cadmodel.safe`, which none does. `test_lamp_fixtures.py` allows that one line and regenerates the lamp's `derived.json`.

## Acceptance

| Acceptance | Test |
|---|---|
| After the save, the working file, the font and the live machine change; the build uses the saved bytes | `packages/benchhand-core/tests/project/test_job.py::test_after_the_save_the_working_file_the_font_and_the_live_machine_change_and_the_job_stages_the_saved_bytes` |
| The receipt's hashes equal the version tree's | `test_job.py::test_the_receipt_s_hashes_are_the_version_tree_s` |
| The engraved base builds from TOML alone; changing `engraving` changes its geometry | `providers/kernel/tests/kernel/test_toml_parameters.py::test_the_engraved_base_builds_from_toml_alone_and_its_engraving_changes_its_geometry` (CadQuery suite) |
| Removing `text_size` fails the part with `parameters.missing` [K-8] | `test_toml_parameters.py::test_the_engraved_base_without_text_size_fails_with_parameters_missing` |
| A declared different state builds both states | `test_toml_parameters.py::test_a_declared_different_state_builds_both_states` |
| A hook without a declaration is `kernel.manufacture_refused` | `test_toml_parameters.py::test_a_build_manufacture_hook_without_a_declaration_is_manufacture_refused` |
| Per-part kernel dispatch | `test_job.py::test_each_part_is_dispatched_on_its_own_kernel` |

## Known gaps

- **The `model.*` tools on version trees (C-27) are not done.** `model.export`, `inspect`, `interference`, `mass_props` and `measure` still resolve parts through `storage.layout`. A v8 version has no built geometry until M3.7 and M4.3, so each tool would have to build its parts in a job directory first. That needs a per-kernel link (`HostLink` picks one provider) and v8 declarations and placements. The wheel acceptance on a saved `lamp-fdm` is open too, so M5.7f can't delete `storage/` yet.
- **No sweep of job directories.** `owner.json` is written, and nothing reads it yet (design-v8.7 §9).
- **No build job.** Nothing calls `open_job` and `part_stages` outside the tests. `model.build` and its journal are M3.7.
- **One solid per part.** `expectedSolids` is 1, because v8's `part.toml` declares no components.
