<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.6b: partial OKH export of the release manifest

Bead bhn-bn3w.9.19 (design-v8.8, M6.6). It rewrites bhn-0wy; the lead closes or moves that bead. The handover zip gains an `okh.toml`, derived from the release manifest and the project's `[project]` table, stored with the approval as `manifest.json` is, and checked by `benchhand verify`. The file is a **partial Benchhand export** that a recipient can't submit to OKH-LOSH as it stands, and it says so itself.

## What landed

- **The contract** (`contracts/store/okh.tsp`, `store/okh` 0.1.0, new on this branch, so main holds no earlier version): `OkhManifest`, the document an `okh.toml` is held to. The keys are OKH v2.4's: `okhv` (`2.4`, the version whose field names the file uses; it doesn't say the file conforms), `name`, `version`, `licensor`, `readme` and `bom`. `release_date` is Benchhand's own key, which OKH leaves open. The `benchhand` table is Benchhand's too: `partial = true`, `source = "manifest.json"` and `missing`, the required OKH fields the file lacks. The object is closed. Each text is one line of at most 400 characters with no control character, so it is a TOML basic string as it stands.
- **`benchhand_core.release.okh`**: `okh_bytes(manifest, settings)` writes the bytes and `project_settings(tree)` reads the `[project]` table of the version's `benchhand.toml` through `project.committed.read_blob`, so a link, a folder, an empty file and a file past the project TOML limit are refused as any read of a version's file refuses them; only an absent file is no table. The file reads only the release manifest and that table, whose file the version's manifest holds by sha256.
  - The file opens with a comment that says it is a partial Benchhand export, not a complete OKH-LOSH manifest, and that `version.verify` checks it as an integrity check, not a conformance check.
  - `name` is the title, else the project folder's name. With neither (a project at the repository's root with no title) it is left out. No literal fallback is written.
  - `organization` is never written. OKH means the licensor's or the contributors' organisation by it, the `[project]` table names neither, and `maker` makes the product, which isn't the same. The field is gone from the contract.
  - `version` is the manifest's. `release_date` is the date of the approval's `at`.
  - `licensor` is `[project] licensor`. A blank one, or one the contract refuses, is left out. No placeholder is ever written, so no `HUMAN-OWNED` string can appear.
  - `readme` is `index.html` and `bom` is `bom.csv`, each only when the manifest's entries list it.
  - `[benchhand].missing` lists, in the order `name`, `repo`, `license`, `licensor`, `function`, each required field the file lacks. The `[project]` table holds no `license` or `repo` field, so those two and `function` are always listed. If a later bead adds them to the record, the file fills them from it; a live git remote and a guessed licence are never a source.
  - `store/okh` 0.2.0 pins `missing` to the four lists the renderer can emit, by whether `name` and `licensor` are present, with an `allOf` of four conditionals on the root. A hand-edited list such as `name`, `repo`, `function` for a file that holds both fields is refused by the schema alone. This is shape polish: `benchhand verify` compares the file byte for byte with the one it renders, and that comparison stays the check.
- **`release.approve`** writes `okh.toml` into the pending commit beside `approval.json` and `manifest.json`. A `[project]` table that can't be read is `release.record_unreadable`, with nothing written.
- **`release.compose`** reads the pending commit's `okh.toml`, holds it to what its manifest and the version's `[project]` table derive (else `release.record_unreadable`, approve again), and copies it into the zip byte for byte. A pending commit without one is `release.record_unreadable` too. `release_date` comes from the approval, not a clock, so a compose on a later day keeps it.
- **`version.verify`** counts `okh.toml` as a zip entry. The `zip` row derives it again from the issued zip's own `manifest.json`, once that passed, and the version's `[project]` table. Other bytes, or none, are the new error `zip.okh_mismatch`. This is an integrity check of the partial export, never an OKH conformance check. `recompose` writes the issued `okh.toml` back as it writes `manifest.json`.

## Departures and known gaps

- **The OKH-LOSH schema isn't vendored.** `okh.schema.json` of iop-alliance/OpenKnowHow (commit 9b53cecb, OKH 2.4) is AGPL-3.0-or-later, which this repository's licence can't take in. So the file is validated against the `store/okh` TypeSpec model alone, as the bead allows. The model names OKH's fields and no more.
- **The upstream schema would refuse the file as it stands.** It requires `okhv`, `name`, `repo`, `license`, `licensor` and `function`, and Benchhand knows none of `repo`, `license` or `function` from a manifest and `[project]`. The bead says an unknown field is left out, so those are left out too, and the file lists them as missing instead of passing as complete. Making it submission-ready needs the project record to hold them. Importing the product contract's licence terms is a follow-up that must bind the authoritative value to the saved version.
- **`release_date` and the `benchhand` table** are no OKH fields. OKH leaves other keys open.
- **`release`, `documentation-language` and `licensor`'s `Name <email>` form** aren't written: the zip's name holds its own sha256, which the zip can't contain, and the manifest holds no language or email.
- **Older releases.** A pending approval written before this change holds no `okh.toml`, so compose asks for a new approval, and verify reports `zip.okh_mismatch` for a zip with none. The contracts are provisional and no release has shipped.
- **Test time.** `test_release_okh.py` builds the lamp once for the module and once for each case that edits it, about 1.7 s a case, so `tests/heavy-tests.txt` lists the file. The tamper cases sit in `test_version_verify_release.py`.

## Verification

A waived `lamp-fdm` release was built, approved and composed through the real functions, and its zip holds `okh.toml`:

```toml
# A partial Benchhand export, not a complete OKH-LOSH manifest: it holds only the fields a Benchhand release
# record knows, so it can't be submitted as it stands. [benchhand].missing lists the fields OKH requires that
# this file lacks. version.verify checks that these bytes are the ones the approved release derives; that is an
# integrity check, not a conformance check against OKH.

okhv = "2.4"
name = "Lamp arm"
version = "0.1.0"
release_date = "2026-12-28"
readme = "index.html"
bom = "bom.csv"

[benchhand]
partial = true
source = "manifest.json"
missing = ["repo", "license", "licensor", "function"]
```

The new tests were copied onto the PR head `ff26eaf7` and run there; the table says which fail:

| Acceptance | Test | On ff26eaf7 |
|---|---|---|
| The waived lamp's `okh.toml` validates against the model, with the `benchhand` table | `test_release_okh.py::test_a_waived_lamp_s_okh_toml_validates_against_the_okh_contract` | fails: the file has no `benchhand` key |
| The artifact itself declares it is partial, lists what it lacks and omits unavailable fields | `test_the_okh_toml_declares_in_itself_that_it_is_partial_and_names_what_it_lacks` | fails: no comment, no table |
| The partial file still passes `version.verify` | `test_the_partial_okh_toml_still_passes_benchhand_verification` | passes on the old code too; it guards the new bytes against verify |
| It holds no `HUMAN-OWNED` string | `test_the_okh_toml_holds_no_human_owned_string` | passes on the old code too |
| `release_date` is the approval's date, also after a later day's compose (the port of `test_release.py:672-702`) | `test_the_release_date_is_the_approval_s_date_after_a_compose_on_a_later_day` | passes on the old code too |
| A rerun of the compose killed after the zip link, across a UTC midnight after the approval, keeps the date and the zip's bytes | `test_release_tag.py::test_a_kill_after_the_zip_link_reruns_to_the_same_zip_bytes_and_name_and_tags_it` | passes on the old code too; it extends the retry case to a controlled approval date, as the review asked |
| A tampered `okh.toml` fails verify: the date really changed, a field added, the partial mark renamed | `test_version_verify_release.py::test_a_tampered_okh_toml_is_zip_okh_mismatch`, three cases | the renamed-mark case fails: the old file has no mark to rename. The date case passes on the old code too, in a year-independent form now: it changes the date actually present and asserts the bytes changed |
| An untitled root project with only a `maker` gets no `name` and no `organization` | `test_an_untitled_project_at_the_repository_root_with_only_a_maker_gets_no_invented_identity` | fails: the old file holds `name = "project"` and `organization` |
| A link blob or an oversized `benchhand.toml` is refused, an absent one is no table | `test_a_project_table_that_is_a_link_...`, `..._past_the_toml_limit_...`, `test_a_version_without_a_config_file_...` | the first two fail: the old reader parses a link's text and has no cap (the absent-file case passes on the old code too) |
| A known licensor is written and no longer listed as missing | `test_a_known_licensor_is_written_and_no_longer_missing` | fails: no `benchhand` table |
| A pending `okh.toml` its manifest doesn't derive isn't composed | `test_a_pending_okh_toml_that_isn_t_the_one_its_manifest_derives_is_not_composed` | passes on the old code too |

Run on this branch: `packages/benchhand-core/tests/release` (with the okh tests three times), `tests/test_behaviour_inventory.py`, `tests/test_contracts.py`, `node site/scripts/codes-reference.mjs`, pyright and `task hooks`.
