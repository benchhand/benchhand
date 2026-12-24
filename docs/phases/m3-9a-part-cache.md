<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.9a: the part-cache key, store, lookup and verification as a library

Bead bhn-ni4ib.39, a standalone slice of M3.9 (bhn-ni4ib.10). Design-v8.7 §9 Part cache and §14 (M3.9). M3.9 keeps the build job's use of it: reuse in a build, the receipt's `parts` rows and the binding.

## Already on main

- `kernel/keys.py` (spec 016): `part_key` over a spec-016 request, the runtime rule (`runtime`, `eligible`, `reuse_unkeyed`) and `stands_in` over a staged build. The runtime still asked a stand-in accessor, `STUB(bhn-cy83)`, which gave no key.
- Spec 010's preflight accessor, `ProviderHost.preflight` (`providers/host.py`), with its own tests in `api/test_provider_discovery.py`.
- No key document, part-cache store, lookup or verification.

## What landed

- **Contracts.** `store/part-key` 0.1.0, the key document `{schema: "benchhand.part-key/1", pn, request, files, part, inputs, outputs, material, machine, runtime_key, solver, sheet, processes, benchhand_version}`, and `store/part-cache-entry` 0.1.0, `entry.json` of `<C>/part-cache/<key>/`.
- **The key** (`benchhand_core.kernel.part_key`). `key_document` reads the job's staged source:
  - the request `part_stages` gives, without its paths. Its outputs are keyed by file name, so whether it asks for the features document is keyed, and so is the name the STEP header records. The module docstring says why each field left out can't change a result;
  - the sha256 of each staged file under `parts/<PN>/` and `lib/`, but `part.toml`;
  - the consumed `part.toml` fields: `material`, `process`, `kernel`, `model`, `step`, `manufacture`, `parameters`, `inputs`, the part's process hints and `load_case`;
  - each bound input by parameter, the font included: the file name of the copy the model gets, and the sha256 of the staged bytes, hashed when the key is built;
  - the output roles the entry must hold: `step`, `glb`, `manufacture-step` for a different manufacturing state, `features` when the request asks for it, and the roles the build's plan (`DispatchPlan.outputs`) gives the part's plugin, such as `print/LMP-0001.3mf`. The plan is a required input. Its roles for the part must be the ones the plugin plans, or `key_document` raises `ValueError`;
  - the part's `materials.toml` entry or the plugin's built-in material, and the machine snapshot's field values;
  - the kernel's environment key, the plugin's `{id: version}` and the benchhand version;
  - `solver-calculix`'s environment key for a part with a `[[load_case]]`, and `sheet-flatmat`'s for a part of the `sheet` process. Both are required inputs and may be None. A part they serve gets no key without them, and a part they don't serve never keys them.

  `part_key` is the sha256 of the RFC 8785 bytes of the document's typed form. Each array is `["l", items]`, each integer `["i", digits]` and each other number `["f", float.hex]`. So `-0.0` and `0.0` get different keys, and so do `3` and `3.0`. A part has no key, so it is never reused, when:
  - its runtime has none;
  - a bound copy's bytes aren't the ones its ref records;
  - a number isn't finite;
  - its `part.toml`, `materials.toml` or machine snapshot doesn't validate;
  - its staged folder or `lib/` holds a link;
  - its machine snapshot isn't a regular file. The snapshot is opened with `O_NONBLOCK`, so a FIFO can't stall it.
- **The parameters' order.** `part_stages` sends each part's parameters in name order, so the order of the `part.toml` lines changes neither the order a model's hook iterates nor the key.
- **The cache** (`benchhand_core.kernel.part_cache`). `part-cache/` is opened from git's common dir with no link followed below it, and every lookup, publication and removal goes through its descriptor. A linked folder on the way is a damaged miss for a lookup and `LinkedFolderError` for a store, with nothing written. `store` writes `entry.json`, `measurements.json` and `outputs/` to a temporary folder, each file synced. It then renames the folder into place under the project's store lock, never over anything there, and syncs `part-cache/`. It keeps a sound entry, or one marked not reusable, and replaces a damaged one. `lookup` takes no lock. It is a hit only when all of these hold:
  - `entry.json` is strict JSON that the contract's schema accepts, validated with no coercion;
  - the entry's key document gives the computed key, and `reusable` is true;
  - the read-back is valid with the declared solids;
  - the outputs are exactly the key document's roles, each once;
  - every output and `measurements.json` is a regular file of its recorded size. Type and size are checked before it is opened with `O_NONBLOCK`, and it is read with no link followed and checked against its sha256.

  The hit gives exactly the bytes it hashed. No entry is a plain miss. Any other mismatch is a miss with `cache.entry_damaged` (info).
- **The accessor.** `keys.runtime` asks `EnvironmentKeys.preflight`, which `ProviderHost` serves, and a `ProviderFailure` gives no key. The stand-in and `ResolvedEnvironment` are deleted.

## Acceptance

| Acceptance | Test | On origin/main |
|---|---|---|
| The key document covers every input the part consumes | `packages/benchhand-core/tests/kernel/test_part_key.py::test_the_part_key_changes_with_every_input_the_part_consumes`: a byte of `model.py` and of a `lib/` helper, a consumed `part.toml` field, a parameter, a `[hints.fdm]` value, the bound font's bytes, the material's FDM sub-table, a machine-snapshot field, the environment key, the FDM plugin's version and the benchhand version each give a new key | fails (no module) |
| The key never reads the version name | `test_part_key.py::test_the_part_key_never_reads_the_version_name`: the staged lamp in another job directory, with another version name, message and time in its manifest, gives every part the same key (0.1 s, so it runs on PRs) | fails (no module) |
| Unconsumed fields and another part's files stay out | `test_part_key.py::test_the_part_key_never_reads_a_field_no_kernel_result_reads` | fails (no module) |
| No key without an eligible runtime, with a staged link, or with a bad snapshot | `test_part_key.py::test_a_part_whose_runtime_has_no_key_has_no_key_document`, `::test_a_link_in_the_parts_staged_folder_gives_it_no_key`, `::test_a_machine_snapshot_that_doesnt_validate_gives_the_part_no_key` | fail (no module) |
| A stored part is found and gives the bytes it verified | `packages/benchhand-core/tests/kernel/test_part_cache.py::test_a_stored_part_is_found_and_gives_exactly_the_bytes_it_verified` | fails (no module) |
| A mismatch is a miss, never credit | `test_part_cache.py::test_an_entry_whose_bytes_dont_verify_is_a_miss_never_credit` (ten kinds of damage), `::test_an_entry_whose_read_back_failed_is_a_miss`, `::test_a_key_document_with_a_changed_input_misses_the_stored_entry` | fail (no module) |
| A store replaces a damaged entry and keeps a sound one | `test_part_cache.py::test_a_store_over_a_damaged_entry_replaces_it_and_over_a_sound_one_keeps_it` | fails (no module) |
| A linked `part-cache/` is refused, its target untouched | `test_part_cache.py::test_a_linked_cache_root_is_refused_without_touching_its_target` | fails on f7243248 (the store doesn't raise, and removes the target's `keep.txt`) |
| The key keeps every distinction the model sees | `test_part_cache.py::test_signed_zero_parameter_change_misses_the_cache`, `::test_an_integer_and_a_float_of_one_value_are_different_keys`, `::test_a_number_that_isnt_finite_has_no_key_and_misses`; `test_part_key.py::test_a_signed_zero_parameter_changes_the_key`, `::test_reordered_parameters_keep_the_key_and_the_model_iteration_order` | fail on f7243248 |
| A bound input's name and current bytes are keyed | `test_part_key.py::test_renaming_a_bound_input_changes_the_key_when_the_model_sees_the_name`, `::test_a_staged_font_changed_after_planning_cannot_hit` | fail on f7243248 |
| The outputs are exactly the planned roles | `test_part_cache.py::test_an_entry_whose_bytes_dont_verify_is_a_miss_never_credit[the STEP row and file removed, the GLB intact]`, `[the GLB listed again as the STEP]`, `::test_a_result_whose_outputs_arent_the_planned_roles_is_refused` | fail on f7243248 |
| Schema-invalid metadata is a damaged miss | `test_part_cache.py::test_schema_invalid_cache_metadata_is_a_damaged_miss` (`readback.valid = 1`, `reusable = "true"`, `size = true`, `key_document.material = null`) | fail on f7243248 |
| A FIFO in an entry is a damaged miss at once | `test_part_cache.py::test_an_entry_whose_bytes_dont_verify_is_a_miss_never_credit[an output replaced by a FIFO]` | hangs on f7243248 (pytest-timeout, 120 s) |
| The roles come from the plan and match the plugin's | `test_part_key.py::test_fdm_cache_requires_the_actual_planned_roles`: the real lamp plan stores and hits with `print/LMP-0001.3mf` and `.stl`, and an omitted plan, a plan without the STL, one with an extra role, or no plugin is refused | fails on e204808a (`KeyInputs` takes no plan; with the plan's roles given as `roles`, the schema refuses them) |
| Features on and off never stand in for each other | `test_part_key.py::test_drawing_features_on_and_off_give_two_keys_that_never_hit_each_other`; `providers/kernel/tests/kernel/test_toml_parameters.py::test_enabling_drawing_features_cannot_hit_a_features_disabled_entry`, against the real kernel: the invalid hook's features-off result is stored, the planner's request misses it, and its fresh build fails with `kernel.features_invalid` | fail on e204808a (one key for both; the real-kernel test hits) |
| An output's file name is keyed, its folder isn't | `test_part_key.py::test_an_output_file_name_is_keyed_and_its_folder_isnt` | fails on e204808a |
| A part a solver or the sheet provider serves needs its key | `test_part_key.py::test_a_part_with_a_load_case_has_no_key_without_the_solvers`, `::test_a_sheet_part_has_no_key_without_the_sheet_providers` | fail on e204808a |
| A FIFO machine snapshot gives no key at once | `test_part_key.py::test_a_fifo_machine_snapshot_gives_no_key_without_blocking` | hangs on e204808a (pytest-timeout, 15 s) |
| The runtime asks spec 010's preflight accessor | `packages/benchhand-core/tests/kernel/test_keys.py::test_an_accessor_that_refuses_gives_no_key_and_nothing_is_reused`, and the rest of `test_keys.py` against a fake of `preflight`; `ProviderHost` is typed as an `EnvironmentKeys` | fails (`runtime` calls `resolve_environment`) |

## Known gaps

- **The build job doesn't use the cache yet.** Reuse in a build, the receipt's `parts` rows and the binding are M3.9.
- **No `<C>/large/`.** Decision 42's large-file store isn't on main, so every output is held in its entry's folder.
- **Store conflicts and eviction.** A second store of a key keeps the first entry and says nothing. `cache.store_conflict` and `reusable: false` marking, the 5-entry eviction and the sweep of a temporary `.store-*` folder that a crash leaves are M3.10.
- **M3.9 passes the build's plan.** `KeyInputs.planned` is the `DispatchPlan`'s `outputs`. A plan that isn't the plugin's for the part raises, so it is a caller bug, never a wrong hit.
- **`3` and `3.0` share a key on this head.** The generated `part.toml` and request models type numeric parameters as floats, so both reach the model as `3.0` and one key is right. Once the request carries integers, the typed form keys the difference, because the key reads the request.
- **A bound font's file name is keyed** though the model gets the font as `font.ttf`: a renamed font file is a needless rebuild, never a wrong hit.
- **A reader in another language** recomputes the key only if its JSON parser keeps `-0.0` and `3.0` apart; JavaScript's doesn't.
- **The material is keyed as its whole `materials.toml` entry.** Design-v8.7 keys only the part's process sub-table. Keying every sub-table means an edit to `[petg.sheet]` also misses the FDM parts: a needless rebuild, never a wrong hit.
- **A hit holds its bytes in memory.** Each output is read whole, at most 1 GiB, so the bytes the caller copies are the bytes that were hashed.
- **`solver` and `sheet`** are required inputs, but no caller gives them yet (§6 Static analysis, §6 Sheet metal).
