<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.25: the sheet plugin

Bead bhn-ni4ib.26. Design-v8.7 §6 (Sheet metal) and §14 (M3.25), O22, C-11. M3.23 holds the record (the press brake, the bend table), M3.24 the `cad-app/unfold` hook. This phase is the plugin that reads them.

## What landed

- **`benchhand_core.process.sheet`**: `SheetPlugin` (`plugin.py`), its seven checks (`checks.py`), the requests to `sheet-flatmat` and the reading of its answers (`unfold.py`), flatmat's tool catalogue (`tooling.py`) and flatmat's typical materials (`materials.py`).
- **The expected set**: `sheet.unfold`, `sheet.k_factor`, `sheet.min_flange`, `sheet.hole_to_bend`, `sheet.bend_relief`, `sheet.bend_sequence` and `sheet.other_rules`, for every made part of the `sheet` process. The plugin plans `cut/<PN>.dxf` and `cut/<PN>.bends.json` before dispatch. Its BOM columns are the process, the material, `thickness_mm`, `blank_mm`, `area_mm2`, `bends`, `k_factor`, `k_convention`, `k_source`, `press_brake` and `max_force_kn`.
- **Two rounds of measurement.** The bend table's row is chosen by the thickness flatmat measures, so the plugin asks for a DIN 6935 unfold first (`probe`), then for the unfold with the row's K, the material's figures, the press brake's tools and force, and its rule overrides (`unfold`). `process/plugin.py` gains `MeasuresFurther`, the optional second round, which `process/run.py` runs after the first. An `OutputRequest` may carry its own `content`, which the run writes as it is: `cut/<PN>.bends.json` is the plugin's own document.
- **`process/outcome.py`**: the FDM plugin's `Step` and `finish`, moved out of `process/fdm` for both plugins.
- **Codes**: `bend.k_missing`, `bend.no_order`, `bend.search_limit`, `bend.sequence_unproven`, `bend.tooling_missing`, `hints.missing` and `unfold.unproven`.
- **`project/checks/requirements.py`**: `sheet.unfold` establishes no quantity, so a requirement with a quantity that names it is `requirement.check_mismatch`. The other sheet checks have no declared quantity yet, so such a pair is `requirement.check_unknown`.
- **Fixtures**: `sheet-box`, a box folded from one strip whose bends no order clears. `sheet-bracket`'s die has the 1.2 mm shoulder of flatmat's V12, its model takes `hole_x` and `relief_into_base`, and a flange may rise only to the bend's outer radius, so the variants that fail a check can be built.

## How the checks read flatmat

- An unfold that is not a verified pass (a warning, a readback that disagrees, no readback) makes `sheet.unfold` `unknown` with `unfold.unproven`, and every other check `unknown` with the same code. flatmat's refusal is a `fail` of `sheet.unfold`.
- `sheet.k_factor` passes when the machine has one row for the material, the measured thickness, the punch and the die. The basis follows the row's source: `coupon` is `calibrated`, `shop` and `vendor` are `machine`, `standard` is `generic`. With no row the unfold used DIN 6935, and the check is `unknown` with `bend.k_missing` and basis `generic`.
- `sheet.min_flange`, `sheet.hole_to_bend` and `sheet.bend_relief` fail on flatmat's findings of their rules, naming each bend. A rule that didn't run is `unknown`. The basis is `machine` when the press brake's `rules` table overrides a figure the rule judges by, else `generic`.
- `sheet.bend_sequence` is never a pass for a part with bends. A found order is `unknown` with `bend.sequence_unproven` and the order, its steps and node count in `report`. No order, with a collision named, is a `fail` with `bend.no_order`; at flatmat's 2000 nodes it is `unknown` with `bend.search_limit`, because a search cut short doesn't show that no order exists. `SheetPlugin.node_limit` is that limit. Without tools flatmat knows, no order is searched (`bend.tooling_missing`).
- `sheet.other_rules` holds the rest of flatmat's rules, tonnage among them. A finding fails (an `info` finding warns). With no `max_force_kn` it is `unknown` naming that field (`limit.missing`).

## Acceptance

Every test is in `packages/benchhand-core/tests/process/test_sheet.py` unless named otherwise. The provider's answers are recorded in `sheet_unfolds.json`, and `providers/sheet-flatmat/tests/test_plugin_recordings.py` unfolds the same parts with the same requests and holds each reply equal.

| Acceptance | Test |
| --- | --- |
| `sheet-bracket` gets one result per expected pair | `test_sheet_bracket_gets_one_result_per_expected_pair` |
| `sheet.unfold` passes, `sheet.bend_sequence` is `unknown` with `bend.sequence_unproven` and the order | `test_the_bracket_unfolds_and_its_bend_order_is_a_proposal_never_a_pass` |
| No row: DIN 6935 and `bend.k_missing`, basis `generic`; the coupon row passes `calibrated` | `test_with_no_matching_bend_row_the_unfold_uses_din_6935_and_k_factor_is_unknown_generic`, `test_with_the_coupon_row_k_factor_passes_with_the_calibrated_basis` |
| A 4 mm flange, a hole at 1 mm and no reliefs each fail their check, naming the bend | `test_a_flange_a_hole_or_a_missing_relief_fails_its_check_naming_the_bend`, `test_the_failures_message_is_flatmats_own_wording_with_the_bend_and_the_figures` |
| `sheet-box`: `bend.no_order` naming the collision; node limit 1: `bend.search_limit` | `test_a_box_no_bend_order_clears_fails_bend_sequence_naming_each_collision`, `test_with_the_node_limit_lowered_to_1_the_box_is_unknown_with_bend_search_limit` |
| A sharp bend with an assumed radius: the unfold and every bend check `unknown` | `test_a_sharp_bend_with_an_assumed_radius_makes_the_unfold_and_every_bend_check_unknown`, `test_a_pass_with_a_warning_or_a_disagreeing_readback_is_not_a_pass` |
| A requirement bound to `sheet.unfold` gives `requirement.check_mismatch` | `test_a_requirement_bound_to_sheet_unfold_is_a_check_mismatch` |
| The BOM row | `test_the_bom_row_holds_the_sheet_the_blank_the_bends_k_and_the_press_brake` |
| A removed `cut/<PN>.dxf` gives `output.missing` | `test_a_build_whose_dxf_is_removed_fails_outputs_present_with_output_missing` |
| Missing capacity [C-11]: the tonnage result, `unknown` naming `max_force_kn`, a fail | `test_the_tonnage_rule_of_a_brake_with_a_capacity_gets_its_result`, `test_a_brake_without_max_force_kn_leaves_other_rules_unknown_naming_the_field`, `test_a_part_that_exceeds_the_brakes_capacity_fails_other_rules` |
| A `spec.md` change reuses the unfold from the part cache; a `sheet-flatmat` bump misses | `packages/benchhand-core/tests/kernel/test_sheet_part_key.py::test_a_second_build_after_a_spec_change_reuses_the_unfold_from_the_part_cache`, `::test_a_sheet_flatmat_version_bump_misses_the_cache` |

## Departures

- **The tools reach flatmat by geometry.** `cad-app/unfold` takes a punch and a die by flatmat's catalogue names, and the machine's tools carry geometry under names of their own (`straight-88`). The plugin sends a tool only when its figures equal a catalogue tool's, and otherwise sends none, so no bend order is searched and no tool rule runs (`bend.tooling_missing`): a plan against other tools than the machine's would be no evidence about it. `tooling.py` holds the catalogue's figures, and the provider's test holds them equal to the installed flatmat's. The fixture die's shoulder is 1.2 mm, which the catalogue's V12 has.
- **The press brake's BOM column is its tools** (`straight-88 / v12`) and its force. The plugin gets the machine's fields, not its id.

## Known gaps

- **No process plugin runs in a build job yet** (M3.7 and M3.9 say so), so the plugin's requests to `sheet-flatmat` are served only by the tests' recorded answers. The build's `measure` adds the part's `step` and the `dxf` destination to a request's `arguments` and runs the hook of the named provider; its `produce` answers the DXF request with the artifact of that hook.
- **`bed_length_mm` isn't judged.** flatmat's tool-length rule reads a tool's own length, which the catalogue tools lack, and the unfold gives no bend length to hold against the bed.
- **The material's air-bend radius** isn't in a material's sheet table, so every material is asked of flatmat with 0.16, flatmat's figure for steel. It only decides whether a bend's radius is one the die gives, and it sets no pass.
- **A part's tool width and clamp** are the catalogue's, as the machine's fields don't state them.
- **Corner and other geometry rules** of flatmat that no check names (`sheet.other_rules` holds them) are judged only as flatmat reports them.
- **Variants' STEP files** are written by `providers/sheet-flatmat/tests/fixtures/make_variants.py` in a CadQuery kernel environment, and the suite doesn't run it.
