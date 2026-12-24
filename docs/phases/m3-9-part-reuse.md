<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.9: part reuse in a build, the receipt's part rows and the binding

Bead bhn-ni4ib.10. Design-v8.7 §9 Part cache (Reuse, Store, Binding) and §14 (M3.9). It wires M3.9a's key, store and lookup (`docs/phases/m3-9a-part-cache.md`) into the build job of M3.7 (#1171).

## Already on main

- M3.9a (#1178): `kernel/part_key.py`, the key document over the staged bytes, and `kernel/part_cache.py`, the store, lookup and strict verification under git's common dir. `keys.runtime` asks spec 010's preflight accessor, `ProviderHost.preflight`.
- The key acceptance: `test_part_key.py::test_the_part_key_changes_with_every_input_the_part_consumes` and `::test_the_part_key_never_reads_the_version_name`, with `::test_the_part_key_never_reads_a_field_no_kernel_result_reads` for `[drawing]`, `title`, `finish`, another part's files, `spec.md` and `flow.toml`.
- The build job built every part on its kernel and wrote no part rows.

## What landed

- **Contract.** `store/receipt` 0.3.0 adds the required `parts`, one `ReceiptPart` per part built or reused, in part-number order: `pn`, `source` (`built` or `reused`), and for a part with a key its `key`, its whole `key_document` and the `measurements_sha256` of its build record. A reused row also names its `entry`, `part-cache/<key>`, and a reused part's outputs name that entry as their `producer`. The receipt's JSON keeps `3.0` and `-0.0` as written, so a key document reads back with its key.
- **Reuse** (`kernel/reuse.py`, `kernel/build_job.py`). The build asks the accessor once per kernel provider. A provider whose runtime has no key reuses nothing, and the build reports `kernel.reuse_unkeyed` once for it. Before a stage is sent, each of its parts with a key is looked up. A hit is published, exactly the bytes the lookup hashed, at the destinations the part's request names in the stage's folder: its STEP, GLB, features document and build record. Its made STEP is published as a built part's is, and its row is `reused`. No kernel sees it, and a stage whose parts are all reused isn't sent. A damaged entry is a miss with `cache.entry_damaged` (info).
- **Store.** Each part its kernel built, with a key, is stored once the host verified its outputs, whatever the rest of the build does: every role of its key document and its build record, which must be a `record/part-build` of the part that read back valid with its declared solids. A damaged entry is replaced. A store that fails is `cache.store_failed` (warning) and the build goes on.
- **The assembly** gets a reused part's verified geometry with `source: reused`.
- **Binding** (`kernel/build_evidence.py`). Before a build is credited, every part row with a key must give its key from its key document, and `reuse.bound_key` must recompute it from the job's staged source, the `[build.inputs]` the staged manifest lists with the sha256 the receipt records, and the environment keys the row holds. It reads no entry and no provider. A row that fails is `build.reuse_unbound`, and the build gets no credit.
- **`model.build`** passes its provider host as the accessor.
- **ADR-0032** is amended: large files and part-cache entries are in `<C>`, `<git-common-dir>/benchhand/<project-id>/`, and the part cache's rules (decisions 22 and 42).

## Acceptance

Every test is in `packages/benchhand-core/tests/kernel/test_build_reuse.py` unless named otherwise. The kernel is an in-process stand-in whose STEP is a digest of everything the part's build reads. Each was run against origin/main a06634ff in a scratch worktree: every test fails there, because `build_version` takes no accessor (`TypeError`), so the build reuses nothing.

| Acceptance | Test |
|---|---|
| Reuse: after LMP-0004's `cap_wall` changes, the kernel gets LMP-0004 alone, the others are `reused` with the entry and the key, their digests equal 0.1.0's, and `checks.json` holds one result per expected pair | `test_a_changed_part_alone_is_dispatched_and_every_other_made_part_is_reused` |
| Checks run again: a `flow.toml` tolerance change alone reuses every part, and every expected pair has its result | `test_a_flow_change_alone_reuses_every_part_and_runs_every_check_again` |
| The required miss: a new font misses LMP-0001, which is dispatched with another STEP and the new font sha256, and LMP-0004 is reused | `test_a_reused_output_misses_after_a_consumed_input_changes` |
| The same for a `lib/` helper | `test_a_reused_output_misses_after_a_lib_helper_it_imports_changes` |
| A machine edit of `bed_max_c` misses every FDM part and no other | `test_a_machine_edit_misses_every_fdm_part_and_no_other` |
| A new environment key misses every part of that kernel alone, in a two-kernel lamp, and each build recomputes its own keys | `test_a_new_environment_key_misses_every_part_of_that_kernel_alone` |
| An accessor that refuses reuses nothing and reports `kernel.reuse_unkeyed` once per provider | `test_an_accessor_that_refuses_reuses_nothing_and_reports_each_provider_once`; `test_build_job.py::test_the_report_and_the_viewer_are_output_missing_and_no_check_reads_pass` with no accessor; `api/test_build_tools.py::test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools` through the real host, whose kernel code is installed from its folder |
| Damage: an entry whose STEP was overwritten is `cache.entry_damaged`, the part is built again and its entry replaced | `test_a_damaged_entry_is_built_again_and_replaced` |
| Binding after eviction: with every entry evicted and no provider, the build is credited from its rows | `test_a_reused_build_is_credited_after_every_entry_is_evicted_and_with_no_provider` |
| A row whose key its document or the version doesn't give gets no credit | `test_a_part_row_the_version_doesnt_give_gets_no_credit` (two cases) |

## Known gaps

- **No process plugin runs in a build job.** The key holds no plugin and no plugin role, so a plugin's version bump misses nothing yet, and `mass_target` reads `unknown` in every build. The acceptance's stub-plugin miss and the `mass_target` results that follow the new tolerance wait for plugin dispatch in the build.
- **No `<C>/large/`.** Decision 42's store isn't built, so the damage case overwrites the output in the entry's own folder, not in `<C>/large/`.
- **No acceptance from installed wheels.** In the workspace the kernel provider's code is installed from its folder, so its runtime has no key and nothing is reused through the real host; the wheel suites don't run on this host. The reuse tests use the real build job and cache with a faked accessor.
- **A `lib/` change misses every part**, as the key holds all of `lib/`: a needless rebuild, never a wrong hit.
- **The binding reads the job's staged source**, which the job materialised from the version's commit, not the commit itself.
- **Store conflicts and eviction** (`cache.store_conflict`, `reusable: false`, the 5-entry rule) are M3.10.
- **Most of these tests are over 1 s**, each with two saves of the lamp. The changed-part test stays on pull requests, justified in its docstring; the other four with two saves are in `tests/heavy-tests.txt`.
