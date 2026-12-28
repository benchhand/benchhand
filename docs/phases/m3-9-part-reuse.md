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

- **Contract.** `store/receipt` 0.3.0 adds the required `parts`, one row per part built or reused, in part-number order. A row is a `ReceiptBuiltPart` (`source: built`: `pn`, the `measurements_sha256` of its build record and, for a part with a key, its `key` and whole `key_document`) or a `ReceiptReusedPart` (`source: reused`, which requires `key`, `key_document`, `entry`, `part-cache/<key>`, and `measurements_sha256`). Every file a reused part's entry gave is a receipt output whose `producer` is that entry. The receipt's JSON keeps `3.0` and `-0.0` as written, so a key document reads back with its key.
- **Reuse** (`kernel/reuse.py`, `kernel/build_job.py`). The build asks the accessor once per kernel provider. A provider whose runtime has no key reuses nothing, and the build reports `kernel.reuse_unkeyed` once for it. Before a stage is sent, each of its parts with a key has its `model.py` inline header checked against the environment the accessor gave, its interpreter, platform and resolved set (FR-020, FR-072). A header that environment doesn't satisfy, or can't be shown to, fails the part, hit or miss, with `kernel.header_incompatible`. A model with no `# /// script` block pins nothing. Then the part is looked up. A hit is published, exactly the bytes the lookup hashed, at the destinations the part's request names in the stage's folder: its STEP, GLB, features document, manufacturing STEP and build record. Its made STEP is published as a built part's is, and its row is `reused`. No kernel sees it, and a stage whose parts are all reused isn't sent. Each of those files is measured with the plan and listed in the receipt with the entry as its producer; one that isn't the bytes the lookup verified fails the part with `build.output_changed`, and the build has no receipt. A damaged entry is a miss with `cache.entry_damaged` (info).
- **Store.** Each part its kernel built, with a key, is stored once the host verified its outputs, whatever the rest of the build does. Its staged inputs are hashed again first, with the key's own function. When they no longer give the key, the part is `cache.source_changed` (warning), stored under no key, and its row names none. Its build record must validate against `record/part-build` as raw JSON, name the part, list exactly the verified STEP, GLB and manufacturing STEP with their sha256, and read back valid with the solids the request declared. A damaged entry is replaced. A store that fails is `cache.store_failed` (warning) and the build goes on.
- **The assembly** gets a reused part's verified geometry with `source: reused`.
- **Binding** (`kernel/build_evidence.py`). Before a build is credited, the receipt must hold exactly one row per part the kept payload reports `built` or `reused`, with that state as its `source`. A reused row names its own key's entry, every file that entry gave is listed with the entry as its producer, and its build record hashes to `measurements_sha256`. No other output names an entry. Every row with a key must give its key from its key document. `reuse.bound_key` must recompute it from the job's staged `source`, refused when it is a link, with the `[build.inputs]` of the version commit's manifest and the environment keys the row holds. Each staged file that key document reads must be the commit's: the part's files and `lib/` exactly as the commit's manifest lists them, its `part.toml`, `benchhand.toml` and `materials.toml` by the manifest, and the process's machine snapshot by the commit's blob. One pass hashes each staged file once. It reads no entry and no provider. A row that fails is `build.reuse_unbound`, an inconsistent receipt `build.evidence_missing`, and the build gets no credit.
- **The receipt's budget.** The writer publishes no receipt past the 64 MiB its reader reads (`build.receipt_too_large`), so a build never reports success with a receipt its own credit check can't read.
- **`model.build`** passes its provider host as the accessor. `ProviderHost.preflight` now also gives the resolved set with its markers and the probed interpreter and platform, for the header check.
- **ADR-0032** is amended: large files and part-cache entries are in `<C>`, `<git-common-dir>/benchhand/<project-id>/`, and the part cache's rules (decisions 22 and 42).

## Acceptance

Every test is in `packages/benchhand-core/tests/kernel/test_build_reuse.py` unless named otherwise. The kernel is an in-process stand-in. Its STEP is a digest of what the part's build reads: the request, the bytes of each bound input it opens, its `model.py` and each `lib/` helper the model imports. Its build record is a real `record/part-build`. The tests share no warm cache: each test that needs one builds it first, and a test that evicts it puts it back after.

| Acceptance | Test |
|---|---|
| Reuse: after LMP-0004's `cap_wall` changes, the kernel gets LMP-0004 alone. The others are `reused` with the entry and the key, every file of theirs is 0.1.0's byte for byte and listed with the entry as producer, the assembly is sent each with `source: reused`, and the build is credited | `test_a_changed_part_alone_is_dispatched_and_every_other_made_part_is_reused` |
| Checks run again: a `flow.toml` tolerance change and a joint changed from fixed to revolute reuse every part, and the joint's check result changes from `not_applicable` | `test_a_change_outside_every_part_key_reuses_every_part_and_runs_every_check_again` |
| The required miss: a changed font misses LMP-0001, which is sent with the new font's sha256 and reads its new bytes, and LMP-0004 is reused | `test_a_reused_output_misses_after_a_consumed_input_changes` |
| The same for a `lib/` helper the model imports | `test_a_reused_output_misses_after_a_lib_helper_it_imports_changes` |
| A machine edit of `bed_max_c` misses every FDM part and no other | `test_a_machine_edit_misses_every_fdm_part_and_no_other` |
| A new environment key misses every part of that kernel alone, in a two-kernel lamp | `test_a_new_environment_key_misses_every_part_of_that_kernel_alone` |
| A warm entry is never reused when the accessor refuses or the kernel wheel has no sha256, and `kernel.reuse_unkeyed` is reported once per provider | `test_a_warm_entry_is_never_reused_without_a_key_that_covers_the_kernel` (two cases); `api/test_build_tools.py::test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools` through the real host |
| Damage to the STEP, GLB, features, manufacturing STEP or `measurements.json` is `cache.entry_damaged`, and the part is built again and its entry replaced; an entry changed after its lookup publishes the verified bytes; a part cache that is a file builds every part, warns of each store and succeeds | `test_a_damaged_entry_is_built_again_and_replaced` (five cases), `test_an_entry_changed_after_its_lookup_publishes_the_bytes_the_lookup_verified`, `test_a_blocked_part_cache_misses_builds_every_part_and_warns_of_each_store` |
| Binding after eviction: with every entry evicted and no provider, the build is credited from its rows | `test_a_reused_build_is_credited_after_every_entry_is_evicted_and_with_no_provider` |
| Only verified parts are stored: a failed sibling, a stage reply that lacks an output, and a failed assembly | `test_only_the_verified_parts_of_a_build_that_fails_one_are_stored`, `test_a_stage_whose_reply_lacks_a_part_output_stores_none_of_its_parts`, `test_the_verified_parts_of_a_build_whose_assembly_fails_are_stored` |

## Review round 1 (PR #1188)

Each regression was run against 7d2b15c1 in a scratch worktree, with the test module copied in and only its two new-API lines adapted. Every one fails there on an assertion, not an import or a `TypeError`.

| Finding | Regression | On 7d2b15c1 |
|---|---|---|
| P0: a source edit during dispatch poisons the cache | `test_a_source_edit_while_the_kernel_builds_stores_nothing_under_the_key` | reused the changed digest (`[] == ['LMP-0004']`) |
| P1: reused bytes not all verified | `test_a_file_a_reused_entry_gave_that_changes_withdraws_the_credit` (five cases), `test_a_file_a_reused_entry_gave_that_changes_before_the_receipt_fails_its_part` | credited; receipt published |
| P1: an incomplete or contradictory receipt | `test_a_receipt_whose_part_rows_dont_match_its_build_gets_no_credit` (six cases) | credited |
| P1: binding trusts a mutable copy | `test_a_job_directory_holding_another_versions_source_and_key_binds_nothing`, `test_a_source_folder_replaced_by_a_link_to_a_copy_binds_nothing` | credited |
| P1: a build record that doesn't describe its files is cached | `test_a_build_record_that_doesnt_hold_for_its_files_is_never_stored` (two cases) | stored, then reused |
| P1: reuse skips the inline-header check | `test_a_hit_whose_inline_header_the_environment_doesnt_satisfy_is_refused` | reused, receipt published |
| P2: a receipt past its reader's bound | `test_a_receipt_past_the_bound_its_reader_reads_is_never_published`; `test_one_binding_pass_hashes_a_shared_lib_file_once` | published; `lib/` hashed 6 times |
| P2: test order | each test seeds its own warm cache, and one that evicts it puts it back | the eviction test, then the runtime-key test, fails on 7d2b15c1's module |

The weak acceptance tests were replaced. The binding companion, `test_a_part_row_the_version_doesnt_give_gets_no_credit`, now changes a reused row: its key, its key document with the entry and producers to match, or the staged `model.py` (three cases). A mutation of the new code in a scratch worktree fails each: reused features bytes changed, the assembly told a reused part is built, checks that don't read the assembly, a key without the bound input's sha256 or without `lib/`, a runtime key that ignores the wheel sha256, a lookup that doesn't hash the GLB, features or manufacturing STEP, a store failure that escapes, a built part never stored, and a binding that skips the staged source.

## Review round 2 (PR #1188, re-cut onto main)

| Finding | Regression | On 24d46922 |
|---|---|---|
| P0: the reader requires a reused made part's kernel STEP, but not its published `step/<pn>.step` | `test_a_file_a_reused_entry_gave_that_changes_withdraws_the_credit[its published STEP and its row removed]`, which removes that row and file | credited |

The reader decides from the version commit's `parts/<pn>/part.toml` which reused parts are made, not from the receipt's outputs. For each made one it requires the `step/<pn>.step` row, with the part's entry as its producer and the kernel STEP row's sha256 and size. The inline-header test now asserts the warm entry is stored before it switches the environment (note 6). Note 7, bounding `[build.inputs]` hashing, isn't taken.

## Known gaps

- **No process plugin runs in a build job.** The key holds no plugin and no plugin role, so a plugin's version bump misses nothing yet. The acceptance's stub-plugin miss waits for plugin dispatch in the build.
- **`mass_target` and `readback` aren't judged.** `_finish` gives the matcher only `outputs_present`, so `mass_target` reads `unknown` in every build, and a reused part's `readback` isn't judged from its entry's record (design-v8.7 §9 Reuse). Bead bhn-isgpj closes this: a build judges `readback` and `mass_target` from each part's verified build record, a reused part's included. Pair enumeration and `jobs.result` are not that acceptance.
- **`version.verify` doesn't read the new receipt's parts.**
- **No `<C>/large/`.** Decision 42's store isn't built, so the damage cases overwrite the output in the entry's own folder, not in `<C>/large/`.
- **No acceptance from installed wheels.** In the workspace the kernel provider's code is installed from its folder, so its runtime has no key and nothing is reused through the real host. The installed-wheel smoke calls `kernel/build` directly and doesn't prove a second `model.build` reuses anything; that round trip on the wheel runner isn't written, as the wheel suites don't run on this host.
- **The font case appends bytes**, as the repository holds no second valid font. The test proves the kernel was sent the new sha256 and read the new bytes, not that its glyphs differ.
- **The header check needs the accessor's environment.** With no interpreter or resolved set known, a part with a header is refused when its provider is keyed. An unkeyed provider's parts aren't header-checked before dispatch, as today.
- **A `lib/` change misses every part**, as the key holds all of `lib/`: a needless rebuild, never a wrong hit.
- **Store conflicts and eviction** (`cache.store_conflict`, `reusable: false`, the 5-entry rule) are M3.10.
- **Most of these tests are over 1 s.** The changed-part and source-edit tests stay on pull requests, justified in their docstrings; the rest of 1 s or more are in `tests/heavy-tests.txt`.
