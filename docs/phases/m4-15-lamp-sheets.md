<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15: auto scale, the open texture and fit text (the lamp's sheets, in part)

Bead bhn-hdcaj.15. Design-v8.7 §10 (Part sheets, Auto scale, open texture and fit text [O24]), §2 (Interfaces,
Expected set) and §14 (M4.15); C-10 and C-20. This bead gives the drawing layer and the build what the lamp's sheets
need from O24. The `lamp-fdm-sheets` fixture isn't built: the reference's drawing blocks ask for more than O24 lists
(Known gaps). So the bead is in part done.

## What landed

- **Contracts.**
  - `project/interfaces` 0.2.0: `ProjectFitSide` gains an optional `source`. It is known text of at most 1,000
    characters, or `{ status = "unknown", reason }` [C-10]. An omitted source reads as unknown.
  - `provider/protocol` 2.27.0: `KernelDrawSheetInput` gains an optional `fits`, at most 1,000 `KernelSheetFit`
    entries. Each one names a `feature`, its `interface`, and either the ISO 286 `class` of this part's side, or the
    side's `size_mm`, `lower_mm` and `upper_mm`, with `unconfirmed` when their source isn't known.
- **Auto scale** (`providers/kernel/.../drawing/compose.py`). `scale = "auto"` tries ISO 5455's scales from 5:1 down
  to 1:10 on the first listed size, then on the next size. It keeps the first layout that the sheet holds. A scale
  at which one view's box alone can't fit the drawing area is skipped before any view is drawn. A scale at which an
  annotation can't be placed (`drawing.layout_unplaced`) counts as one the layout doesn't fit. When no scale fits,
  the sheet is `drawing.sheet_too_small`, and the message names the range and the first unplaced annotation. A view
  that states its own scale on an auto sheet is `drawing.unsupported`. A stated scale still takes the smallest size
  that holds it.
- **The open texture** (`annotations.py`, `compose.py`, `checks.py`). An `open` general surface texture draws the
  general note "Surface texture: not specified" in place of a texture symbol. The reconciliation refuses a sheet
  that doesn't paint the note (`drawing.characteristic_missing`).
- **Fit text** (`drawing/fits.py`). A `diameter`, `width`, `thickness`, `length` or `plane_separation` on a feature
  that one of the request's fits names is followed by the fit:
  - a class, as `⌀6 H7`;
  - stated limits, as `⌀7.77 ±0.04` or `⌀6 +0.1/0`, with "unconfirmed" beside limits whose source isn't known.

  No ISO 286 limit value is drawn beside a class.
  - A fit on a `radius` is `drawing.unsupported`, and so are two fits of other text on one dimension.
  - Stated limits whose size doesn't read as the measured size to the sheet's three drawn decimals are
    `drawing.fit_mismatch`.
  - Limits whose lower deviation is above the upper are `drawing.tolerance_invalid`.

  `size = "interface"` is drawn only on a feature that a fit names and a size dimension measures.
- **What the build sends** (`benchhand_core/checks/fits.py`, `kernel/sheet_stage.py`). Each end of a `fit` interface
  on the part says what its side is drawn to:
  - The designation gives the class of the side, and the fit's `hole` end says which side is the hole. So
    `6 H7/g6` gives `H7` to the bracket's hole whichever of `a` and `b` it is [C-20]. A single class, such as `6 g6`,
    states only the side its case names.
  - Without a class, the side's stated `limits` are drawn, with their source.
  - A side with neither still plans no sheet, `drawing.unsupported`, as in M4.12. So does an end whose occurrence
    resolves to no part, now even when its fit states something, since whose side it states isn't known.
- **The results.**
  - A sheet painted from a table with an `open` texture is published, as a passed sheet is. Its `drawing.sheet` reads
    `unknown` with `drawing.texture_open`, and the message and report name the record's reason.
  - Every painted sheet's report names its `scale` and `scale_chosen_by` (`auto` or `table`).
  - `drawing.limit_source` is expanded per stated limit a sheet draws, on `<PN>/<IF-nnn>`
    (`checks/expected.py`, which now reads the record's interfaces):
    - `pass` with the source;
    - `unknown` with `drawing.limit_unconfirmed` and the reason when the source isn't known;
    - `unknown` with `check.not_run` when no sheet was painted.

    A listed `drawing.limit_source` with no drawn limit is declared not applicable to the project, with
    `drawing.no_stated_limit`.
  - A sheet whose credit the measurement or the late recheck withdraws withdraws its limits' credit too
    (`build.output_changed`). This now holds for a published `drawing.texture_open` sheet as well as a passed one.
- **The reply.** The returned sheet must paint each fit it was sent after a size of its feature: the class, or
  "unconfirmed" for unconfirmed limits. Each fitted size paints one value, its size followed by the fit and nothing
  else. Else the reply is `kernel.reply_invalid` and the sheet fails, so a provider that drew no fit is never credited with one. M4.12's designation case now has its
  stand-in kernel paint the class.
- **Fixture.** `bracket-sheet/flow.toml` lists `drawing.limit_source` in `[build]`.
- **Codes.** `drawing.texture_open` and `drawing.limit_unconfirmed` are the core's. `drawing.fit_mismatch` and
  `drawing.no_stated_limit` are new and unemitted by the core.

## Acceptance

Kernel cases are in `providers/kernel/tests/kernel/test_drawing.py` (K). They are drawn by the real kernel-build123d
over the protocol, or composed in process on the same STEP. Core cases are in
`packages/benchhand-core/tests/kernel/test_build_sheet_fits.py` (C).

Fail on old: all ten C cases of the first commit (04642c21a: eight tests, one of three cases) fail on origin/main 616728818, run in a scratch worktree with the new module and
`bracket-sheet/flow.toml`. The K module doesn't import on main, since `compose.Asked` doesn't exist there. Main's own
K cases assert that `scale = "auto"`, an `open` texture and `size = "interface"` are refused, and its schema refuses
`fits`, so each new K case fails on main too. The C module passed three runs in random order.

| Acceptance | Test |
|---|---|
| `6 H7/g6` on `bracket-sheet-fit`: BRK-0001's ⌀6 reads `⌀6 H7`, and no limit values are drawn | C `test_a_designation_sends_the_hole_its_own_class_and_no_limit_values`, K `test_a_size_on_a_fitted_feature_is_followed_by_its_fit[class]` |
| `bracket-sheet-fit` with only `clearance_mm` still gives `drawing.unsupported` | `test_build_sheets.py::test_a_size_on_a_fit_that_states_only_its_clearance_plans_no_sheet_and_needs_a_waiver` (M4.12's, passing on the branch) |
| With sizes limited to A4, `auto` takes each smaller scale before `drawing.sheet_too_small` | K `test_on_a4_alone_auto_takes_each_smaller_scale_before_it_is_too_small`, `test_auto_is_too_small_when_no_scale_it_tries_fits` |
| `auto` takes the largest scale, and tries the first listed size first | K `test_auto_takes_the_largest_iso_5455_scale_its_size_holds`, `test_auto_tries_every_scale_on_the_first_listed_size_before_the_next` |
| The report names the scale `auto` chose | C `test_an_auto_scale_s_report_names_the_scale_and_that_auto_chose_it` |
| The texture note, and `drawing.sheet` `unknown` with `drawing.texture_open` naming the record's reason, with the sheet shipped | K `test_an_open_texture_draws_the_general_note_in_place_of_a_texture`, `test_a_sheet_that_drops_the_open_texture_note_is_refused`; C `test_an_open_texture_publishes_the_sheet_and_reads_unknown_naming_the_record_s_reason` |
| Unconfirmed limit: "unconfirmed" on the sheet, `drawing.limit_source` `unknown` with `drawing.limit_unconfirmed` | K `test_a_size_on_a_fitted_feature_is_followed_by_its_fit[unconfirmed]`; C `test_stated_limits_are_sent_with_their_source_and_each_gets_its_limit_source_result` (3 cases), `test_a_refused_sheet_leaves_its_limits_not_run` |
| `release.prepare` lists `drawing.texture_open` and `drawing.limit_unconfirmed` apart, and the waived release ships both sheets | C `test_release_prepare_lists_the_open_texture_and_the_unconfirmed_limit_apart_and_the_waived_release_ships_both_sheets` (the approved payload, since the zip is M4.6's) |
| Ends swapped: the H7 stays on the hole | C `test_swapping_the_ends_keeps_the_h7_on_the_hole` |
| A sheet that doesn't paint the fit it was sent is never credited | C `test_a_sheet_that_doesn_t_paint_the_fit_it_was_sent_is_never_credited` (2 cases) |
| A fit the sheet can't draw as stated refuses it; a dropped fit is caught | K `test_a_fit_the_sheet_can_t_draw_as_stated_refuses_it` (4 cases), `test_a_sheet_that_drops_a_fit_from_its_painted_value_is_refused`, `test_a_feature_of_interface_size_is_drawn_with_its_fit`; C `test_a_designation_that_states_only_the_shaft_s_class_holds_back_the_hole_s_sheet` |
| An attached `lamp-fdm-sheets` build holds `drawings/LMP-0001.pdf` and `drawings/LMP-0004.pdf` with `section_profile` and `section_mid` | **not done** (Known gaps) |

### Review round 1

The r1 review found three ways to credit a fit the sheet doesn't state. Each case below fails on 427e9720, run in a
scratch worktree with the new test modules. The new C cases passed three runs, and the K fit cases did too.

| Finding | Fix | Test |
|---|---|---|
| A reply passed with any text after the size, or one matching value among others, and a fitted radius was skipped | The core reads one painted value per fitted size, and that value must be the stated size and deviations, or a size and the class alone. A sheet for a fit on a radius is `kernel.reply_invalid`. `drawing.limit_source` is credited from the value the checked sheet paints | C `test_a_sheet_that_paints_any_other_fit_than_the_one_it_was_sent_is_never_credited` (6 cases), `test_a_sheet_drawn_for_a_fit_on_a_radius_is_never_credited` |
| `H99/g6` drew `⌀6 H99`, and `8 H7/g6` drew `⌀6 H7` | The core and `KernelSheetFit.class` admit only the classes the ISO 286 data covers: H, and the shafts c, d, f, g, h, js, k, m, n, p and s, of grades 6 to 11. The designation's nominal size goes with its class as `size_mm`, and the kernel refuses a size it doesn't draw as that one | C `test_a_designation_of_no_supported_iso_286_class_holds_back_the_sheet` (5 cases), the `size_mm` in `test_a_designation_sends_the_hole_its_own_class_and_no_limit_values`; K `test_a_fit_past_its_contract_is_refused_before_any_sheet_is_drawn` (5 cases), `test_a_fit_the_sheet_can_t_draw_as_stated_refuses_it[class-off-its-nominal]`, `test_a_size_on_a_fitted_feature_is_followed_by_its_fit[class-at-its-nominal]` |
| `6.0004 ±0.0001` drew `⌀6 ±0.0001` | A fit's size must read as the size the sheet draws, to its three decimals, else `drawing.fit_mismatch` | K `test_a_fit_the_sheet_can_t_draw_as_stated_refuses_it[nominal-off-by-less-than-a-drawn-digit]` |
| A class with limit deviations or `unconfirmed` validated (P2) | The class branch of `KernelSheetFit` forbids `lower_mm`, `upper_mm` and `unconfirmed` | K `test_a_fit_past_its_contract_is_refused_before_any_sheet_is_drawn[class-with-limits]`, `[class-unconfirmed]` |

The review's other two P2s are still open: auto scale's corner shortcut for a diagonal view, and the core's check of
the open texture note.

### Review round 2

Each case below fails on 3f002689.

| Finding | Fix | Test |
|---|---|---|
| Two occurrences of one part are the ends of one interface, and the later dimension's painted text was credited to the earlier end's limits | The checked sheet's painted values are keyed by `(interface, feature)`, so each end's `drawing.limit_source` cites its own callout | C `test_each_end_of_a_fit_on_one_part_is_credited_from_its_own_painted_text` |
| `6.0000000000000001 H7/g6` became `size_mm: 6.0` and passed as `⌀6 H7` | A designation's nominal that the wire's number doesn't hold exactly (`Decimal(repr(float))`) gives the side no class, so the sheet is `drawing.unsupported`. `6 H7/g6` still passes | C `test_a_designation_of_no_supported_iso_286_class_holds_back_the_sheet[6.0000000000000001 H7/g6]` |
| Two fitted sizes under one dimension id shared one painted callout | A request with a dimension id carrying a fit twice is `kernel.reply_invalid` | C `test_two_fitted_sizes_of_one_dimension_id_never_share_one_painted_callout` |

## Verified against copies of the real records

- **The lamp's own parts.** LMP-0001 and LMP-0004 of `lamp-fdm` were built in the kernel-cadquery environment to
  STEP and `features.json`. Every feature id of the reference drawing blocks
  (`reference/examples/lamp-arm/hw/parts/LMP-000{1,4}/part.yaml`) is in them. The blocks, without `manufacturing`,
  went through the branch's `compose` in the kernel-build123d environment:
  - Verbatim, both were refused with `drawing.unsupported`: `coordinate_frame`.
  - Without `coordinate_frame`, LMP-0001 got 20 `drawing.unsupported` findings and LMP-0004 got 33. 15 and 22 of them
    are `size = "general"` on a feature that no dimension of the block sizes. The rest are views `along_axis`,
    `toward` and `opposite`, datums of role `axis` and `clocking_feature`, a note's `reference`, and
    `profile = "controlled_model"`.
  - A trimmed LMP-0004 table kept the section through `cap`, `scale = "auto"`, the `open` texture, and the seat and
    insert diameters with IF-003's `7.77 ±0.04` and IF-005's unconfirmed `11.95 ±0.05`. Its resolver refused
    `seat` and `cap` (two cylinder faces each) and `insert_hole` (a plane and a cylinder).
- **The bracket, through the real provider.** The K cases draw BRK-0001 of `bracket-sheet` through kernel-build123d
  over the protocol. With `scale = "auto"` it is painted on A3 at 2:1. On A4 alone, it is refused after every scale
  down to 1:10, as 1:1 leaves `base_thickness` unplaced. The `open` texture paints its note. Each fit's text is
  painted on the hole's diameter.
- **The release.** In process, a `bracket-sheet-fit` copy with an open texture on BRK-0001 and IF-001's limits of
  unknown source was built and attached. `release.prepare` listed `drawing.sheet` on BRK-0001 and
  `drawing.limit_source` on `BRK-0001/IF-001` apart, and `release.approve` with both waived stored a payload that
  holds both sheets.

## Decisions the design leaves open

- **A limit's source** is a union in `interfaces.toml`: text, or `{ status = "unknown", reason }`. An omitted source
  is unknown, so no limit reads as confirmed without a stated source.
- **Which side a single class states.** ISO 286's case: a capital is a hole's, lower case a shaft's.
- **A class and limits on one side.** The class is drawn and the limits aren't, as no limit value goes beside a class.
  So no `drawing.limit_source` is expected for them.
- **Auto's order.** Sizes as listed, not by area, as §10 words it: every scale on the first size, then the next.
- **An unresolved end with a stated fit** holds back the sheet (`drawing.unsupported`). M4.12 drew that sheet without the fit, but
  the fit text it would carry might be another part's.
- **The designation's nominal size** isn't checked against the measured size. Stated limits' size is checked.

## Departures

- **`lamp-fdm-sheets` isn't built**, so the bead is in part done. See Known gaps.
- **"The waived release's zip holds both sheets"** is shown on the approved payload, not a zip. Composing the zip is
  M4.6's, which isn't on main.
- **`compose` and `draw_sheet`** take one `Asked` value, the table, the defaults and the fits, so they keep within the
  argument limit. The two test helpers that call `compose` changed to match.

## Known gaps

- **`lamp-fdm-sheets`.** The reference blocks need more than O24's list of sections, details, auto scale, open
  texture and fit text. Each item below draws `drawing.unsupported` on main and on this branch:
  - `coordinate_frame`, and a principal view along z: LMP-0001's `plan` is the disc's only face-on view;
  - views `along_axis`, `toward` and `opposite`;
  - datums of role `axis` and `clocking_feature`;
  - a dimension for each `size = "general"` feature the block leaves undimensioned, which the reference's generator
    made itself;
  - `profile = "controlled_model"`, a note's `reference`, and the frames `perpendicularity`, `coaxiality` and
    `profile_surface`;
  - a stated dimension tolerance;
  - an axis feature held by more than one cylinder face, or by a bore with its floor, as the lamp's `seat`, `cap`
    and `insert_hole` are.

  This is a layer bead's work, about the size of M4.11, before the fixture can carry the blocks. The lead files it.
  The `lamp-*` `MAPPING.md` files still point M4.15 at the fixture.
- **The zip** (M4.6) and the recipient run (M5.6) aren't run.
- **The report** still doesn't render the drawing results (M4.12's gap). They are in `checks.json`.
- **No installed-host run.** The real kernel ran through the kernel suites' provider driver. The core ran in process,
  with M4.12's stand-in kernel answer.
