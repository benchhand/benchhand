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
- **Fixtures**: `sheet-box`, a box folded from one strip whose bends no order clears. `sheet-bracket` keeps §7's press brake, whose v12 has a 1.5 mm shoulder that no catalogue die of flatmat has. Its model takes `hole_x` and `relief_into_base`, and a flange may rise only to the bend's outer radius, so the variants that fail a check can be built. The tests make most cases on `brake-a` with the catalogue V12's 1.2 mm shoulder (`sheet_support.CATALOGUE_DIE`), and `bracket-fixture-brake` on the fixture's own die.

## How the checks read flatmat

- The plugin reads each reply as the generated `CadAppUnfoldOutput` reads it. A reply that breaks it, such as one with no `warnings` list, or that holds a number that isn't finite, is no result (`measurement.missing`). A second unfold whose thickness keys to another step than the probe's, or whose bends weren't developed with the row's K, isn't a verified pass.
- An unfold that is not a verified pass (a warning, a readback that disagrees, no readback, evidence that contradicts the probe) makes `sheet.unfold` `unknown` with `unfold.unproven`, and every other check `unknown` with the same code. flatmat's refusal is a `fail` of `sheet.unfold`.
- `sheet.k_factor` passes when the machine has one row for the material, the measured thickness, the punch and the die. The basis follows the row's source: `coupon` is `calibrated`, `shop` and `vendor` are `machine`, `standard` is `generic`. With no row the unfold used DIN 6935, and the check is `unknown` with `bend.k_missing` and basis `generic`.
- `sheet.min_flange`, `sheet.hole_to_bend` (`DFM_FORM_NEAR_BEND` among its codes) and `sheet.bend_relief` fail on flatmat's warnings of their rules, naming each bend; an `info` finding goes in the message. A rule that didn't run is `unknown`. flatmat takes the die's V from the thickness when it isn't given the tools, so a V-dependent finding (flange, hole to bend, tonnage, air-bend radius) counts only when the reply's V is the selected die's: otherwise `sheet.min_flange` and `sheet.hole_to_bend` are `unknown`, naming the tool that matches no catalogue die, unless a finding V doesn't decide fails them. The basis is `machine` when the press brake's `rules` table overrides a figure the rule judges by, else `generic`.
- `sheet.bend_sequence` is never a pass for a part with bends. A found order is `unknown` with `bend.sequence_unproven` and the order, its steps and node count in `report`. No order, with a collision named, is a `fail` with `bend.no_order`; at flatmat's 2000 nodes it is `unknown` with `bend.search_limit`, because a search cut short doesn't show that no order exists. The limit is flatmat's own, which the hook doesn't take, so the plugin offers no other. Without tools flatmat knows, no order is searched (`bend.tooling_missing`).
- `sheet.other_rules` holds the rest of flatmat's rules, tonnage among them. A finding fails (an `info` finding warns). With no `max_force_kn` it is `unknown` naming that field (`limit.missing`). flatmat runs no rule against the press brake's bed, so the plugin holds `bed_length_mm` against the flat pattern's diagonal, the longest a bend line in it can be: no `bed_length_mm` is `unknown` naming it, a shorter bed is `unknown`, and only a bed at least that long passes. The tonnage judged stays in the message whatever the result.

## Acceptance

Every test is in `packages/benchhand-core/tests/process/test_sheet.py` unless named otherwise. The provider's answers are recorded in `sheet_unfolds.json`, and `providers/sheet-flatmat/tests/test_plugin_recordings.py` unfolds the same parts with the same requests and holds each reply equal.

| Acceptance | Test |
| --- | --- |
| `sheet-bracket` gets one result per expected pair | `test_sheet_bracket_gets_one_result_per_expected_pair` |
| `sheet.unfold` passes, `sheet.bend_sequence` is `unknown` with `bend.sequence_unproven` and the order | `test_the_bracket_unfolds_and_its_bend_order_is_a_proposal_never_a_pass` |
| No row: DIN 6935 and `bend.k_missing`, basis `generic`; the coupon row passes `calibrated` | `test_with_no_matching_bend_row_the_unfold_uses_din_6935_and_k_factor_is_unknown_generic`, `test_with_the_coupon_row_k_factor_passes_with_the_calibrated_basis` |
| A 4 mm flange, a hole at 1 mm and no reliefs each fail their check, naming the bend | `test_a_flange_a_hole_or_a_missing_relief_fails_its_check_naming_the_bend`, `test_the_failures_message_is_flatmats_own_wording_with_the_bend_and_the_figures` |
| `sheet-box`: `bend.no_order` naming the collision; a search cut short: `bend.search_limit` | `test_a_box_no_bend_order_clears_fails_bend_sequence_naming_each_collision`, `test_a_search_flatmat_cut_short_at_its_node_limit_is_unknown_with_bend_search_limit` (departure below) |
| A sharp bend with an assumed radius: the unfold and every bend check `unknown` | `test_a_sharp_bend_with_an_assumed_radius_makes_the_unfold_and_every_bend_check_unknown`, `test_a_pass_with_a_warning_or_a_disagreeing_readback_is_not_a_pass` |
| A requirement bound to `sheet.unfold` gives `requirement.check_mismatch` | `test_a_requirement_bound_to_sheet_unfold_is_a_check_mismatch` |
| The BOM row | `test_the_bom_row_holds_the_sheet_the_blank_the_bends_k_and_the_press_brake` |
| A removed `cut/<PN>.dxf` gives `output.missing` | `test_a_build_whose_dxf_is_removed_fails_outputs_present_with_output_missing` |
| Missing capacity [C-11]: the tonnage result, `unknown` naming `max_force_kn`, a fail | `test_the_tonnage_rule_of_a_brake_with_a_capacity_gets_its_result`, `test_a_brake_without_max_force_kn_leaves_other_rules_unknown_naming_the_field`, `test_a_part_that_exceeds_the_brakes_capacity_fails_other_rules`, `test_other_rules_cannot_pass_without_bed_length_evidence` |
| A `spec.md` change reuses the unfold from the part cache; a `sheet-flatmat` bump misses | `packages/benchhand-core/tests/kernel/test_sheet_part_key.py::test_a_second_build_after_a_spec_change_reuses_the_unfold_from_the_part_cache`, `::test_a_sheet_flatmat_version_bump_misses_the_cache` |

## Departures

- **The tools reach flatmat by geometry.** `cad-app/unfold` takes a punch and a die by flatmat's catalogue names, and the machine's tools carry geometry under names of their own (`straight-88`). The plugin sends a tool only when its figures equal a catalogue tool's, and otherwise sends none, so no bend order is searched and no tool rule runs (`bend.tooling_missing`): a plan against other tools than the machine's would be no evidence about it. `tooling.py` holds the catalogue's figures, and the provider's test holds them equal to the installed flatmat's. The fixture die's 1.5 mm shoulder isn't the catalogue V12's 1.2 mm, so `sheet-bracket` as it stands gets no bend order and no V-dependent pass, and the tests name that mismatch.
- **The node limit isn't lowered to 1.** `cad-app/unfold` doesn't take a node limit, and flatmat's `check` searches to its own 2,000 nodes, so a limit of 1 in the plugin would only relabel a finished search. `search_limit` is shown on the provider's 24-bend zig-zag instead, whose real search, recorded through the provider, runs to 2,000 nodes.
- **The press brake's BOM column is its tools** (`straight-88 / v12`) and its force. The plugin gets the machine's fields, not its id.

## Known gaps

- **No process plugin runs in a build job yet** (M3.7 and M3.9 say so), so the plugin's requests to `sheet-flatmat` are served only by the tests' recorded answers. The build's `measure` adds the part's `step` and the `dxf` destination to a request's `arguments` and runs the hook of the named provider; its `produce` answers the DXF request (`{"artifact": "dxf", "measurement": "unfold"}`) with the verified `dxf` artifact of that measurement's call, never a new one. The plugin asks for the cut pair only when that call is a verified pass.
- **`bed_length_mm` is held against a bound.** The unfold gives no bend line's length, so a bed shorter than the flat pattern's diagonal is `unknown`, not a fail.
- **The material's air-bend radius** isn't in a material's sheet table, so every material is asked of flatmat with 0.16, flatmat's figure for steel. It only decides whether a bend's radius is one the die gives, and it sets no pass.
- **A part's tool width and clamp** are the catalogue's, as the machine's fields don't state them.
- **Corner and other geometry rules** of flatmat that no check names (`sheet.other_rules` holds them) are judged only as flatmat reports them.
- **Variants' STEP files** are written by `providers/sheet-flatmat/tests/fixtures/make_variants.py` in a CadQuery kernel environment, and the suite doesn't run it.
- **A job root replaced by a link** while the plugin runs: the contained writer refuses a linked `cut/` and a linked file, but opens the job root itself following a link. Refusing it needs an edit inside benchhand's own job folder, so it is hardening under ADR-0026, filed as bhn-vtrqj.

## Fix round 1 (review of 2f433093)

Each fix has the review's regression test, in `test_sheet.py`, and each fails on 2f433093.

- **Bed length** [C-11]: `test_other_rules_cannot_pass_without_bed_length_evidence`.
- **Tools flatmat lacks**: `test_unmatched_die_cannot_credit_a_rule_using_its_v`, on the fixture's own brake and on a wider die, with flatmat's real reply to the request that carries no tooling.
- **Formed features**: `test_formed_feature_near_a_bend_fails_hole_to_bend`, and `test_an_info_finding_of_a_claimed_rule_goes_in_the_message_and_does_not_fail` for the severity split.
- **Measurements**: `test_unfold_evidence_must_match_the_selected_bend_row` (a thickness of 1.8 mm, a bend K of 0.44, no `warnings`, a null `warnings`); `test_the_k_row_is_chosen_by_the_measured_sheet_not_the_authored_one` guards the selection, which already used the measurement.
- **The DXF**: `test_failed_final_dxf_readback_leaves_the_cut_pair_missing`, with and without a diagnostic DXF.
- **The bends write**: `process/run.py` writes every output contained below the build tree, each folder opened with no link followed and the file created by a no-replace rename (`storage.inside.open_folder_below`, `storage.atomic.write_new_at`). A link or a taken name is `build.path_refused`, and the role isn't credited: `test_inline_bends_output_does_not_overwrite_through_a_symlink`.
- **The node limit**: `test_a_search_flatmat_cut_short_at_its_node_limit_is_unknown_with_bend_search_limit`, on a real search.
- **The K table**: `process/sheet` 0.2.0 bounds a row's `k_by_r_over_t` to 64 points, the hook's `kTable` bound: `test_a_k_table_the_record_holds_is_one_the_hook_takes_whole`.
- **The fixture**: `sheet-bracket` is §7's brake again, and `test_unmatched_die_cannot_credit_a_rule_using_its_v[fixture]` reports its mismatch; `test_the_catalogue_die_is_a_case_of_its_own_that_reaches_flatmat_as_its_tools` keeps the catalogue die apart.

Left for later, from the review's P2 notes: a bend document that names its row, the BOM's `flat_area_mm2` and the brake's name, `not_applicable` for a part with no bend, `bend.not_simulated`, `bend.k_extrapolated`, and `sheet.provider_outdated` on every affected check. Fix round 2 refuses a duplicate key.

## Fix round 2 (review of 44e36760)

Each fix has the review's regression test, in `test_sheet.py`, and each fails on 44e36760.

- **A readback that contradicts itself**: a final unfold whose pass says its DXF agrees and lists a problem isn't a pass at the plugin seam either, so the plugin asks for neither cut file: `test_failed_final_dxf_readback_leaves_the_cut_pair_missing[True-True]`.
- **Bends lost between rounds**: the unfold's bends must be the probe's, one for one, by id, kind, direction, angle and inner radius; a final reply that lost them is `unfold.unproven`: `test_unfold_evidence_must_match_the_selected_bend_row[_no_bends-unfold4]`. The run keeps a round's reply only when it answers the keys that round asked and no other, so a second round can't replace the probe: `test_a_second_round_that_also_answers_the_probe_keeps_the_first_rounds`. A plugin that asks one key twice is refused: `test_a_plugin_that_asks_a_measurement_key_twice_is_refused`. A part with no bends gets no calibrated K and no bend order, both `unknown` with `measurement.missing`: `test_a_part_with_no_bends_earns_no_calibrated_k_and_no_bend_order`.
- **Empty DFM evidence**: a press brake with no `max_force_kn` leaves `sheet.other_rules` unknown naming it, whatever `notRun` lists: `test_a_brake_without_max_force_kn_is_unknown_even_when_flatmat_lists_no_skipped_rule`. A press-brake bend with no per-bend figures in the check block, or an id another bend shares, leaves the flange, the hole-to-bend and the tonnage unknown: `test_a_check_block_with_no_per_bend_figures_credits_no_flange_and_no_tonnage`. flatmat judges no flange of a joggle and doesn't list the rule as skipped, so `sheet.min_flange` of a part with one is unknown: `test_a_joggle_flatmat_does_not_judge_the_flange_of_gets_no_min_flange_pass`, on the provider's joggle with the catalogue tools, recorded from flatmat as the `joggle` case.
- **Not in this round**: the job root followed through a link (the review's fourth finding) is bhn-vtrqj, under Known gaps.
