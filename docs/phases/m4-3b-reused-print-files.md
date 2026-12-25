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
- **Binding.** `reuse.bound_key` recomputes a row's key with the plugin the row's key document names. The plugin must be one of `BOUND_PLUGINS`, the core's FDM plugin, at the recorded version. `reused_paths` names each plugin role at its own path, so `build_evidence` requires each reused print file to be listed with its entry as producer.

## Acceptance

Every test is in `packages/benchhand-core/tests/kernel/test_build_process.py`.

| Acceptance | Test | On origin/main |
|---|---|---|
| A second build of lamp-fdm with every part reused passes `outputs_present` for `print/*.3mf` and `*.stl` | `test_a_second_build_with_every_part_reused_publishes_each_print_file_from_its_entry` | fails (`KeyError: 'print/LMP-0001.3mf'`: the receipt lists no print file of a reused part) |
| An entry whose stored print file was altered never gives a pass from those bytes | `test_an_entry_whose_stored_print_file_was_altered_is_never_reused` | fails (the entry holds no STL to alter) |
| A row keyed with a plugin version the core doesn't ship binds nothing | `test_a_part_row_keyed_with_a_plugin_the_core_doesn_t_ship_binds_nothing` | passes (the old binding keys no plugin, so the row was unbound for another reason) |
| A print file replaced after the entry published it counts for nothing | `test_a_print_file_replaced_after_a_reused_part_s_entry_published_it_counts_for_nothing` (was `..._planted_for_a_part_reused_from_the_cache_...`) | passes (no file was published there to replace) |

## Departures

- **An altered stored print file gives `cache.entry_damaged` and a rebuild, not `output.reuse_unbound`.** The bead names `output.reuse_unbound`. The lookup verifies every file of an entry, the print files included, before it reuses any of them. So an entry whose STL isn't the bytes it recorded is damaged. The part is built and exported again, and the altered bytes are in no output. Reporting `output.reuse_unbound` instead would need a lookup that reuses a partly damaged entry and then fails the build. No such code was added.
- The first acceptance item is checked as "no print role is missing". The stand-in kernel writes no `env/lock.txt`, so `outputs_present` there reads `fail` on that role alone, for the first build as well as the second.

## Known gaps

- Every FDM part's key changes, so the first build after this lands misses every FDM entry that is already stored.
- PR #1279 (M3.20) also edits `process_stage.run_stage` and `build_job._processes`. Its print files still pass through the same publisher, which now keeps their bytes. The PR that lands second must re-cut those lines.
