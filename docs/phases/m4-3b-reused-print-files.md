<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.3b: a reused part brings its print files into the build

Bead bhn-dj75r, found by M4.3's lane (bhn-hdcaj.3). Design-v8.7 §9 Part cache and §2 (O19). Before this change, a part reused from the part cache had no print files. Its 3MF and STL read `output.missing` (`docs/phases/m3-7e-process-checks.md`, Departures), so a build with a cache hit failed `outputs_present`.

## What landed

- **The key holds the plugin.** A made part that a process plugin of the build serves is keyed with that plugin, its version and the roles the build's plan gives it, such as `print/LMP-0001.3mf` and `print/LMP-0001.stl` (`kernel/reuse.py`, `PartReuse.plugins` and `planned`). `kernel/part_key.py` already took these inputs. Until now the build passed none. A staged `part.toml` that names a process other than the one in the pinned record gives the part no key.
- **The entry holds the print files.** A part keyed with a plugin is stored after the plugin's run, with the bytes that run published at each of its roles (`build_job._store_printed`, `ProcessRun.data`). An entry holds every role its key lists, so a part with a planned file the run didn't publish isn't stored. A part with load cases waits for its solves too, as before.
- **A hit publishes them.** `reuse.place` publishes each plugin role of the entry at that role in the job directory, create-only. The lookup verified those bytes with the kernel's. The receipt lists each one with the entry, `part-cache/<key>`, as its producer. `outputs_present` counts a reused print file only while its role holds the bytes this build published (`_Rows.printed`). A file at that role that this build didn't publish, or one replaced since, still counts for nothing. The plugin's checks still run only over built parts, so a reused part's process checks read `check.not_run`. `fdm.print_readback` (M3.20) gets no credit from a reused file.
- **The key is the pinned inputs' key.** The build pins the record, then reads the key from the staged source. Before any lookup or store, `build_job._unpinned_key` checks the key against the inputs the kernel and the plugin get from the pinned record (`reuse.process_unpinned`): the part's fields, its hints among them, its material entry or the plugin's built-in material, and, for a part a plugin serves, the machine the build read. A key that differs, such as one read after the staged `part.toml` changed the orientation, gives `kernel.reuse_unkeyed`. The part is built and nothing is stored under that key. Without this check, an entry could hold print files in one orientation under the key of another, and a later clean build of the other orientation would reuse them and credit them (PR #1297 review round 1). The build keeps that key document, though, and checks the part's staged source against it again once the kernel has built it (`reuse.source_changed`), as it does for a keyed part. A `model.py` edited while the kernel built the part fails it with `build.source_changed`, and the build writes no receipt, so the edited geometry is never credited as the saved version (PR #1297 review round 2).
- **Binding.** `reuse.bound_key` recomputes a row's key with the plugin the row's key document names. The plugin must be one of `BOUND_PLUGINS`, the core's FDM plugin, at the recorded version. `reused_paths` names each plugin role at its own path, so `build_evidence` requires each reused print file to be listed with its entry as producer.

## Acceptance

Every test is in `packages/benchhand-core/tests/kernel/test_build_process.py`.

| Acceptance | Test | On origin/main |
|---|---|---|
| A second build of lamp-fdm with every part reused passes `outputs_present` for `print/*.3mf` and `*.stl` | `test_a_second_build_with_every_part_reused_publishes_each_print_file_from_its_entry` | fails (`KeyError: 'print/LMP-0001.3mf'`: the receipt lists no print file of a reused part) |
| An entry whose stored print file was altered never gives a pass from those bytes | `test_an_entry_whose_stored_print_file_was_altered_is_never_reused` | fails (the entry holds no STL to alter) |
| A row keyed with a plugin version the core doesn't ship binds nothing | `test_a_part_row_keyed_with_a_plugin_the_core_doesn_t_ship_binds_nothing` | passes (the old binding keys no plugin, so the row was unbound for another reason) |
| A print file replaced after the entry published it counts for nothing | `test_a_print_file_replaced_after_a_reused_part_s_entry_published_it_counts_for_nothing` (was `..._planted_for_a_part_reused_from_the_cache_...`). It asserts that the entry's file was there before the replacement | fails (`FileNotFoundError`: no file was published there to replace) |
| An orientation edited in the staged source after the record was pinned never poisons the cache: a later clean build of that orientation builds the part and lists both freshly exported files | `test_an_orientation_edited_after_the_record_was_pinned_never_poisons_the_cache` | fails on dc7e6a8e, the PR's head before the fix (`'reused' == 'built'`: B reused A's as-modelled files) |

## Departures

- **An altered stored print file gives `cache.entry_damaged` and a rebuild, not `output.reuse_unbound`.** The bead names `output.reuse_unbound`. The lookup verifies every file of an entry, the print files included, before it reuses any of them. So an entry whose STL isn't the bytes it recorded is damaged. The part is built and exported again, and the altered bytes are in no output. Reporting `output.reuse_unbound` instead would need a lookup that reuses a partly damaged entry and then fails the build. No such code was added.
- The first acceptance item is checked as "no print role is missing". No build writes `env/lock.txt` yet, so `outputs_present` reads `fail` on that role alone, for the first build as well as the second.

## Known gaps

- Every FDM part's key changes, so the first build after this lands misses every FDM entry that is already stored.
- PR #1279 (M3.20) landed first, so this branch (`impl/bhn-dj75r-r2`) re-cuts `process_stage.run_stage` and `build_job.py` on top of it. Both sides are kept. The print pair still passes through the one publisher, which now keeps the bytes it published (`ProcessRun.data`), and #1279's `readback.held` filters the live run's results and, in `_credited_process`, the final measured roles. A reused print file is listed with its entry as producer, and a built one with `kernel-build123d`, #1279's print kernel.
- **`fdm.print_readback` reads `unknown` with `check.not_run` for a reused part.** The brief asked for the readback to run over the print files a build publishes from an entry. The readback is part of #1279's `kernel/export` reply of the print pair, and no function or hook reads back files that already exist: `readback.held` only filters a result the live export gave. A hit sends no export, so it gets no readback. Rerunning the export would defeat the reuse and read other bytes than the ones published. So the plugin's checks of a reused part, the readback among them, stay `unknown` with `check.not_run`, never `pass`. The cache-hit test asserts this for every `fdm.*` pair and for `fdm.print_readback` by name. A build with every part reused can't pass the readback until a hook reads back published files.
- **The exporter's runtime isn't keyed.** #1279 exports every part's print pair on the build123d provider, so a CadQuery part's print files come from build123d. The key holds only the runtime of the provider that models the part (`runtime_key`). Keying the exporting provider's runtime needs a new field in `contracts/store/part-key.tsp`, so it is left to a follow-up bead, with a test that a change to the build123d key alone forces a CadQuery part to export again. Until then a stored entry's print files can outlive a change to the build123d environment, though their readback is never credited.
