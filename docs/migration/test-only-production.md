<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Production code that only tests reach

**Status: awaiting the owner's sign-off.** Nothing listed here is deleted. Bead `bhn-g8b96` (item 1) asks for the list after the M5 wiring, and the owner decides, per line, whether to delete, move into test support, or keep for a later wiring bead.

The first audit (`audit-cx`, 2026-12-22) found 76 symbols and 28 modules. Of the 31 modules its list names, the M5 wiring has since reached 23 (for example `flow/transition`, `kernel/build`, `kernel/keys`, `process/run`, `project/checks/run`), 2 were false positives (the kernel adapters, loaded by name) and 6 remain below. This list is a recompute on `origin/main` at `2c1718bc9`.

## Method

- **Symbols.** `vulture --min-confidence 60` over the source trees only (`packages/*/src`, `providers/*/src`), with the `[tool.vulture]` ignore lists of `pyproject.toml`. An AST scan then keeps a hit only when the name is read in no source, tool, config or contract file (a name in `__all__`, a docstring or a comment is not a read) and at least one test file reads it. Every line below names the test files that do.
- **Modules.** An import graph over every module in `packages/*/src` and `providers/*/src`, a parent package's `__init__` counted as imported with its child. The roots are the `pyproject.toml` scripts and entry points, `__main__` modules, modules named in `Taskfile.yml`, `mise.toml` or `pyproject.toml`, module names held as strings in source (`"pkg.mod:name"`, `WORK` tables, `import_module`), and files run by path. A module is listed when no root reaches it.
- **Published API.** Every candidate is then screened for membership of an API that code outside this repository can use: a name exported from a package's `__init__` (its `__all__`), a name in the generated Python API reference (`site/scripts/python-api.mjs` renders each exported name and the public members of an exported class, for `benchhand-contracts`, `benchhand-provider` and `benchhand-sdk`), and the provider kit (the whole of `benchhand-provider`, including `conformance/`). A hit in any of them moves to "Keep: public API" below. No other candidate is exported from an `__init__`.
- **Planned wiring.** `bd search` on each module name and symbol name finds no open bead that names it. Read that as "no open bead says so", not as a decision.

## Modules no production root reaches

Each is imported by no other source module, except where a line says it is imported by a module above it in the list.

| Module | Lines | Evidence |
| --- | --- | --- |
| `benchhand_core/cel/parameters.py` | 227 | Imported by no source module; read by `packages/benchhand-core/tests/cel/test_check.py`. Documented in `docs/contract/cel.md`. |
| `benchhand_core/cel/dimensions.py` | 369 | Imported only by `cel/parameters.py`; no test imports it directly. |
| `benchhand_core/cel/reads.py` | 83 | Imported by no source module; read by `packages/benchhand-core/tests/cel/test_reads.py`. |
| `benchhand_core/kernel/trees.py` | 285 | Imported by no source module; read by `packages/benchhand-core/tests/kernel/test_trees.py` and `providers/kernel/tests/kernel/test_assemble.py`. `providers/kernel/src/benchhand_kernel/assemble.py` names it in a docstring as the host's resolver, and no host code calls it. |
| `benchhand_core/providers/jobs.py` | 211 | Imported by no source module; read by `packages/benchhand-core/tests/api/test_provider_jobs.py` and `test_provider_selection.py`. |
| `benchhand_core/record/calibration.py` | 213 | Imported by no source module; read by `packages/benchhand-core/tests/record/test_calibration_select.py`. |
| `benchhand_core/record/profile/questions.py` (and the package `__init__`) | 220 | Imported by no source module; read by `packages/benchhand-core/tests/record/profile/test_questions.py` and `tests/test_project_profile_contracts.py`. It is the port home of `skills/cad-flow/scripts/flow_profile.py` (status `partial`) in `docs/architecture/reference-map.yaml:385`, and `check_homes` in `tools/map/reference_map/coverage.py:112-122` refuses a partial or ported entry whose home is gone, so deleting it also needs a map change. |
| `benchhand_core/record/rules/assembly_steps.py` | 119 | Imported by no source module; ten test files read it, for example `packages/benchhand-core/tests/record/test_assembly_budget.py`. `project/checks/order.py` names it in a docstring only. It is the port home of `skills/cad-record/scripts/assembly_operations.py` (status `partial`) in `docs/architecture/reference-map.yaml:722`; `check_homes` (`tools/map/reference_map/coverage.py:112-122`) refuses its removal unless the map changes too. |
| `benchhand_core/record/rules/steps/access.py` | 198 | Imported only by `assembly_steps.py`; read by `packages/benchhand-core/tests/project/checks/test_assembly_order.py`. |
| `benchhand_core/record/rules/steps/placement.py` | 284 | Imported only by `assembly_steps.py`; no test imports it directly. |
| `benchhand_core/record/rules/steps/validate.py` | 258 | Imported only by `assembly_steps.py`; no test imports it directly. |
| `benchhand_core/record/rules/bom.py` | 376 | Imported by no source module; read by `packages/benchhand-core/tests/record/test_record_bom_commodity.py`. |
| `benchhand_core/record/rules/interfaces.py` | 162 | Imported by no source module; read by `packages/benchhand-core/tests/record/test_existing_parts.py`. It is named as the port home of `skills/cad-record/scripts/design_rules.py` (status `planned`) in `docs/architecture/reference-map.yaml:757`; `check_homes` only checks partial and ported entries, so removal passes that check, but the map then names a file that is gone. |
| `benchhand_core/record/rules/role_checks.py` | 104 | Imported by no source module; read by `packages/benchhand-core/tests/record/test_assembly_roles.py`. |

## Modules no root reaches and no test reads

These are unreferenced by any file in the repository: no source, tool, test, config or contract names them.

| Module | Lines | Evidence |
| --- | --- | --- |
| `benchhand_core/record/parameters.py` | 51 | `grep` for `record.parameters` and `import parameters` finds nothing outside the file. |
| `benchhand_core/record/print_settings.py` | 55 | No module imports it, and no test or tool names it. |
| `benchhand_core/tools/envelopes.py` | 30 | `no_provider_envelope` has no caller anywhere. |
| `benchhand_core/tools/reads.py` | 125 | `Reads`, `reporting` and `reporting_packaged` have no caller anywhere. |

## Symbols that only tests read

Each line is `path:line kind name: test files that read it`. Paths are from the repository root.

- `packages/benchhand-core/src/benchhand_core/cel/rule_lists.py:83` variable `compiles`: `packages/benchhand-core/tests/cel/test_rule_lists.py`, `packages/benchhand-core/tests/cel/test_shipped_rule_lists.py`
- `packages/benchhand-core/src/benchhand_core/config/write.py:89` function `append_to_list`: `packages/benchhand-core/tests/config/test_config_write.py`
- `packages/benchhand-core/src/benchhand_core/envelope/handle_rows.py:91` class `RegistryTools`: `packages/benchhand-core/tests/envelope/test_retrieve.py`
- `packages/benchhand-core/src/benchhand_core/envelope/limits.py:42` variable `STORE_RESULT_MAX_BYTES`: `packages/benchhand-core/tests/envelope/test_store.py`
- `packages/benchhand-core/src/benchhand_core/envelope/limits.py:46` variable `STORE_SESSION_MAX_BYTES`: `packages/benchhand-core/tests/envelope/test_store.py`
- `packages/benchhand-core/src/benchhand_core/envelope/limits.py:50` variable `STORE_SESSION_MAX_RESULTS`: `packages/benchhand-core/tests/envelope/test_store.py`
- `packages/benchhand-core/src/benchhand_core/envelope/limits.py:54` variable `HANDLE_MAX_ROWS`: `packages/benchhand-core/tests/envelope/test_retrieve.py`
- `packages/benchhand-core/src/benchhand_core/envelope/store.py:332` method `session_bytes`: `packages/benchhand-core/tests/config/test_limits_in_force.py`, `packages/benchhand-core/tests/envelope/test_store.py` (+1)
- `packages/benchhand-core/src/benchhand_core/envelope/store.py:338` method `session_results`: `packages/benchhand-core/tests/api/test_result_retrieve.py`, `packages/benchhand-core/tests/api/test_retrieve_dispatch.py` (+5)
- `packages/benchhand-core/src/benchhand_core/envelope/store.py:344` method `session_handles`: `packages/benchhand-core/tests/envelope/test_retrieve.py`, `packages/benchhand-core/tests/envelope/test_store.py`
- `packages/benchhand-core/src/benchhand_core/envelope/store.py:350` method `open_sessions`: `packages/benchhand-core/tests/envelope/test_store.py`
- `packages/benchhand-core/src/benchhand_core/freecad/unpack.py:274` function `extract_zip`: `packages/benchhand-core/tests/freecad/test_freecad_install.py`
- `packages/benchhand-core/src/benchhand_core/jobs/journal.py:211` variable `kept_unverifiable`: `packages/benchhand-core/tests/test_job_journal.py`
- `packages/benchhand-core/src/benchhand_core/jobs/journal.py:736` property `refused_writes`: `packages/benchhand-core/tests/test_job_journal.py`
- `packages/benchhand-core/src/benchhand_core/jobs/staging.py:328` function `job_ended`: `packages/benchhand-core/tests/test_job_work.py`
- `packages/benchhand-core/src/benchhand_core/kernel/header.py:115` method `dependency_names`: `packages/benchhand-core/tests/kernel/test_header.py`
- `packages/benchhand-core/src/benchhand_core/kernel/header.py:243` function `default_header`: `packages/benchhand-core/tests/kernel/test_header.py`, `providers/kernel/tests/kernel/test_build.py`
- `packages/benchhand-core/src/benchhand_core/kernel/header.py:272` function `group_by_kernel`: `packages/benchhand-core/tests/kernel/test_header.py`
- `packages/benchhand-core/src/benchhand_core/kernel/keys.py:248` function `part_files`: `packages/benchhand-core/tests/kernel/test_keys.py`
- `packages/benchhand-core/src/benchhand_core/kernel/keys.py:288` function `assembly_key`: `packages/benchhand-core/tests/kernel/test_keys.py`
- `packages/benchhand-core/src/benchhand_core/kernel/keys.py:350` function `decide_reuse`: `packages/benchhand-core/tests/kernel/test_keys.py`
- `packages/benchhand-core/src/benchhand_core/kernel/scene.py:576` function `load_scene`: `packages/benchhand-core/tests/checks/test_motion.py`, `packages/benchhand-core/tests/checks/test_mount.py` (+7)
- `packages/benchhand-core/src/benchhand_core/kernel/trees.py:252` function `assembly_tree`: `packages/benchhand-core/tests/kernel/test_trees.py`
- `packages/benchhand-core/src/benchhand_core/kernel/trees.py:261` function `part_tree`: `packages/benchhand-core/tests/kernel/test_trees.py`
- `packages/benchhand-core/src/benchhand_core/middleware/chain.py:220` method `_with_steps`: `packages/benchhand-core/tests/api/conftest.py`, `packages/benchhand-core/tests/api/provider_discovery/test_input_files.py` (+12)
- `packages/benchhand-core/src/benchhand_core/middleware/containment.py:138` function `contained_name`: `packages/benchhand-core/tests/middleware/test_containment.py`
- `packages/benchhand-core/src/benchhand_core/middleware/findings.py:42` variable `AUDIT_FAILED`: `packages/benchhand-core/tests/middleware/test_chain.py`
- `packages/benchhand-core/src/benchhand_core/middleware/findings.py:43` variable `PROVENANCE_FAILED`: `packages/benchhand-core/tests/middleware/test_chain.py`
- `packages/benchhand-core/src/benchhand_core/middleware/provenance.py:70` method `from_manifest`: `packages/benchhand-core/tests/middleware/test_allowlists.py`
- `packages/benchhand-core/src/benchhand_core/middleware/step.py:190` property `read_to_end`: `packages/benchhand-core/tests/api/test_provider_lifetime.py`, `packages/benchhand-core/tests/middleware/test_reserved_inputs.py` (+1)
- `packages/benchhand-core/src/benchhand_core/middleware/step.py:334` method `reserve_input`: `packages/benchhand-core/tests/middleware/test_reserved_inputs.py`
- `packages/benchhand-core/src/benchhand_core/middleware/step.py:342` method `open_reserved`: `packages/benchhand-core/tests/middleware/test_reserved_inputs.py`
- `packages/benchhand-core/src/benchhand_core/middleware/step.py:363` method `read_input_matching`: `packages/benchhand-core/tests/middleware/test_provenance_step.py`, `packages/benchhand/tests/test_cli_config_provenance.py`
- `packages/benchhand-core/src/benchhand_core/providers/connection.py:411` method `set_client_log_level`: `packages/benchhand-core/tests/api/provider_host/test_requests.py`, `packages/benchhand-core/tests/api/provider_host/test_sinks.py`
- `packages/benchhand-core/src/benchhand_core/providers/diagnostics.py:45` variable `INPUT_UNSUPPORTED`: `packages/benchhand-core/tests/api/provider_host/test_outcomes.py`
- `packages/benchhand-core/src/benchhand_core/providers/discovery.py:201` method `unserved_hook`: `packages/benchhand-core/tests/api/provider_discovery/test_authorization.py`, `packages/benchhand-core/tests/config/test_provider_authority_launch.py`
- `packages/benchhand-core/src/benchhand_core/providers/environments/builder.py:229` variable `changed_from`: `packages/benchhand-core/tests/api/provider_environments/test_builder.py`
- `packages/benchhand-core/src/benchhand_core/providers/environments/lock.py:231` function `lock_missing_for_builtin`: `packages/benchhand-core/tests/api/provider_environments/test_lock.py`
- `packages/benchhand-core/src/benchhand_core/providers/environments/store.py:100` function `prebuilt_root`: `packages/benchhand-core/tests/api/provider_environments/test_store.py`, `packages/benchhand-core/tests/test_import_boundary.py`
- `packages/benchhand-core/src/benchhand_core/providers/jobs.py:201` function `provider_request_spec`: `packages/benchhand-core/tests/api/test_provider_jobs.py`
- `packages/benchhand-core/src/benchhand_core/project/drafts.py:90` variable `pruned_results`: `packages/benchhand-core/tests/project/test_retention.py`
- `packages/benchhand-core/src/benchhand_core/project/open.py:209` variable `initialised`: `packages/benchhand-core/tests/project/test_open.py`
- `packages/benchhand-core/src/benchhand_core/record/rules/interfaces.py:141` function `existing_check`: `packages/benchhand-core/tests/record/test_existing_parts.py`
- `packages/benchhand-core/src/benchhand_core/record/rules/roles.py:100` variable `stowed`: `packages/benchhand-core/tests/record/test_assembly_roles.py`
- `packages/benchhand-core/src/benchhand_core/record/rules/steps/placement.py:106` variable `retainers`: `packages/benchhand-core/tests/record/test_assembly_steps_place.py`
- `packages/benchhand-core/src/benchhand_core/storage/atomic.py:443` function `create_synced_files`: `packages/benchhand-core/tests/storage/test_atomic.py`
- `providers/kernel/src/benchhand_kernel/adapters/build123d.py:31` function `load_shape`: `providers/kernel/tests/kernel/pool_work.py`, `providers/kernel/tests/kernel/test_build.py` (+4)
- `providers/kernel/src/benchhand_kernel/adapters/cadquery.py:37` function `load_shape`: `providers/kernel/tests/kernel/pool_work.py`, `providers/kernel/tests/kernel/test_build.py` (+4)
- `providers/kernel/src/benchhand_kernel/drawing/hatch.py:266` function `trapezoids`: `providers/kernel/tests/unit/test_section_hatch.py`
- `providers/kernel/src/benchhand_kernel/drawing/hatch.py:284` function `polygon_area`: `providers/kernel/tests/unit/test_section_hatch.py`
- `providers/kernel/src/benchhand_kernel/drawing/resolved.py:77` property `square_ends`: `providers/kernel/tests/kernel/test_drawing_linear.py`
- `providers/kernel/src/benchhand_kernel/mesh.py:62` variable `bbox_mm`: `providers/kernel/tests/unit/test_mesh.py`
- `providers/kernel/src/benchhand_kernel/measure.py:404` function `overlap_components`: `providers/kernel/tests/kernel/test_collision_kinematics.py`, `providers/kernel/tests/kernel/test_joint_sweep.py`
- `providers/kernel/src/benchhand_kernel/measure.py:706` function `_ray_length`: `providers/kernel/tests/kernel/test_inspect.py`

## Fields written and never read

- `packages/benchhand-core/src/benchhand_core/kernel/build_job.py:551` field `product_glb` (declared) and `:1839` (`built.product_glb = files["productGlb"].data`, the only assignment): no source, tool or test reads the field. `packages/benchhand-core/tests/viewer/glb_support.py:192` defines a separate test helper also named `product_glb`, and `test_viewer.py` calls that helper, not the field. Nothing reads the field, so it can go with its assignment.

## Keep: public API

These have no in-repo production caller and at least one test reads them, so the method lists them. The owner should not delete them on that evidence, because code outside this repository can use them. The screen in "Method" excludes them.

- `packages/benchhand-provider/src/benchhand_provider/context.py:111` method `Context.open_out`. `Context` is in `benchhand_provider/__init__.py` `__all__`, `site/scripts/python-api.mjs` renders a class's public methods, and `site/src/content/docs/guides/writing-a-provider.md` points provider authors to that reference. An installed external provider can stream artifacts through it. Test: `packages/benchhand-provider/tests/test_runtime.py`.
- `packages/benchhand-provider/src/benchhand_provider/conformance/fake_provider.py` (module, 332 lines) and its `NOT_SENT` (`:194`): the conformance kit's host half, run as `python -m benchhand_provider.conformance.fake_provider`; `specs/010-provider-runtime/data-model.md:143` documents it. Test: `packages/benchhand-core/tests/api/provider_host/test_fake_provider.py`.
- `packages/benchhand-provider/src/benchhand_provider/conformance/messages.py:77` function `example_at`: the same kit. Test: `packages/benchhand-provider/tests/test_conformance.py`.

## Symbols no file reads, in code the vulture gate skips

`[tool.vulture] paths` lists `packages`, `tools` and two test paths, so `providers/` is not scanned by `task deadcode`. A plain `vulture providers` run finds these with no reader in source, tests, tools or contracts:

- `providers/kernel/src/benchhand_kernel/assembly_step.py:43` variable `EPSILON`
- `providers/kernel/src/benchhand_kernel/drawing/resolved.py:108` variable `DrawnFeature`
- `providers/kernel/src/benchhand_kernel/drawing/section.py:77` variable `FRAME_AXES`

The same run's other hits are not dead code: the `@provider.hook` functions `render_hook` and `mesh_hook` (`providers/solver-calculix/src/benchhand_solver_calculix/provider.py:238`, `:371`), the attribute names of MuJoCo, FreeCAD, OCC and PyVista objects (`scene.py`, `document_export_job.py`, `glb.py`, `render.py`, `cadquery.py`), and names in test files.

## Hits left out as false positives

- `benchhand/flag_provider.py`: the five `resolve_*_details` methods are the OpenFeature provider interface, which the SDK calls.
- `benchhand_core/preview/host.py:243` `handle_error`: `socketserver` calls it by name.
- `benchhand_kernel/adapters/build123d.py` and `cadquery.py` as modules: `adapters/__init__.py:77` loads them with `importlib.import_module`. Their `load_shape` functions stay in the symbol list because no code calls them.
- `benchhand_sdk/describe.py`: `packages/benchhand-sdk/hatch_build.py` imports it.
- `benchhand_core/flow/expressions.py`: reached only from `tools/cel_crosscheck/cel_crosscheck/run.py`, a development tool that is not shipped. The owner may treat it as test-only. It is left out of the lists above because a tool does reach it.
- `benchhand_core/flow/project_lists.py`: reached only from `tools/celcheck/wheel_smoke.py:139-146`, which `task celcheck-wheel` runs; no shipped source imports it (`flow/loader.py:322` names it in a docstring), and `packages/benchhand-core/tests/flow/test_project_lists.py` reads it. It is left out for the same reason as `flow/expressions.py`.
- `benchhand_kernel/assemble.py:221` `assemble_models` and `benchhand_kernel/part.py:354` `build_part`: the pool loads them by name from the `WORK` strings (`assemble.py:51`, `build.py:52`).
- `benchhand_dynamics_mujoco/scene.py:334` `limited`: an attribute name of a MuJoCo object.
- The generated `benchhand_contracts/models/**/*_schema.py` modules: `middleware/validation.py:116` loads them by name.

## Out of scope for this list

The complexity outliers of item 2 (`inventory.scan`, `csv_edit.strip_numbers`, `quality.stated_conditions`, `calibration.select`, `compare._compared`, `normalise._collapse_any_of`) were reduced by `bhn-drppz` (PR #1016) and no longer exceed complexipy 15; see the pull request for this file.
