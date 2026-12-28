<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.4a: a fillet's radius, a count over equal radii and an off-axis arc's centre

Bead bhn-bn3w.9.11. It rewrites bhn-66b9 and takes in bhn-3qcx; the lead closes or moves those. The design text
(design-v8.8 §M6.4) wasn't on the build host, so the contract follows the bead's own wording. Where the bead leaves a
choice open, this slice takes the smaller one and says so under Known gaps.

## What landed

- **Contracts** (ADR-0017).
  - `record/drawing` 2.1.0. `dimension_request` gains two optional members for a radius:
    - `count`, a boolean. When true, the radius states the equal radii of the two or more features it lists once,
      with their number, as `2x R3`.
    - `centre`, two distinct datum labels. The arc's centre is located by one coordinate from each datum's plane.
  - `drawing/annotations` 0.2.0 lets `AnnotationDimension.features` list up to 1,024 features, where 0.1.0 allowed
    two. That is the most a part's `features.json` entry holds.
  - No `provider/protocol` change: it refers to `drawing/annotations` by `$ref`.
- **A fillet's radius on a leader.** A concave round, such as the inner bend, is drawn as before: its radius on a
  leader that ends on the arc. No dimension locates its centre and no centre line marks it, because its tangent
  faces fix it.
- **The count** (`annotations.py`, `intent.py`). Each listed round is measured on the STEP. The count holds when
  each reads the same to the sheet's three drawn decimals. Otherwise the sheet is refused with the new kernel code
  `drawing.count_unequal`, which names each feature's radius. Two listed ids whose witnesses resolve to one face of
  the STEP are `drawing.unsupported`: the count would state one round twice. The leader ends on the first listed feature. `count`
  on anything but a radius of two or more features is `drawing.unsupported`, as is a radius of two features without
  `count`.
- **The centre** (`annotations.py`, `layout.py`, `checks.py`, `extension.py`).
  - A radius with `centre` adds two `axis_distance` dimensions, `<id>_centre_<label>`, each from its datum's plane
    to the arc's axis.
  - Each datum's plane must be parallel to the arc's axis, and the two planes must cross. Parallel planes, a centre
    on a datum's plane, or `centre` on anything but a radius of one round are refused with `drawing.unsupported`. An
    undeclared label is refused with `drawing.tolerance_invalid`, as it is in a frame.
  - A coordinate id that another dimension has, or one longer than 64 characters, is `drawing.unsupported`.
  - The arc gets centre lines, as a feature of size does.
  - An extension line from the centre of an arc, which the view draws as an arc and not a full circle, continues
    the arc's painted centre line, starting 1 mm past its circle, in a view that sees the arc's own rim (`View.rims`,
    found by rays on the part). The circle the arc lies on isn't evidence: a ray from the centre may miss the arc,
    as A's horizontal one does on the groove. Before, an arc's centre could only be located where its whole circle
    was drawn.
  - A coordinate of an arc's centre is held to that rule always, even where the view draws a full circle on the
    arc's circle: that circle may be another feature's, as a coaxial hole's is. Only an ordinary `axis_distance`
    still leaves an axis at its full circle. The arc's rim counts only where the view draws it: a visible edge runs
    along the circle under a leader angle that `View.rims` tags, and `with_rims` tags an angle only where the
    arc's own STEP face (`AxisFeature.face`) is, not any face of the part. A feature whose face is unknown has no
    rim. Where its attachment isn't shown, the line is `extension.detached`.
- **Reconciliation [C-21].** Each requested dimension is reconciled: every `[drawing]` dimension, and each coordinate
  of a located centre. A count's painted value must read its number of features, so `R3` painted for `2x R3` is
  `drawing.characteristic_missing`. The centre lines of a located arc are held stroke for stroke.
- **`tests/fixtures/bracket-sheet-fillets`.** `bracket-sheet`'s L-bracket with an R3 inner bend (R5 outer), a notch
  in the base's end whose two inner corners are filleted R3, and an R2 groove across the base's top, its centre 1 mm
  above the face. BRK-0001 is build123d. BRK-0002 is the same solid in CadQuery, and its build is committed under
  `providers/kernel/tests/fixtures/bracket-sheet-fillets-cq/`. `test_drawing_cadquery.py` now holds both committed
  CadQuery builds to a fresh build.

## Verification

The tests ran through `draw_sheet` on the real kernel-build123d provider, on a STEP that the real provider built
from the fixture. BRK-0002 was drawn from the AP242 that kernel-cadquery wrote.

| Acceptance | Test (`providers/kernel/tests/kernel/test_drawing_fillets.py`) | On origin/main |
|---|---|---|
| BRK-0001 reads `R3` on its inner fillet, with no axis location | `test_the_inner_fillet_reads_r3_on_its_leader_with_no_axis_location` | fails: the table's `count` and `centre` are refused by the schema |
| `2x R3` on two equal fillets | `test_two_equal_fillets_read_2x_r3_on_one_leader` | fails, the same |
| a count over 3 and 3.2 is `drawing.count_unequal` | `test_a_count_over_radii_of_3_and_3_2_is_refused_with_count_unequal` | fails, the same |
| an off-axis arc's centre has two coordinates from A and B | `test_the_off_axis_arcs_centre_carries_two_coordinates_from_datums_a_and_b` | fails, the same |
| deleting either fillet's dimension is `drawing.characteristic_missing` | `test_deleting_a_fillets_dimension_from_the_painted_list_is_characteristic_missing`, `test_a_count_painted_without_its_number_is_characteristic_missing` | error, the same |
| BRK-0002 gives the same values within 0.005 mm | `test_brk_0002_in_cadquery_gives_the_same_values_within_0_005_mm` | fails, the same |
| two ids on one fillet face are refused, not read `2x R3` (review r1) | `test_a_count_whose_two_ids_name_one_fillet_face_is_refused_not_read_2x` | fails: paints `2x R3` |
| an arc centre's extension continues its centre mark, and is detached without it or the arc's rim (review r1) | `test_the_groove_centres_extension_lines_continue_its_centre_mark_not_its_circle`, `test_an_arc_centres_extension_line_without_its_centre_mark_or_the_arcs_rim_is_detached` | the second fails: no finding |
| a straight segment on a circle establishes no arc (review r1) | `test_a_straight_segment_on_a_circle_establishes_no_arc_centre` | fails: `on_view` accepts it |
| another feature's full circle on the arc's circle attaches neither centre coordinate (review r2) | `test_another_features_full_circle_on_the_arcs_circle_attaches_neither_centre_coordinate` | fails on fc7e7464: no finding |
| a rim tag with no drawn arc under it attaches neither centre coordinate (review r2) | `test_a_rim_tag_with_no_drawn_arc_under_it_attaches_neither_centre_coordinate` | fails on fc7e7464: no finding |
| a rim tag is probed on the arc's own STEP face (review r2) | `test_a_rim_tag_is_probed_on_the_arcs_own_step_face_not_on_any_face` | fails on fc7e7464: another fillet's face keeps the tags |
| sheets are byte-identical across two runs | `test_a_sheet_is_byte_identical_across_two_runs` (BRK-0001, BRK-0002) | fails, the same |

- BRK-0001's sheet is drawn on A3 at 2:1. It reads `R3` and `R5` on the bends, `2x R3` on the front notch fillet in
  the top view, and `R2` on the groove, with `3` from A and `14` from B to the groove's centre in the front view.
  Its checks find nothing.
- The refusals (`test_a_count_or_centre_the_sheet_cant_honour_is_refused`,
  `test_a_centre_from_two_parallel_datum_planes_is_refused`) compose in process on the same STEP.
- `test_drawing.py`, `test_drawing_detail.py`, `test_drawing_section.py` and `test_drawing_fillets.py` pass in the
  build123d suite. The new module passed three runs in a row. `test_drawing_cadquery.py` passes in the CadQuery suite,
  and the rewrite of `bracket-sheet-cq` left its bytes unchanged.
- The suites ran on Linux aarch64 only.

## Known gaps

- **`presentation = "general_note"`** (the bead's "or a general note") is still `drawing.unsupported`. No acceptance
  item asks for it, and the note's wording has no source on this host.
- **The count's text** is `2x R3`, as the bead writes it. ISO 129-1 writes `2×`.
- **The count's equality** is the drawn value, to three decimals. Radii of 3.0004 and 2.9996 both draw `R3`, so their
  count holds.
- **Concavity** isn't checked. `count` and `centre` take any cylindrical round, convex or concave.
- **The leader** of a count ends on the first listed feature only. The other features aren't marked.
