<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.6: Release composition and tag

Bead bhn-hdcaj.6. Design-v8.7 §5 Release (steps 3 and 4, the kill table), §10, §12 (Bounded system git) and §14 M4.6. M4.5 (`release.prepare` and `release.approve`, #1418) landed first.

## What landed

- **`release.compose(version)`** (`release/compose.py`, tool `release.compose`). It runs under the project lock, and it also runs on its own after a crash.
  - It reads `<P>/release-pending/<semver>`. Its commit's parent must be the approved build commit. `approval.json` and `manifest.json` are each read against their schema, and the manifest must match the approval: the same digest, build and entries.
  - With no pending ref it returns `release.not_approved` and writes nothing, `exports/` included. With no pending ref and a release tag in place, it returns `release.released`.
  - It checks the version name and its tombstone again, as `release.prepare` reads them (`view.version_tree`). The version's commit and its build ref must still be the approved ones, else `release.stale`.
  - A release tag that targets the approved build commit and holds this exact approval finishes the release (`pending.issued_release`, the one check open uses too). Compose runs the tag's B2 again, then deletes the pending ref, as open does, and composes nothing again. If that B2 fails, compose returns `store.sync_failed` and the pending ref stays. A tag that holds another approval, or targets another commit, gives `release.released`.
- **The payload.** Compose reads each planned entry by its role from the build tree or `<C>/large/`, through `kernel.attach.attached_output`, or from the version's tree for `source/`. A source file may be a regular or an executable blob, as save captures it, and its zip entry still has mode 0644. Each entry must match its planned sha256 and size. Compose reads and checks an entry only when the zip writes it, and drops its bytes afterwards, so it holds one entry's bytes at a time, never the whole payload. A missing or different entry gives `release.missing_output` naming it. The temporary zip is removed, so no zip is left. Compose reads the build ref through the new `kernel.attach.attached_receipt`, which checks everything `attached_build` checks but each output's bytes. So a removed large file is named as an entry, not reported as `release.not_built`. `manifest.json` is copied byte for byte from the pending commit.
- **The zip** (`release/archive.py`). Its entries are sorted by path. Each is dated 1980-01-01 00:00, has mode 0644, is marked as made on Unix and is deflated at level 9. Compose writes the zip to a temporary file in `exports/` and syncs it. Then it links the file create-only to `exports/<project>-<pfx><semver>-<sha8>.zip` and syncs `exports/`. A name that already holds the same full sha256 is accepted. Compose reads that file only when it is a regular file of the new zip's size, and reads no more than that size. Any other file at that name gives `release.zip_conflict`, and the file is left as it is. Compose removes only the temporary file its own run made, and never any other file of `exports/`. `exports/` is opened without following links, so an `exports/` that is a link gives `release.exports_unusable`, and nothing is written through it.
- **The release tag** (`release/tag.py`). It targets the build commit. Its message is one line of RFC 8785 bytes, a new `store/release-tag` `ReleaseTagMessage`: the stored approval and the zip's name and sha256.
  - It is signed when git's configuration for the repository has a `user.signingkey`. Compose reads the `user.*` and `gpg.*` settings once with `git config -z --get-regexp`, within 5 s and 64 KiB. Git then signs in a scratch bare repository in a temporary folder. That repository's objects fall back to the project repository's, and the settings are passed as `-c`: `git tag -s --cleanup=verbatim -F <message> <name> <build>`, through the bounded runner (`storage/system_git.py`), within 120 s and 64 KiB of output.
  - The scratch repository holds none of the project repository's refs, so the signing git can write a tag only there. Before, a git that outlived a killed compose could write the release tag after a newer approval replaced the pending one (PR #1426 review r1, P0).
  - On any outcome compose looks up the scratch tag. If it holds this message and targets the build, compose copies the object byte for byte into the project's object database. Then, still under the project lock, compose creates the release ref create-only: B1, the ref, B2. With no such tag, compose returns `release.sign_failed` and the pending ref stays for a rerun. A failed signing leaves no tag, signed or unsigned.
  - With no git installed, or no `user.signingkey`, benchhand writes the tag object itself (`refs.write_release_tag`), runs B1, creates the ref create-only and runs B2. The reply carries the warning `release.unsigned`.
  - Then compose deletes the pending ref by a matching delete and runs B2.
- **Open** (`release/pending.py` `settle_releases`, under the project lock). A pending release with no release tag is still `release.interrupted`. The last row of the kill table is a release tag that compose's check accepts: it targets the approved build commit and holds the same approval. Open runs that tag's B2 again, then deletes the pending ref, and reports nothing. If the tag's B2 fails, the pending ref stays and open warns `store.sync_failed`, since the tag may not be on disk yet (PR #1426 review r1, P0).
- **`release.approve`** gained the pause point `release.recorded`, after its commit and before its ref, for the kill table's first row.
- **Contracts.** `release/compose` and `store/release-tag`, each new at 0.1.0. The six new finding codes are in `codes/release.py`.

## Acceptance

The tests are in `packages/benchhand-core/tests/release/test_release_compose.py` and `test_release_tag.py`. Each fails on main, where `benchhand_core.release.compose` doesn't exist. The eight cases added after review r1 (seven tests, one run twice) each fail on 61370fc9. Each test was run three times, in random order, and all 23 passed each time.

| Acceptance | Test |
|---|---|
| The §10 recipient test | `test_release_compose.py::test_the_recipient_extracts_the_lamp_s_zip_to_a_path_with_spaces_and_finds_every_entry_and_link`, on `lamp-fdm`; the browser step is under Known gaps |
| The zip's layout, its name, and the tag naming it | `test_release_compose.py::test_the_zip_is_sorted_dated_1980_with_mode_0644_deflated_and_named_by_its_release_tag` |
| Row 1 [V7-8]: a kill before the pending ref; open reports nothing pending, compose is `release.not_approved`, and `exports/` gains no file | `test_release_tag.py::test_a_kill_before_the_pending_ref_leaves_nothing_pending_and_compose_is_not_approved` |
| Row 2: a kill after the pending ref; a rerun composes and tags | `test_release_tag.py::test_a_kill_after_the_pending_ref_is_reported_and_a_rerun_composes_and_tags_it` |
| Row 3: a kill after the zip link; the rerun gives the same zip bytes and name, and the tag names it | `test_release_tag.py::test_a_kill_after_the_zip_link_reruns_to_the_same_zip_bytes_and_name_and_tags_it` |
| Row 4: a kill after the release tag; open deletes the pending ref | `test_release_tag.py::test_a_kill_after_the_release_tag_is_finished_by_the_open_alone` |
| With the cache deleted, and from a second clone without a machine library: the same payload entry digests and the same `manifest.json` | `test_release_compose.py::test_a_release_after_deleting_the_cache_and_one_from_a_second_clone_give_the_same_entries_and_manifest` |
| A missing large output gives `release.missing_output` naming it | `test_release_compose.py::test_a_missing_large_output_is_release_missing_output_naming_it_and_nothing_is_written` |
| `lamp-cnc-link` is refused until its unsupported parts are waived | `test_release_compose.py::test_lamp_cnc_link_is_refused_until_its_unsupported_parts_are_waived` |
| A newer approval leaves the older zip untagged in `exports/` | `test_release_tag.py::test_a_newer_approval_leaves_the_older_zip_untagged_in_exports` |
| Two worktrees [C-07] | `test_release_compose.py::test_a_release_composed_in_a_linked_worktree_holds_the_large_output_of_a_build_attached_in_the_main_one` |
| A signing git past its bound gives `release.sign_failed`, no release tag and no unsigned tag; a rerun with a working git tags the release | `test_release_tag.py::test_a_signing_git_that_times_out_leaves_the_pending_release_for_a_rerun`; the rerun signs with an SSH key, and `git verify-tag` accepts the signature |
| Only no git, or no `user.signingkey`, gives an unsigned tag | `test_release_tag.py::test_with_no_git_on_the_path_the_release_tag_is_unsigned_with_its_warning` |
| A user's file at the zip's name is never overwritten | `test_release_tag.py::test_a_zip_name_that_holds_other_bytes_is_a_conflict_and_is_left_as_it_is` |
| A signing git that outlives its killed compose never tags the older approval; the newer one composes and is tagged, and both zips stay (review r1, P0) | `test_release_tag.py::test_a_signing_git_that_outlives_its_killed_compose_never_tags_the_older_approval` |
| A failed B2 of the release tag keeps the pending ref through open and through compose; the tag's sync comes before the pending ref's delete (review r1, P0) | `test_release_tag.py::test_a_release_tag_whose_sync_fails_keeps_the_pending_ref_until_its_sync_succeeds`, once for open and once for compose |
| Open settles a release only by compose's check: a tag with the approval on another commit doesn't settle it | `test_release_tag.py::test_a_release_tag_with_the_approval_on_another_commit_never_settles_the_pending_release` |
| An executable source file is composed, with mode 0644 in the zip | `test_release_compose.py::test_an_executable_source_file_save_captured_is_composed_with_the_zip_s_mode_0644` |
| A rerun removes the temporary zips a killed compose left, and nothing else | `test_release_compose.py::test_a_rerun_removes_the_temporary_zip_files_a_killed_compose_left_and_nothing_else` |
| A file at the zip's name is read no further than the new zip's size | `test_release_compose.py::test_a_file_at_the_zip_s_name_is_read_no_further_than_the_new_zip_s_size` |
| The zip holds one entry's bytes at a time | `test_release_compose.py::test_the_zip_holds_one_entry_s_bytes_at_a_time` |
| Nothing is written through an `exports/` link | `test_release_compose.py::test_an_exports_folder_that_is_a_link_is_refused_and_nothing_is_written_through_it` |

**Bounded system git [INV-12].** PR #1052 built the runner and its tests. They are in `KT/storage/test_system_git.py` under other names, and the inventory row names this bead. Constitution VIII is met by these existing tests, so none is duplicated:

| The bead's name | The test on main |
|---|---|
| `test_system_git_that_times_out_is_ended_and_reported_unavailable` | `test_a_git_that_does_not_end_within_its_time_is_ended_with_its_descendant_and_gives_timeout` |
| `test_system_git_that_answers_past_its_cap_is_ended_and_reported_unavailable` | `test_a_git_that_writes_past_its_output_cap_is_ended_and_gives_output_too_long` |
| `test_no_git_on_path_is_reported_not_installed` | `test_no_git_on_the_path_gives_not_installed` |
| `test_system_git_that_fails_reports_its_status` | `test_a_git_that_ends_with_a_status_gives_failed_with_that_status_and_none_of_its_text` |
| `test_repository_overrides_in_the_environment_never_reach_system_git` | `test_the_variables_that_redirect_git_or_configure_it_are_removed_and_the_others_pass_through` |
| `benchhand doctor` with no git on `PATH` warns with `not_installed` | `tests/env/test_doctor.py::test_no_git_is_a_warning_with_the_runner_s_code_and_reason_not_installed` |

`packages/benchhand/tests/api/test_server_tools.py`, `test_cli_debug_call.py` and the f01 seeds list `release.compose`. F06 has it in the `release` family and in its outcome map. F08 has a seed for its scripted orderings and its two-session cell. On the fuzz seed, which is the prototype's layout, every damaged tree and every ordering gives `release.no_project`, and nothing is written.

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` was put in `<repo>/lamp-fdm`, saved as 0.1.0 by `project.save_support.world(lamp=True, subfolder="lamp-fdm")`, built with `build_version` on the in-process kernel of `kernel/test_attach.py`, and attached. Every other step went through the real tool chain, with `benchhand debug call --json` in the copy's folder. `HOME` was an empty folder. The scratch files are not in the tree.

1. `release.compose {"version": "0.1.0"}` before any approval gave `refused` with `release.not_approved`, and `exports/` didn't exist.
2. `release.prepare` gave `ok`, `view_sha256` `d45ccdd7…`, 22 waivable pairs and 33 payload entries. `release.approve` with a waiver for each gave `ok`, `manifest_sha256` `b2315469…`.
3. An SSH signing key was set in the copy's repository configuration. `release.compose` then gave `ok`: `refs/tags/release/v0.1.0`, `exports/lamp-fdm-v0.1.0-54d17ce0.zip`, `signed: true`, and no finding.
   - The zip hashes to its `zip_sha256` and holds 34 entries. Its `manifest.json` hashes to `b2315469…`, the approved manifest.
   - `git verify-tag release/v0.1.0` gave "Good "git" signature" with that key. The tag targets the build commit `1e31bd6c…`, and no `release-pending` ref is left.
4. A second `release.compose` gave `refused` with `release.released`, and `project.open` reported nothing. `git fsck` reported no error. Its only notes are dangling commits, among them the approval commit, whose approval is now in the tag.

## Decided where the design is open

- **`<project>` in the zip name** is the last segment of the project path that the version's manifest records, as `cad/<project>.FCStd` takes it (§22). For a project at its repository's root it is `project`, so the name doesn't depend on the clone's folder.
- **The release tag's message** is a JSON document, `store/release-tag`, on one line: the approval object of `approval.json` and `zip {name, sha256}`. A tag "holds this approval" when the approval objects are equal. Compose's own lookup after `git tag -s` compares the whole line.
- **The release tag message's bound** is 64 MiB (`refs.RELEASE_TAG_MESSAGE_CAP`), not the version tag's 64 KiB, because the approval lists every payload entry and waiver.
- **The signing settings** are read with `git config -z --get-regexp '^(user|gpg)\.'` through the runner, within 5 s and 64 KiB. These are the values git reads for the project repository, conditional includes counted. The last `user.signingkey`, when it names a key, means signed. Status 1 (nothing set) or no git means unsigned. Any other outcome is `release.sign_failed`, because compose can't tell a key from none. The scratch repository gets those settings as `-c`, because the runner removes the `GIT_CONFIG*` variables.
- **A rerun after the release tag** finishes from the tag. It deletes the pending ref and returns the tag's zip name and sha256. It doesn't compose again.
- **`release.sign_failed` is an `error`** with `release.compose` as the next step. `release.missing_output`, `release.not_approved`, `release.zip_conflict` and `release.released` are `refused`. `release.exports_unusable` is an `error`.

## Departures

- **The INV-12 tests aren't new.** They landed with the runner in #1052, under the names in the table above.
- **The recipient test is automated without the browser.** It extracts the zip under a path with spaces, with no benchhand, MCP or kernel. It checks every entry against `manifest.json` and checks that every link of each page names a file of the zip and none names the network. The design's full run on a separate recipient machine, which opens the pages and toggles a part in the viewer, wasn't done here (Known gaps).

## Known gaps

- **Temporary zips a killed compose leaves.** A compose killed while it writes the zip leaves `exports/.release-<hex>.zip.tmp`. Nothing removes it, because a file of that name can't be told from the user's own, and compose deletes only what it made. The leftover is harmless: the zip's name never matches it, and the next compose writes its own temporary file. Delete it by hand.
- **The viewer in a browser.** No Chrome runs here, and the in-process kernel's product GLB is one triangle with no parts. So no test opens the zip's `viewer.html` and toggles a part. The zip's `viewer.html` is the build's `viewer/index.html`, held to its sha256, and M4.2's `viewer/test_viewer.py` opens that page in Chrome in CI. The design's recipient run on a separate machine is the owner's.
- **Memory.** Compose holds one entry's bytes at a time, read whole before it is written. That can be up to the 1 GiB a build measures of an output. No entry is read in pieces from `<C>/large/`.
- **`exports/` isn't git-ignored** in the run above. The §1 `.gitignore` lines of the first named save aren't on main.
- **`analysis/<PN>/<case>.png` as standalone files** (M6.8b) have no zip path in the payload plan of M4.5, so the zip doesn't carry them. The recipient still sees each image: the approved `index.html` embeds them as data URIs, and the PDF names them (`kernel/build_documents.py`, `report/__init__.py`). The handover's FEA entries are M6.6's.
- `version.verify`, `benchhand verify --recompose`, the list of untagged zips and `release.withdraw` are M4.7's and M5's.
