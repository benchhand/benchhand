<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b part two: general sizes on whole bores and shafts

Bead bhn-hdcaj.36. Design-v8.7 §10 (Part sheets). Part one (#1483, `docs/phases/m4-15b-lamp-sheets.md`) drew the
coordinate frame, the views and the axes of several faces. Part two takes the first item of what was left: a
`size = "general"` feature that no dimension of the block sizes. The rest of the list is still refused (Known gaps),
so the reference blocks still draw `drawing.unsupported`, the `lamp-fdm-sheets` fixture isn't built, and the bead is
in part done.

## What landed

The modules this touches are `general.py` (new), `resolve.py`, `intent.py`, `compose.py` and `detail_draw.py`, all
under `providers/kernel/src/benchhand_kernel/drawing/`, and the core's `kernel/sheet_stage.py`. No contract, code or
protocol version changes.

- **A general size on a whole bore or shaft** (`general.py`). The title block's general tolerance covers the size,
  but the sheet paints a size only as a dimension. So when a `size = "general"` feature has no size dimension in the
  table, no fit names it, and it resolves to one axis whose wall is whole, `compose` adds its diameter after the
  table's own dimensions, with the id `<feature>_diameter`. From then on it is the table's: it is measured, placed as
  a leader on the rim a view sees, held to the sheet's budget and reconciled. A sheet that paints it nowhere is
  refused as for any table dimension.
- **A whole axis** (`resolve_whole_axes` in `resolve.py`). It is an axis feature as part one resolves it, whose
  cylinder faces' trims close the wall. Every edge of them is an arc of the cylinder's circle at one end of the axis,
  or a line along the axis's whole length that a seam or an edge two of the faces share closes. The arcs at each end
  go once round together, within 1e-6 rad. The faces' angular parameter isn't read: a cut can leave it a full turn
  while it opens the wall (review r1). A round's arc, a bend's sector and a cut wall fail. An id that doesn't
  resolve, or resolves to a plane, is left out, never refused there. The drawing layer reads only a STEP that is one
  valid closed solid (`BRepCheck_Analyzer` valid, every shell closed, no face outside it): on any other, such as two
  oppositely oriented copies of half a wall, every feature-dependent item is `drawing.unsupported` (review r2).
- **A fit-bound general size stays on the table's dimension.** The provider adds no diameter for a feature a fit of
  the request names (`general.py`). The core refuses the sheet before dispatch, `drawing.unsupported`, when a fit
  interface names a `size = "general"` feature that no size dimension of the table gives (`_general_on_fit` in
  `sheet_stage.py`). A broken `interfaces.toml` holds back such a sheet as it holds back one with a size dimension
  (`_sized`). The core checks a fit and reconciles its painted limits on the table's own dimensions only.
- **A leader ends on its feature's own rim** (`with_rims` and `rim_seen` in `detail_draw.py`). The ray through the
  rim's opening must be clear, by a ray from the rim edge itself, so a nearer annulus of any width over it blocks it
  (review r2). A face the rim bounds must also be seen beside it: the point on it next to
  the rim faces the viewer, and its ray toward the viewer meets no material. A nearer coaxial bore of the same
  diameter leaves the rear bore's opening clear but hides its rim, so the rear bore's leader is
  `drawing.layout_unplaced` (review r1).
- **Everything else keeps its refusal** (`intent.py`), now worded `feature <id>: size general: no [drawing]
  dimension gives its size, and it is no whole bore or shaft whose diameter the sheet adds, so the sheet can't
  paint it`. That covers a plane, a round, a chamfer, a taper, a slot, an engraving, flutes, a partial cylinder, a
  feature of several axes, and one whose added id the table already uses.

## Acceptance

Synthetic cases are in `providers/kernel/tests/kernel/test_drawing_general.py` (G), on small build123d parts. Lamp
cases are in `providers/kernel/tests/kernel/test_drawing_frame.py` (F), on the committed LMP-0001 and LMP-0004 STEPs.

| Item | Test | On origin/main |
|---|---|---|
| A general size on a whole bore that no dimension sizes is drawn as its diameter | G `test_a_general_size_on_a_whole_bore_no_dimension_sizes_is_drawn_as_its_diameter` | refused |
| The added diameter is reconciled as the table's own | G `test_the_added_diameter_is_reconciled_as_the_tables_own_are` | refused |
| A feature that a table dimension sizes gets no second diameter | G `test_a_feature_a_table_dimension_already_sizes_gets_no_second_diameter` | passes: a guard, main adds none |
| A cylinder of less than a turn, a plane and a taken id are refused | G `test_a_general_size_on_a_cylinder_of_less_than_a_turn_is_refused`, `test_a_general_size_on_a_plane_is_refused`, `test_a_general_size_whose_added_id_the_table_already_uses_is_refused`; `test_drawing.py` `test_a_general_size_that_no_dimension_gives_is_refused_by_its_size` | old wording |
| The lamp's whole bores and shafts draw their diameters on the real parts | F `test_the_general_sizes_of_the_lamp_s_whole_bores_and_shafts_are_drawn_as_their_diameters` (LMP-0001: ⌀28, ⌀14; LMP-0004: ⌀10, ⌀25) | refused |
| The verbatim blocks are refused only for what is left, by feature id | F `test_the_reference_blocks_are_refused_only_for_what_the_layer_still_lacks` | 15 and 22 general sizes |
| A bore whose wall a cut opens gets no diameter | G `test_a_general_size_on_a_bore_whose_wall_a_cut_opens_is_refused` | fails: a diameter is added |
| A leader doesn't end on a nearer coaxial bore's rim | G `test_a_diameter_on_a_bore_whose_rim_a_nearer_bore_hides_is_unplaced` | fails: the sheet passes |
| A general size a fit names gets no diameter in the provider | G `test_a_general_size_a_fit_names_gets_no_diameter` | fails: a diameter is added |
| A general size a fit names, with no dimension, plans no sheet | `packages/benchhand-core/tests/kernel/test_build_sheets.py` `test_a_general_size_a_fit_names_and_no_dimension_gives_plans_no_sheet` (clearance only, stated limits); `test_an_invalid_pinned_interfaces_file_holds_back_a_sheet_of_general_sizes_only` | fails: BRK-0001 is drawn |
| Both reference sheets draw with no `drawing.unsupported`; `lamp-fdm-sheets` passes from installed wheels | **not done** (Known gaps) | |

## Verified against copies of the real records

The committed STEPs and `features.json` of LMP-0001 and LMP-0004 are part one's builds of `lamp-fdm` by the real
kernel-cadquery provider. Their reference blocks, without `manufacturing`, went through `compose` in the
kernel-build123d environment:

- **Verbatim.** LMP-0001 gets 15 `drawing.unsupported` findings, not 19, and LMP-0004 gets 26, not 28. The sheet now
  adds the diameters of LMP-0001's boss, cavity inner wall, clip pocket and rim, and of LMP-0004's seat counterbore
  and socket boss. 11 and 20 general sizes are left. LMP-0004's cable run was sized in the first round from its
  angular parameter, but another feature cuts into its wall at one end: its trims leave half a turn there, so it is
  refused now.
- **The verbatim blocks with the refused fields taken out.** These are the general sizes the sheet can't size, the
  axis and clocking datums (named by their features), the note's reference, the profiles and the interface sizes.
  With them gone, LMP-0001 is refused next for its `perpendicularity` frame. LMP-0004 is refused while its cap and
  its two profile surfaces are resolved.
- **Trimmed** (the F tables `BASE_PLATE` and `HEAD`, with two general sizes each): both sheets compose and pass every
  check, on A2 at 1:1.

## Decisions the design leaves open

- **Which dimension a general size gets.** Only a whole bore's or shaft's diameter, as its geometry fixes it. A
  plane has no size of its own, and a round, a chamfer, a slot or a partial cylinder would need a dimension kind
  chosen for it. Those stay refused rather than guessed.
- **A half bore split along its seam** is less than a turn per face, so it isn't sized here, though the two halves
  together go round. LMP-0004's seat is two faces of a full turn each, one after the other.
- **An interface size gets no added diameter.** The core credits each fit to the table dimension that carries it
  (`sheet_stage._painted_fits`). A diameter that the kernel added would carry a fit that the core never checks.

## Known gaps

The reference blocks still draw `drawing.unsupported` for:

- **11 and 20 general sizes** that aren't one whole axis: LMP-0001's chamfers, rounds, cavity flanks, boss top, mount
  slots, counterbores, foot recesses and engraving; LMP-0004's planes, rounds, chamfers, the split neck and cap, the
  cable run whose wall another feature cuts into, the half-round knuckle and the flutes.
- **Interface sizes** on both seats and the insert hole, which need the fixture's fits and a diameter in the table.
- **Axis and clocking datums**, **profiles**, **a note's reference**, the **`perpendicularity`, `coaxiality` and
  `profile_surface` frames**, and **LMP-0004's cap, split by a groove**.
- **Placement.** Once the intent stage passes, LMP-0001's boss and rim have no view that
  sees their own rim (a chamfer, a round or the material covers it), so their added diameters would be
  `drawing.layout_unplaced`. A diameter across the outline in a view square to the axis, or in a section, isn't drawn
  yet.

So `lamp-fdm-sheets` isn't built, and the `lamp-*` `MAPPING.md` files still point at it.
