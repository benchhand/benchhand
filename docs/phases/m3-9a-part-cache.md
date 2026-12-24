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

- **Contracts.** `store/part-key` 0.1.0, the key document `{schema: "benchhand.part-key/1", pn, request, files, part, inputs, material, machine, runtime, solver, sheet, processes, benchhand_version}`, and `store/part-cache-entry` 0.1.0, `entry.json` of `<C>/part-cache/<key>/`.
- **The key** (`benchhand_core.kernel.part_key`). `key_document` reads the job's staged source: the request `part_stages` gives, without its paths; the sha256 of each staged file under `parts/<PN>/` and `lib/` but `part.toml`; the consumed `part.toml` fields (`material`, `process`, `kernel`, `model`, `step`, `manufacture`, `parameters`, `inputs`, the part's process hints and `load_case`); each bound input's staged sha256 by parameter, the font's included; the part's `materials.toml` entry or the plugin's built-in material; the machine snapshot's field values; the kernel's environment key; the plugin's `{id: version}`; and the benchhand version. `part_key` is the sha256 of its RFC 8785 bytes. A part has no key, so it is never reused, when its runtime has none, or when its `part.toml`, `materials.toml` or machine snapshot doesn't validate, or when its staged folder or `lib/` holds a link.
- **The cache** (`benchhand_core.kernel.part_cache`). `store` writes `entry.json`, `measurements.json` and `outputs/` to a temporary folder, each file synced. It then renames the folder into place under the project's store lock and syncs `part-cache/`. It keeps a sound entry, or one marked not reusable, and replaces a damaged one. `lookup` takes no lock. It is a hit only when the entry's key document equals the computed one, `reusable` is true, the read-back is valid with the declared solids, and every output and `measurements.json` is a regular file, read with no link followed, with its recorded size and sha256. The hit gives exactly the bytes it hashed. No entry is a plain miss. Any other mismatch is a miss with `cache.entry_damaged` (info).
- **The accessor.** `keys.runtime` asks `EnvironmentKeys.preflight`, which `ProviderHost` serves, and a `ProviderFailure` gives no key. The stand-in and `ResolvedEnvironment` are deleted.

## Acceptance

| Acceptance | Test | On origin/main |
|---|---|---|
| The key document covers every input the part consumes | `packages/benchhand-core/tests/kernel/test_part_key.py::test_the_part_key_changes_with_every_input_the_part_consumes`: a byte of `model.py` and of a `lib/` helper, a consumed `part.toml` field, a parameter, a `[hints.fdm]` value, the bound font's bytes, the material's FDM sub-table, a machine-snapshot field, the environment key, the FDM plugin's version and the benchhand version each give a new key | fails (no module) |
| The key never reads the version name | `test_part_key.py::test_the_part_key_never_reads_the_version_name`: 0.1.0 and, after a change and its revert, 0.3.0 give every lamp part the same key, through a new tag message, job directory and clock. So does 0.4.0 after edits to `spec.md`, `flow.toml`, an occurrence's `at`, and a part's `title` and `finish` (heavy tier, 2.2 s) | fails (no module) |
| Unconsumed fields and another part's files stay out | `test_part_key.py::test_the_part_key_never_reads_a_field_no_kernel_result_reads` | fails (no module) |
| No key without an eligible runtime, with a staged link, or with a bad snapshot | `test_part_key.py::test_a_part_whose_runtime_has_no_key_has_no_key_document`, `::test_a_link_in_the_parts_staged_folder_gives_it_no_key`, `::test_a_machine_snapshot_that_doesnt_validate_gives_the_part_no_key` | fail (no module) |
| A stored part is found and gives the bytes it verified | `packages/benchhand-core/tests/kernel/test_part_cache.py::test_a_stored_part_is_found_and_gives_exactly_the_bytes_it_verified` | fails (no module) |
| A mismatch is a miss, never credit | `test_part_cache.py::test_an_entry_whose_bytes_dont_verify_is_a_miss_never_credit` (seven kinds of damage), `::test_an_entry_whose_read_back_failed_is_a_miss`, `::test_a_key_document_with_a_changed_input_misses_the_stored_entry` | fail (no module) |
| A store replaces a damaged entry and keeps a sound one | `test_part_cache.py::test_a_store_over_a_damaged_entry_replaces_it_and_over_a_sound_one_keeps_it` | fails (no module) |
| The runtime asks spec 010's preflight accessor | `packages/benchhand-core/tests/kernel/test_keys.py::test_an_accessor_that_refuses_gives_no_key_and_nothing_is_reused`, and the rest of `test_keys.py` against a fake of `preflight`; `ProviderHost` is typed as an `EnvironmentKeys` | fails (`runtime` calls `resolve_environment`) |

## Known gaps

- **The build job doesn't use the cache yet.** Reuse in a build, the receipt's `parts` rows and the binding are M3.9.
- **No `<C>/large/`.** Decision 42's large-file store isn't on main, so every output is held in its entry's folder.
- **Store conflicts and eviction.** A second store of a key keeps the first entry and says nothing. `cache.store_conflict` and `reusable: false` marking, the 5-entry eviction and the sweep of a temporary `.store-*` folder that a crash leaves are M3.10.
- **The material is keyed as its whole `materials.toml` entry.** Design-v8.7 keys only the part's process sub-table. Keying every sub-table means an edit to `[petg.sheet]` also misses the FDM parts: a needless rebuild, never a wrong hit.
- **A hit holds its bytes in memory.** Each output is read whole, at most 1 GiB, so the bytes the caller copies are the bytes that were hashed.
- **`solver` and `sheet`** are taken when a caller gives them. No caller does yet (§6 Static analysis, §6 Sheet metal).
