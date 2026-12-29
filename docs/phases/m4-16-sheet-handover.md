<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.16: Sheet parts in the handover

Bead bhn-hdcaj.16. Design-v8.7 §6 (Sheet metal), §10 and §14 M4.16, O22, C-53, K-7. M4.16a (#1486) runs the sheet plugin in a build and writes `cut/<PN>.dxf` and `cut/<PN>.bends.json`. M4.6 (#1455) composes the zip. This phase puts the sheet results in the report and tests the cut files in a release.

## What landed

- **`report/report` 0.9.0** adds the required `sheet`, one `ReportSheetPart` per made part of the `sheet` process, in part-number order:
  - `checks`: each matched `sheet.*` result, in the plugin's check order, with `release`. A `pass` or `not_applicable` result needs no waiver. A `warn` or `unknown` result reads `waiver required`, and for a `fail` no waiver clears it. The rule is the release gate's own (`release.checks.PASSING` and `WAIVABLE`).
  - `flat`: the thickness, the flat size and area, and the bend table, one `CadAppUnfoldBend` per bend. Only a `sheet.unfold` pass has it.
  - `k`: the K, the bend-table row it came from or why none matched, the convention and the source.
  - `order`: the order flatmat proposes, its steps, the bends left unchecked, the node count and what the model leaves out. Only a `bend.sequence_unproven` result has one, so an order cut short or blocked by a collision isn't shown as a proposal.
- **The sheet checks fill those fields** in their results' `report`. `sheet.unfold` holds the flat pattern on a pass. `sheet.k_factor` holds `row`, `convention` and `source` on both its paths. `sheet.bend_sequence` holds `leaves_out` (`checks.LEAVES_OUT`: the bend zones, formed features, springback, the back gauge, the operator's hands, and hems, joggles and lances). `k_source` moved from `plugin.py` to `unfold.py` so both modules use it. A result report that doesn't fit the contract refuses the report.
- **`report/index.html` and `report/report.pdf`** have a "Sheet parts" section: the flat pattern, the bend table, the K, the proposed order and each check with its release line.
- **The zip** needed no change. `release.prepare` already plans both cut roles from the plugin's `required_outputs`, and compose already ships them.
- **Fixture.** `providers/sheet-flatmat/tests/fixtures/BRK-0001.dxf` is the DXF the provider writes for the recorded `bracket-coupon` request. The release tests' kernel writes it as the second unfold's DXF.

## Acceptance

| Acceptance | Test | On origin/main |
| --- | --- | --- |
| A waived `sheet-bracket` release holds both `cut/` entries, with the build's digests | `release/test_release_sheet.py::test_a_waived_sheet_bracket_release_holds_both_cut_files_with_the_build_s_digests` | passes (M4.6 and M4.16a shipped it) |
| The report shows each check, and "waiver required" for `sheet.bend_sequence` | `report/test_report_sheet.py::test_the_report_shows_each_sheet_check_and_waiver_required_for_the_bend_sequence`, `::test_a_failed_sheet_check_is_one_no_waiver_clears` | fails |
| The K with its row, convention and source | `report/test_report_sheet.py::test_the_report_shows_the_k_with_its_row_convention_and_source` | fails |
| The proposed bend order with what the model leaves out | `report/test_report_sheet.py::test_the_report_shows_the_proposed_bend_order_with_what_the_model_leaves_out`, `::test_an_order_flatmat_did_not_find_is_no_proposal` | fails |
| The bend table in the report PDF | `report/test_report_sheet.py::test_the_report_pdf_holds_the_flat_size_and_the_bend_table`, `::test_a_part_whose_unfold_isn_t_a_pass_shows_no_flat_pattern` | fails |
| The waiver is in `manifest.json` only | `release/test_release_sheet.py::test_the_report_says_waiver_required_and_only_the_manifest_holds_the_waiver` | fails |
| Two releases with different waiver reasons have identical report PDFs [C-53] | `release/test_release_sheet.py::test_two_releases_with_different_waiver_reasons_have_identical_report_pdfs` | passes (the report was already fixed at build) |
| ezdxf opens the DXF from the zip and finds the report's flat size | `release/test_release_sheet.py::test_the_zip_s_report_states_the_flat_size_of_its_dxf` (the zip's DXF is the fixture's bytes and its report says 72.922123 x 30 mm), with `providers/sheet-flatmat/tests/test_plugin_recordings.py::test_ezdxf_opens_the_bracket_dxf_the_release_ships_and_finds_the_recorded_flat_size` | fails |
| A release with `bend.k_missing` unwaived is refused | `release/test_release_sheet.py::test_a_release_with_bend_k_missing_unwaived_is_refused` (`release.blocked`) | passes (M4.5's gate) |

The "on origin/main" column ran the new tests and the updated `SheetFake` on a scratch worktree of origin/main at 49292141d. Three rows pass there: main already has that behaviour, and the tests now guard it. Both new test files passed three times in random order.

## Verified against a copy of the real record

A copy of `tests/fixtures/sheet-bracket`, with brake-a's v12 at the catalogue's 1.2 mm shoulder, was saved as 0.1.0. It was built on the stand-in kernel with the provider's recorded unfolds and attached, and the real `prepare`, `approve` and `compose` ran on it. `HOME` was an empty folder.

1. `exports/sheet-bracket-v0.1.0-e94ab19c.zip` holds 17 entries, `cut/BRK-0001.bends.json` and `cut/BRK-0001.dxf` among them. Their sha256 (`eb79542a…`, `bab25948…`) are the build receipt's.
2. The zip's `index.html` report gives BRK-0001 a flat size of 72.922123 x 30 mm, K 0.42 from the coupon row (`din`, "coupon: three 90° coupons, 2026-12-20") and the proposed order 1, 2. Each check has its release line, and only `sheet.bend_sequence` reads `waiver required`.
3. In the `sheet-flatmat` environment, ezdxf opened the extracted `cut/BRK-0001.dxf`: units 4 (mm), outline 72.922123 x 30.0 mm.

## Decided where the design is open

- **What a release needs of each result** is a field of each sheet row, not a flag of `sheet.bend_sequence` only. It is the release gate's rule, so a report shows "waiver required" for every sheet pair a release must waive.
- **The bend document isn't changed.** `cut/<PN>.bends.json` keeps its `k` of `model`, `convention` and `source`. The row's text is in the report's `k`.
- **`report.json` isn't a zip entry** (M4.5's payload), so the zip's report is the data `index.html` embeds, and the tests read it there.

## Departures

- **ezdxf isn't in the root environment**, so no core test opens the DXF. The release test holds the zip's DXF to the fixture's bytes and the report's flat size to 72.922123 x 30 mm. The provider's suite opens that fixture with ezdxf and finds the same size, and checks that the provider still writes a DXF with the same outline and entities for that request. Bytes aren't compared there, because another platform's OCP may round a last digit differently.
- **"Two releases"** are two approvals of one build with different waiver reasons. The first compose is killed once its zip is in `exports/`, and the second is composed and tagged. A version takes one release tag, so two tagged releases of one build can't both exist.
- **The release tests are in the heavy tier** (`tests/heavy-tests.txt`): each builds, attaches and composes, at about 1 s. The report's sheet section is in `report/test_report_sheet.py`, which runs on every PR.

## Known gaps

- **The full recipient run** on a separate machine, with `sheet-bracket` built on the installed candidate, is M5.6's [K-7].
- **`bend.not_simulated`, `bend.k_extrapolated` and `not_applicable` for a part with no bend** aren't built (M3.25's notes). The report shows whatever result the plugin gives.
