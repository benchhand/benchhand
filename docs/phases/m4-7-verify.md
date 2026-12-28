<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.7: `version.verify` and `benchhand verify`

Bead bhn-hdcaj.7. Design-v8.7 §3 (Build identity), §5 (Verify, Reproduce, the newer approval), §9 (Binding) and §14 M4.7. M4.6 (`release.compose` and the release tag, #1455) landed first.

## What landed

- **`version.verify` on a v8 project** (`release/verify.py`, body `tools/version_verify.py` `version_store_verify_body`). The wiring picks it when the session binds a v8 project; the old layout keeps the sealed-bundle body. It reads git, `<C>/large/` and `exports/`, takes no lock and writes nothing. Each check that applies gives one row with its verdict, in this order:
  - `manifest`: the version tag names a version this project's save wrote, its entity documents give `entities_sha256`, and every `source` and `[build.inputs]` file is a blob of the tree with its recorded sha256. The source, derived again as a save derives it, gives the manifest's `inputs`, each part's `source_sha256` and `entities_sha256`. Else `verify.manifest_damaged`. A tag whose message names the project and whose commit holds no manifest of it is a damaged version: verify picks it by name, or as the latest when its version is, and it fails. A damaged latest version is never passed over for an older one.
  - `machines`: each snapshot the manifest names is in the tree with its sha256 and is a snapshot of its process, and the tree holds no other. Else `verify.snapshot_damaged`.
  - `build` and `reuse`, when `<P>/builds/<V>` exists: the build is whole (`attached_build`: parent, receipt and every output's bytes), else `build.wrong_version`. The receipt's part rows bind to its outputs (`unbound_rows`), so a receipt whose rows were dropped while its outputs still name part-cache entries fails. Each keyed receipt part row recomputes from the version tree and the row's key document, through the release view's `reuse_unbound`, else `build.reuse_unbound`. No part-cache entry and no provider is read [C-08].
  - `release_tag`, `zip` and `entries`, when `refs/tags/release/<tag>` exists. The tag is a tag object whose message compose writes, held to its published schema before its model reads it, else `release.tag_damaged`. It targets the whole kept build and holds an approval of this version commit and build, else `release.wrong_build`. The zip it names must hash to its `zip_sha256`, else `zip.changed`. The zip's `manifest.json` must be what the approval, the version's manifest and the build derive. Its `release_checks`, `mates_with` and `missing` with its entries must make a gate view whose digest is the approval's `view_sha256`, and each reading and the approval's `drift_accepted` must be what those checks give. Else `zip.manifest_mismatch`. Each payload entry, in the kept build and the version tree and in the zip, must have its manifest sha256 and size, and the zip must hold no other entry, else `zip.entry_mismatch`. `entries` passes only with both read. With no zip in this clone, `zip.absent` (info), and `zip` and `entries` are `not_assessed`.
  - `recompose`, only with `recompose: true`: the zip is composed again with compose's own writer into a temporary file outside the project. The same bytes give `zip.recomposed: equal`, and other bytes, every entry checked as it is written, give `encoder_differs` with the warning `zip.encoder_differs` only when every member header field but its compressed size, offset and deflate option bits, the members' order, the archive's comment and the bytes between members are the issued zip's. Any other difference is `zip.recompose_differs`, an error.
  - `untagged` lists each regular file of `exports/` named `<project>-<tag>-<sha8>.zip` that no release tag names.
- **`benchhand verify [--version V] [--recompose true]`**: a v8 read-only command for `version.verify` (`cli/read_commands.py`). Its options come from the contract, as for `versions`.
- **Contract** `version/verify` 0.3.0: `version` takes a semver beside a sealed label; `recompose` is new; the payload gains `version`, `version_commit`, `checks`, `zip` and `untagged`, and `bundles` is optional. The descriptor sets `v8_layout`. The thirteen new codes are in `codes/verify.py`.
- **Shared helpers:** `release.view.reuse_unbound`, `release.compose.payload_bytes` and `project.version_diff.saved_snapshot`, each the body of a function its module already had. Since review r1:
  - `reuse_unbound` and `build_evidence.unbound_part` first hold the receipt's part rows to its outputs (`unbound_rows`, the attach check), which a release view now applies too.
  - `release.tag.held_message` holds the tag's message to its schema before its model, which `release.pending` reads too.
  - `approve.release_reading` and `drift_reading` are the approval's own readings, named for verify.
  - `ElsewhereTag` carries the commit it peels to.

## Acceptance

The tests are in `packages/benchhand-core/tests/release/test_version_verify_release.py`, on a copy of `tests/fixtures/lamp-fdm` saved, built on the in-process kernel, attached, approved and composed. Each fails on origin/main, where `benchhand_core.release.verify` doesn't exist. The file passed three runs in random order.

| Acceptance | Test |
|---|---|
| A tampered manifest is caught | `test_a_tampered_manifest_is_caught` |
| A tampered machine snapshot is caught | `test_a_tampered_machine_snapshot_is_caught` |
| A tampered output is caught | `test_a_tampered_output_of_the_kept_build_is_caught` |
| A release tag on a foreign build is caught | `test_a_release_tag_on_a_foreign_build_is_caught` |
| The issued zip matches its tag's `zip_sha256`, and every entry matches the manifest | `test_a_released_version_passes_every_check_and_its_zip_matches_its_tag_s_zip_sha256`, and `test_an_issued_zip_that_isn_t_its_tag_s_zip_sha256_is_caught` |
| A plain verify re-deflates nothing [K-5] | `test_a_plain_verify_re_deflates_nothing`: `zlib.compressobj` raises, and every check passes |
| `--recompose` with the same zlib reports `zip.recomposed: equal` | `test_recompose_with_the_same_zlib_reports_zip_recomposed_equal`, through the registry, wiring and chain |
| Another encoder's deflate output with equal entries is `warn` with `zip.encoder_differs` | `test_recompose_with_another_encoder_s_deflate_output_and_equal_entries_warns_encoder_differs`: the recomposition deflates at level 1 |
| After M4.6's newer approval, `benchhand verify` lists the older zip as untagged [V7-7, V7-9] | `test_after_a_newer_approval_benchhand_verify_lists_the_older_zip_as_untagged` |
| A part row whose key doesn't recompute is `build.reuse_unbound` [O19] | `test_a_receipt_part_row_whose_key_doesn_t_recompute_is_build_reuse_unbound` |
| Every entry evicted, objects pruned, no provider: each reused key recomputes [C-08] | `test_with_every_entry_evicted_and_objects_pruned_verify_recomputes_each_reused_part_s_key` |
| A damaged latest version is verified and fails, never passed over for an older one; naming it reports the damage | `test_a_latest_version_whose_manifest_is_damaged_is_verified_and_fails_and_never_falls_back_to_an_older_one` |
| A part's `source_sha256` that its source doesn't derive is caught | `test_a_manifest_whose_part_source_sha256_isn_t_what_its_source_derives_is_caught` |
| A receipt with its part rows dropped is `build.reuse_unbound` | `test_a_receipt_with_its_part_rows_dropped_and_its_outputs_naming_entries_is_build_reuse_unbound` |
| A manifest whose `missing`, `mates_with`, release checks or readings aren't the approved view's is `zip.manifest_mismatch` | `test_an_issued_manifest_whose_gate_view_isn_t_the_approved_one_is_zip_manifest_mismatch`, with `test_the_issued_manifest_composed_again_unchanged_still_passes` as its control |
| A release tag that breaks its schema is `release.tag_damaged` | `test_a_release_tag_whose_message_breaks_its_schema_is_release_tag_damaged` |
| `entries` needs the zip and the build | `test_with_the_issued_zip_gone_entries_is_not_assessed`, and `test_an_issued_zip_that_isn_t_its_tag_s_zip_sha256_is_caught` |
| A zip whose comment or member mode differs isn't `encoder_differs` | `test_recompose_of_a_zip_whose_metadata_differs_is_not_encoder_differs` |
| `benchhand verify` runs the v8 body with its option | `packages/benchhand/tests/test_cli_readonly.py::test_on_a_v8_project_verify_runs_version_verify_s_v8_body_with_its_recompose_option` |

## Decided where the design is open

- **Default version.** Without `version`, verify checks the latest saved version by semver, as the old body checks the latest sealed one, so the sync call stays bounded.
- **Rows that don't apply are left out.** An unbuilt version has no `build` or `reuse` row, and an unreleased one no release rows. A `not_assessed` row means its input isn't in this clone or an earlier check failed.
- **What of the release manifest is derived.** The tag's approval, the version's manifest and the build's receipt give every field but `release_checks`, `mates_with` and `missing`, which came from the gate view that no record keeps. Those three are bound to the approval's `view_sha256`: the view is put together again from them and the manifest's entries, and its digest must be the approval's. The view isn't judged again from the build.
- **Recompose needs the issued zip.** Its `manifest.json` bytes are only there once the pending ref is gone, so with no zip in this clone `recompose` is `not_assessed`.
- **The payload is one model.** A `oneOf` over the two layouts' keys made the generator emit more than one root model, which the chain's input lookup refuses. So the either/or is a tool rule, written in the contract.

## Known gaps

- **Part revisions.** Each part's `rev` follows the previous version, not the source, so it isn't derived again.
- **Bounds.** The issued zip is hashed to its end, and `ZipFile` reads its whole central directory, before the member checks; the exports listing is collected before its cap. Review r1's P1, left for a later round.
- **`--recompose` takes a value.** The design shows a bare flag; the generated option needs `true` (review r1's P2).

- **Unlisted source files.** `manifest` checks every file the manifest lists, not that the tree holds no other source file: which paths are source depends on the capture's rules at the save.
- **No provider absent by force.** The C-08 case runs with the in-process kernel loaded; verify starts no provider and reads no part cache, which the code path shows, but the test doesn't uninstall one.
- **The browser and a second machine** are M4.6's known gaps and stay so.
- **`release.withdraw`** is M5's.
