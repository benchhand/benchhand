<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch A: interface sizes on the lamp's sheets

Bead bhn-hdcaj.36, batch A of the plan for the rest of the lamp's reference sheets. The lead's D2 reverses part two's
"an interface size gets no added diameter" (`docs/phases/m4-15b2-lamp-sheets.md`, Decisions). The bead stays in part
done: other batches still refuse both reference sheets.

## What landed

The change touches `general.py` and `intent.py` under `providers/kernel/src/benchhand_kernel/drawing/`, the core's
`kernel/sheet_stage.py`, `checks/fits.py` and `checks/expected.py`, and the contract `provider/protocol` 2.30.0.

- **A diameter for a fitted size** (`general.py`). A feature with `size = "interface"` or `size = "general"` may be
  named by a fit of the request, with no size dimension of the table giving its size. It now gets its diameter,
  `<feature>_diameter`, when its cylinder faces' trims prove it a whole bore or shaft (`resolve_whole_axes`, #1498).
  The fit follows that diameter as it follows a table dimension (`annotations._fitted`). So the drawn size must read
  as the fit's `size_mm`, or the sheet is `drawing.fit_mismatch`, and limits whose source isn't known read
  "unconfirmed". An interface size that no fit names still gets no diameter.
- **Any other such feature is refused by its size** (`intent.py`). A half cylinder, a wall a cut opens, a plane, or
  a feature whose added id the table takes reads `feature <id>: size interface: no [drawing] dimension gives its
  size, and it is no whole bore or shaft whose diameter the sheet adds, so the sheet can't paint it`. That is
  `drawing.unsupported`, never a pass.
- **The core checks and credits the fit on the added id** (`sheet_stage._painted_fits`, `_added_requests`). For each
  fitted feature that no size dimension sizes, the reply must paint one value under `<feature>_diameter`, the size
  followed by the request's fit and nothing else. A sheet that paints no fit there, paints limits without
  "unconfirmed" when their source isn't known, or paints nothing under that id is `kernel.reply_invalid`. A kernel
  that can't prove the whole wall refuses the sheet itself, so the core reads it as `unknown`, waivable (M6.4c).
- **The limits' source** (`fits.fitted_sizes`, `added_diameters`). The plan and the expected set both count a fit
  on the added diameter as drawn. So `drawing.limit_source` on `<PN>/<IF-nnn>` reads `pass` with a known source, and
  `unknown` with `drawing.limit_unconfirmed` and the record's reason otherwise, as M4.15 says for a table dimension.
- **What the plan still refuses** (`_fit_on_unsized`). A fit that states nothing for
  this part's side, only a clearance for instance, plans no sheet and reads `drawing.unsupported`, as it does for a
  table dimension. So does a table that takes the added id for another dimension, since the fit would have no
  callout of its own. A broken `interfaces.toml` now holds back a sheet whose interface sizes no dimension gives, as
  it holds back one of general sizes (`_sized`).
- **The contract** (ADR-0017). `provider/protocol` 2.30.0 states the provider's new rule on
  `KernelDrawSheetInput.fits`. No shape changes, and a request 2.29.0 accepted still validates.
- **What is negotiated** (fix 2, PR #1527 review r1, P0). The wire protocol stays 1, so the protocol feature
  `fit-diameter` carries the change (`docs/contract/provider-protocol.md`, sections 3 and 9). The 2.30.0 host offers it
  (`negotiation.HOST_FEATURES`), and kernel-build123d lists it as optional. The provider adds a fitted feature's
  diameter only when the host offered it (`Asked.fit_diameters`, from `ctx.features`). For a 2.29.0 host, which checks
  no fit on an added diameter and expects no `drawing.limit_source` for it, the provider keeps 2.29.0's refusal:
  `feature <id>: size <size>: ... the host doesn't offer fit-diameter`, `drawing.unsupported`.
- **The added diameter is bound to its feature** (fix 1, P0). The core keeps the reply's annotation model
  (`KernelSheet.annotations`). It credits a fit on `<feature>_diameter` only when that model has exactly one
  `diameter` whose `features` are `[feature]`, it is the one entry with the added id, and its text is the painted
  value (`sheet_stage._added_unbound`). Otherwise the reply is `kernel.reply_invalid`, no PDF is written, and
  `drawing.limit_source` reads `unknown`.

## Acceptance

`G` is `providers/kernel/tests/kernel/test_drawing_general.py`, `F` is `test_drawing_frame.py` beside it, and `S`
and `SF` are `packages/benchhand-core/tests/kernel/test_build_sheets.py` and `test_build_sheet_fits.py`.

| Item | Test | On origin/main |
|---|---|---|
| A fitted size on a whole bore that no dimension gives is drawn as its diameter, with its limits, unconfirmed limits or class | G `test_a_fitted_size_no_dimension_gives_on_a_whole_bore_is_drawn_as_its_diameter_with_its_fit` | refused |
| A fit whose size isn't the added diameter's is refused | G `test_a_fit_whose_size_isn_t_the_added_diameter_s_is_refused` | `drawing.unsupported`, not `drawing.fit_mismatch` |
| A fitted interface size on a half cylinder or a wall a cut opens is refused by its size | G `test_a_fitted_interface_size_on_no_whole_bore_or_shaft_is_refused` | old wording |
| With their fits, the reference blocks are refused for no interface size except LMP-0004's seat | F `test_the_reference_blocks_with_their_fits_are_refused_for_no_interface_size_but_the_head_s_two_face_seat` | both seats and the insert hole refused |
| LMP-0004's insert hole draws `⌀11.95 ±0.05 unconfirmed` on the real part | F `test_the_head_s_fitted_insert_hole_is_drawn_as_its_diameter_with_its_unconfirmed_limits` | refused |
| LMP-0001's seat gets `seat_diameter` with `±0.04`, and the sheet is refused by its placement | F `test_the_base_plate_s_fitted_seat_gets_its_diameter_with_its_fit` | refused by its size |
| The core credits the fit on the added diameter and gives its limits' source | SF `test_a_fit_on_a_size_no_dimension_gives_is_checked_and_credited_on_the_diameter_the_kernel_adds` | plans no sheet |
| A sheet that doesn't paint the fit on the added diameter is never credited | SF `test_a_sheet_that_doesn_t_paint_the_fit_on_the_diameter_the_kernel_adds_is_never_credited` | plans no sheet |
| A table that takes the added id plans no sheet | SF `test_a_fit_on_a_size_no_dimension_gives_whose_added_id_the_table_takes_plans_no_sheet` | plans no sheet, with part two's message |
| An added diameter whose annotation model measures another bore, or holds none, is never credited | SF `test_a_fit_painted_on_an_added_diameter_of_another_feature_is_never_credited` | credited (review r1 P0) |
| A 2.29.0 host's features get the old refusal, a host offering `fit-diameter` the diameter | `providers/kernel/tests/kernel/test_drawing.py` `test_a_fitted_whole_bore_no_dimension_sizes_gets_its_diameter_only_for_a_host_that_negotiated_it` | drawn for the 2.29.0 host (review r1 P0) |
| A fit that states nothing for the side plans no sheet, for an interface size too | S `test_a_size_no_dimension_gives_whose_fit_states_nothing_for_its_side_plans_no_sheet` | other message; the interface size is drawn |
| A broken `interfaces.toml` holds back a sheet of interface sizes no dimension gives | S `test_an_invalid_pinned_interfaces_file_holds_back_a_sheet_of_unsized_features_only` | the interface case is drawn |

Part two's `test_a_general_size_a_fit_names_gets_no_diameter` (G) and the `stated_limits` case of
`test_a_general_size_a_fit_names_and_no_dimension_gives_plans_no_sheet` (S) guarded the rule D2 reverses. The first
is replaced by the fitted-size test above, and the second by the SF credit test.

## Verified against copies of the real records

The committed STEPs and `features.json` of LMP-0001 and LMP-0004 (`providers/kernel/tests/fixtures/lamp-fdm-cq/`)
are part one's builds of `lamp-fdm` by the real kernel-cadquery provider. Their reference blocks, without
`manufacturing`, went through `compose` and `check_sheet` in the kernel-build123d environment built from this branch.
The probe is a copy of the plan's `probe_lamp_sheets.py`, `probe_lamp_sheets-A.py`, given the fits `lamp/interfaces.yaml` states: IF-001 and IF-003 at
7.77 ±0.04 on the seats, and IF-005 at 11.95 ±0.05 on the insert hole, whose source isn't known. No diameter is added
to the blocks by hand, as the plan's run did. It and its rows, `probe-evidence-A.jsonl`, are beside the plan.

- **Verbatim, without fits.** As on main: LMP-0001 has 14 `drawing.unsupported` findings and LMP-0004 has 24, with
  each interface size refused for having no fit.
- **Verbatim, with the fits.** LMP-0001 has 13: its seat is no longer refused. LMP-0004 has 23: the insert hole is no
  longer refused, and the seat is refused by its size, as its wall isn't proven whole (Known gaps).
- **The strip ladder, with the fits.** Each step drops the item the first refusal names, and the probe now drops a
  feature's size intent when the diameter added for it is unplaced. LMP-0004 draws clean on A2 at 1:2 after 37 steps
  with `insert_hole` still `size = "interface"`, so its `⌀11.95 ±0.05 unconfirmed` is placed and checked. LMP-0001
  reaches `seat_diameter: no placement on its views passes the overlap lint` at every scale from 5:1 to 1:10 at step
  21, and draws clean on A2 at 1:1 once the seat's intent is dropped.

## Decisions the design leaves open

- **Which fitted features get a diameter.** Both `size = "interface"` and `size = "general"`. The core credits a fit
  on the added id for either, so a fit on a general size no dimension gives is drawn as on an interface size.
- **The contract version.** The change alters what the provider draws and keeps every shape. It takes the minor
  2.30.0, as the lead set for this batch. The minor names the change; the feature `fit-diameter` negotiates it.

## Known gaps

- **LMP-0004's seat** is two cylinder faces, each a full turn, joined at a circle at y = 0 (y −3.1 to 0 and 0 to 2.5).
  `resolve._whole_wall` accepts only arcs at the axis's two ends and seams along its whole length, so it doesn't
  prove that wall whole, and the seat stays refused by its size. The fix belongs in `resolve.py`, which batch E's
  pull request (#1522) rewrites, so it waits for E or batch B.
- **LMP-0001's seat diameter isn't placed.** With its fit, `⌀7.77 ±0.04` finds no place on the trimmed base plate's
  views at 1:1 or 2:1, and neither does the table's own seat diameter with that fit at 1:1. In the full block no
  scale from 5:1 to 1:10 places it. The seat's rim is hidden by its chamfer and the boss, so this is batch F's (plan
  row 18).
- **The other lamp items** keep their refusals: the general sizes on no whole axis, the datums, frames, profiles and
  the note's reference (plan batches B to J).
