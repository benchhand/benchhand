<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.10: part-cache publication, store conflicts and eviction

Bead bhn-ni4ib.11. Design-v8.7 §9 Part cache (Store, Eviction) and §14 (M3.10, WB27 to WB32) [O19, K-1, C-41]. It builds on M3.9a's store and lookup (`docs/phases/m3-9a-part-cache.md`) and M3.9's reuse in a build (`docs/phases/m3-9-part-reuse.md`).

## Already on main

- `kernel/part_cache.py`: an entry is written to `.store-<ulid>` under `<C>/part-cache/`, synced, and renamed into place under the store lock, never over anything there. A second store of a key kept the first entry and reported nothing, whatever it held.
- Entries live in git's common dir, so every worktree reads the same ones and no ref names them.
- No eviction, no sweep of a crashed store's folder, and no pause points in the store, the lookup or the build.

## What landed

- **Store conflicts [C-41].** When a store finds a sound entry under its key, it compares the sha256 of each output, by role, and the `measurements_sha256`. Equal: the store is dropped and reports nothing. Other: the kept entry's `entry.json` is replaced, under the lock, by one marked `reusable: false` (a synced new file renamed over it, then the folder synced). The build uses its own results and reports `cache.store_conflict` (warning). Later lookups of that key miss, so later builds build the part. An entry already marked not reusable is kept.
- **Eviction** (`part_cache.evict`). It runs under the store lock. For each part number it covers, it keeps the 5 newest entries by `at`, then by the job that made them, and removes the rest. It also removes every damaged entry, whatever its age: one whose `entry.json` doesn't read, or one that fails the lookup check against its own key document. It returns `Evicted(entries, swept)`, and `count` is the number `benchhand gc` is to name. `at` is now recorded to the millisecond, which the schema already allowed.
- **After a build.** Once every stage ran, the build evicts the entries of each part number it built with a key (`reuse.evicted`). A failed eviction is `cache.evict_failed` (warning), and the build goes on.
- **A crashed store's folder.** A store makes and `flock`s its `.store-<ulid>` folder under the store lock, and holds the `flock` until it ends. The kernel drops it when the process dies. An eviction over the whole cache (`pns=None`, what `benchhand gc` runs) removes each `.store-*` or `.displaced-*` folder that no process holds. It leaves a live store's folder alone. A build's own eviction sweeps nothing.
- **Pause points** (`project/faults.py` and `project/pause.py`): `cache.reading(<pn>)` once a lookup opened the entry, `cache.entry_written(<pn>)` before the rename, and `cache.renamed(<pn>)` after it and the parent's sync. In the build: `staged(<pn>)` once a part's key is computed, and `dispatched(<pn>)` just before its stage is sent.
- **The test kernel** in `test_build_reuse.py` now fails a part whose bound input isn't the bytes its sha256 names, as the real kernel's verified read does (`kernel.font_unusable`; the real kernel's refusal is `providers/kernel/tests/kernel/test_manufacture.py::test_a_font_whose_bytes_differ_from_its_hash_is_refused_in_a_manufacturing_state_hook`).

## Acceptance

The build-level tests are in `packages/benchhand-core/tests/kernel/test_build_reuse.py`; they build a copy of the `lamp-fdm` fixture through the real `build_version` and part cache, with the in-process kernel stand-in. The store-level tests are in `test_part_cache.py`. "On origin/main" is the new test module copied into a scratch worktree at d17e9b5a, with only the import of `evict` and `Evicted` adapted to `None`.

| Acceptance | Test | On origin/main |
|---|---|---|
| Eviction: seven saves that each change LMP-0004 leave its 5 newest entries and LMP-0001's one | `test_seven_saves_that_each_change_lmp_0004_keep_its_five_newest_entries_and_lmp_0001s_one` | fails: 7 entries of LMP-0004 |
| The 5 newest by `at`, per part number, and the count evicted | `test_part_cache.py::test_eviction_keeps_the_five_newest_entries_of_each_part_number` | fails: no `evict` |
| A damaged entry is evicted whatever its age | `test_part_cache.py::test_a_damaged_entry_is_evicted_whatever_its_age` | fails: no `evict` |
| WB27: a store killed before its rename leaves no entry, the next store stores one, and gc removes the killed store's folder | `test_part_cache.py::test_wb27_a_store_killed_before_its_rename_leaves_no_entry_and_gc_sweeps_its_folder`, `::test_gc_leaves_the_temporary_folder_of_a_store_that_runs` | fail: no pause point (`the store left before cache.entry_written`); no `evict` |
| WB28: a store killed after its rename leaves a complete entry that passes the lookup check | `test_part_cache.py::test_wb28_a_store_killed_after_its_rename_leaves_a_complete_entry` | fails: no pause point |
| WB29: entries stored from a linked worktree stay intact after `git worktree remove`, `git worktree prune` and `git gc --prune=now`, and a build of 0.2.0 in the main worktree reuses every unchanged part | `test_wb29_entries_a_linked_worktree_stored_outlive_its_removal_and_serve_the_main_worktree` | passes: M3.9a already keeps entries in the common dir; a regression guard |
| WB30: an entry evicted while a lookup checks it is a miss; in a build, LMP-0001 is built and the job finishes, the earlier job's files unchanged | `test_part_cache.py::test_wb30_an_entry_evicted_while_a_lookup_reads_it_is_a_miss`, `test_wb30_an_entry_evicted_while_a_build_checks_it_is_built_again_and_the_build_finishes` | fail: no pause point (`[] == [1]`) |
| WB31 and the collision: equal results keep A's entry with nothing reported, and B's row says `built`; other measurements keep A's entry marked `reusable: false`, B uses its own and warns `cache.store_conflict`, and the next build of the key builds the part | `test_wb31_two_jobs_that_miss_one_key_keep_the_first_entry_and_flag_other_results` (two cases), `test_part_cache.py::test_a_second_store_of_a_key_with_other_results_keeps_the_first_entry_and_marks_it_not_reusable` (equal outputs with other measurements, and another STEP), `::test_a_second_store_of_a_key_with_equal_results_keeps_the_first_entry_reusable` | fail: `'kept' == 'conflict'`, no pause point; the equal-results store test passes, as that behaviour was already on main |
| WB32: a staged font copy overwritten after the key is computed fails LMP-0001, and no entry is stored | `test_wb32_a_staged_font_overwritten_before_dispatch_fails_the_part_and_stores_nothing` | fails: no pause point, LMP-0001 `built` |

`test_a_store_over_a_damaged_entry_replaces_it_and_over_a_sound_one_keeps_it` now stores equal results for the "kept" case, as other results are now a conflict. The new unit tests ran 10 times and the build tests 3 times, and every run passed. The build tests take between 1.6 s and 4.5 s each and are in `tests/heavy-tests.txt`. The store-level tests stay on pull requests.

## Known gaps

- **No `benchhand gc` command.** The command isn't on main, and the design names no earlier bead that builds it (M5.2, GC ownership, is the first that needs more of it). `evict(cache)` over the whole cache is what it is to run, and `Evicted.count` is the count its reply is to name. WB27's and WB30's "`benchhand gc`" are `evict` called directly, with `keep=0` for WB30.
- **No `<C>/large/`.** Decision 42's large-file store isn't on main, so WB29 runs without a lowered large-file threshold or a large output, and the blobs under `<C>/large/` it names aren't checked. When the store lands, WB29 needs that case.
- **The kill tests kill one store.** WB27 and WB28 fork a process that stores one entry and kill it at the pause point. The job service's `interrupted` state and a later version's build through it aren't run. The next store and the next lookup stand in for that build.
- **No attached build.** Attach is M4.3, so WB30's "no attached build changes" is checked as the earlier job's files staying byte for byte the same.
- **A `.entry.json.<ulid>` file** from a store killed while it marked an entry not reusable stays in that entry's folder. Lookups ignore it, and eviction removes it with its entry.
- **Eviction reads each entry.json of the cache** to learn its part number, and hashes the files of each entry it covers. With at most 5 entries per part number, a build's eviction hashes at most 5 entries for each part it stored.
