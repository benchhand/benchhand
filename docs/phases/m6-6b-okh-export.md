<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.6b: OKH-LOSH export of the release manifest

Bead bhn-bn3w.9.19 (design-v8.8, M6.6). It rewrites bhn-0wy; the lead closes or moves that bead. The handover zip gains an `okh.toml`, derived from the release manifest and the project's `[project]` table, stored with the approval as `manifest.json` is, and checked by `benchhand verify`.

## What landed

- **The contract** (`contracts/store/okh.tsp`, `store/okh` 0.1.0, new): `OkhManifest`, the document an `okh.toml` is held to. The keys are OKH v2.4's: `okhv` (`2.4`), `name`, `version`, `licensor`, `organization`, `readme` and `bom`. `release_date` is benchhand's own key, which OKH leaves open. The object is closed. Each text is one line of at most 400 characters with no control character, so it is a TOML basic string as it stands.
- **`benchhand_core.release.okh`**: `okh_bytes(manifest, settings)` writes the bytes and `project_settings(tree)` reads the `[project]` table of the version's `benchhand.toml`. The file reads only the release manifest and that table, whose file the version's manifest holds by sha256.
  - `name` is the title, else the project folder's name, else `project`, as the zip is named.
  - `version` is the manifest's. `release_date` is the date of the approval's `at`.
  - `licensor` is `[project] licensor` and `organization` is `[project] maker`. A blank one, or one the contract refuses, is left out. No placeholder is ever written, so no `HUMAN-OWNED` string can appear.
  - `readme` is `index.html` and `bom` is `bom.csv`, each only when the manifest's entries list it.
- **`release.approve`** writes `okh.toml` into the pending commit beside `approval.json` and `manifest.json`. A `[project]` table that can't be read is `release.record_unreadable`, with nothing written.
- **`release.compose`** reads the pending commit's `okh.toml`, holds it to what its manifest and the version's `[project]` table derive (else `release.record_unreadable`, approve again), and copies it into the zip byte for byte. A pending commit without one is `release.record_unreadable` too. `release_date` comes from the approval, not a clock, so a compose on a later day keeps it.
- **`version.verify`** counts `okh.toml` as a zip entry. The `zip` row derives it again from the issued zip's own `manifest.json`, once that passed, and the version's `[project]` table. Other bytes, or none, are the new error `zip.okh_mismatch`. `recompose` writes the issued `okh.toml` back as it writes `manifest.json`.

## Departures and known gaps

- **The OKH-LOSH schema isn't vendored.** `okh.schema.json` of iop-alliance/OpenKnowHow (commit 9b53cecb, OKH 2.4) is AGPL-3.0-or-later, which this repository's licence can't take in. So the file is validated against the `store/okh` TypeSpec model alone, as the bead allows. The model names OKH's fields and no more.
- **The upstream schema would refuse the file as it stands.** It requires `repo`, `license`, `licensor` and `function`, and benchhand knows none of `repo`, `license` or `function` from a manifest and `[project]`. The bead says an unknown field is left out, so those are left out too. A later bead can add them when the project record holds them.
- **`release_date` and `organization`.** `release_date` is no OKH field. `organization` takes the project's `maker`, which OKH describes as the organization that maintains the project.
- **`release`, `documentation-language` and `licensor`'s `Name <email>` form** aren't written: the zip's name holds its own sha256, which the zip can't contain, and the manifest holds no language or email.
- **Older releases.** A pending approval written before this change holds no `okh.toml`, so compose asks for a new approval, and verify reports `zip.okh_mismatch` for a zip with none. The contracts are provisional and no release has shipped.
- **Test time.** `test_release_okh.py` builds the lamp once for the module and once for each case that edits it, about 1.7 s a case, so `tests/heavy-tests.txt` lists the file. The tamper case sits in `test_version_verify_release.py`.

## Verification

A waived `lamp-fdm` release was built, approved and composed through the real functions, and its zip holds `okh.toml`:

```toml
okhv = "2.4"
name = "Lamp arm"
version = "0.1.0"
release_date = "2026-12-28"
readme = "index.html"
bom = "bom.csv"
```

| Acceptance | Test | On origin/main |
|---|---|---|
| The waived lamp's `okh.toml` validates against the model | `test_release_okh.py::test_a_waived_lamp_s_okh_toml_validates_against_the_okh_contract` | fails: `benchhand_contracts.models.store.okh_schema` doesn't exist |
| It holds no `HUMAN-OWNED` string | `test_the_okh_toml_holds_no_human_owned_string` | fails: the zip holds no `okh.toml` |
| `release_date` is the approval's date, also after a later day's compose (the port of `test_release.py:672-702`) | `test_the_release_date_is_the_approval_s_date_after_a_compose_on_a_later_day` | fails: the zip holds no `okh.toml` |
| A tampered `okh.toml` fails verify | `test_version_verify_release.py::test_a_tampered_okh_toml_is_zip_okh_mismatch`, two cases | fails: `okh.toml` isn't in the zip |
| A blank `maker` leaves the field out | `test_a_blank_maker_leaves_organization_out`, with `test_a_known_maker_is_the_organization` | fails: the zip holds no `okh.toml` |
| A pending `okh.toml` its manifest doesn't derive isn't composed | `test_a_pending_okh_toml_that_isn_t_the_one_its_manifest_derives_is_not_composed` | fails: compose doesn't read it |

`test_release_compose.py::test_the_recipient_extracts_the_lamp_s_zip_...` now expects `okh.toml` among the zip's files, and fails on origin/main for that reason. The module in the table above can't import on origin/main at all, since its contract is new, so its failures are import errors there. The verify cases ran on origin/main with the new tests copied in and failed on the missing member.

Run on this branch: `packages/benchhand-core/tests/release` (all pass, 6 workers), `tests/test_behaviour_inventory.py`, `tests/test_contracts.py`, and `node site/scripts/codes-reference.mjs`.
