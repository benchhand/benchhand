<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.4b: an axis datum for turned parts

Bead bhn-bn3w.9.12. It rewrites bhn-iv68; the lead closes or moves that. Where the bead leaves a choice open, this
slice takes the smaller one and says so under Known gaps.

## What landed

- **Contract** (ADR-0017). `drawing/annotations` 0.3.0 lets `AnnotationFrame.characteristic` be `circular_runout`,
  beside `position` and `flatness`. `record/drawing` already had the datum role `axis`, so it doesn't change.
- **An axis datum** (`intent.py`, `annotations.py`). `datum_features` may give a datum `role = "axis"`. Its feature
  must be an axis feature, a bore or a shaft, and a datum of the plane kind must be a plane. A datum whose role and
  feature disagree is refused with `drawing.unsupported` in the annotation model, before any view is laid out, as
  are roles other than `plane` and `axis`.
- **Its proof** (`turning.py`, PR #1497 review r1). Before layout, an axis datum's feature must be a whole bore or
  shaft by its face trims. That is the proof a general size uses (`resolve_whole_axes`, #1498), so a half cylinder
  holds no datum, though a radius may still measure it. The datum's line, its point and its direction, must also be
  the part's turning axis, proven from the STEP alone: every face is a plane square to one line, or a cylinder, a
  cone, a torus or a surface of revolution about it, or a sphere centred on it. A view's `along_axis` is never read
  as that proof. A part with no such line, as a parallel offset bore makes it, takes no axis datum. Each refusal is
  `drawing.unsupported`.
- **Its indicator** (`layout.py`). ISO 5459 puts the indicator of a derived axis with its feature's size. The filled
  triangle hangs from the far end of the shoulder of the feature's diameter, its base on the shoulder, with its stem
  and its label below. So an axis datum needs a diameter of its feature in an ordinary view. Without one, or with a
  second axis datum on the same feature, the sheet is `drawing.unsupported`.
- **Circular runout** (`annotations.py`, `layout.py`). A `circular_runout` frame controls a surface of revolution,
  so it doesn't go with the feature's size. It has its own leader, from the middle of the frame's near side to the
  feature's own rim in a view along its axis, with its arrow there (`rim_frame`). Its symbol is one arrow rising to
  the right with an open head, drawn as strokes. The annotation model refuses a cylindrical zone or a plane feature
  with `drawing.tolerance_invalid`. It refuses with `drawing.unsupported` a frame that names other than one datum,
  a datum that isn't an axis datum, and a controlled surface that shares a STEP face with its datum's feature,
  whatever ids name the two.
- **Reconciliation [C-21]** (`checks.py`). An axis datum's indicator is held to its feature's diameter: both corners
  of the triangle's base lie on that diameter's painted shoulder and the apex lies below it, with its stem to its
  label. The runout frame is held stroke for stroke by the frame checks that already ran on every frame, and its own
  one leader must end, under its arrow, on the controlled feature's own rim.
- **`tests/fixtures/turned-spindle`.** SPN-0001 is a hollow spindle with domed ends in build123d, with no planar face.
  A bore of radius 3 runs to x = 30, a cone opens it to radius 5, and that bore runs on through the other dome.
  Datum A is the small bore's axis, and the large bore has a circular runout of 0.05 about A.

## Verification

The tests ran through `draw_sheet` on the real kernel-build123d provider, on the STEP that the real provider built
from the fixture.

| Acceptance | Test | On origin/main |
|---|---|---|
| on `turned-spindle`, the sheet has datum A on the axis | `test_drawing_turned.py::test_the_sheet_has_datum_a_on_the_small_bores_axis` | fails: `datum A: role axis: the sheet draws plane datums only` |
| a runout frame refers to A | `test_drawing_turned.py::test_a_runout_frame_refers_to_datum_a` | fails, the same |
| a datum of the axis kind on a non-axis feature is refused before layout | `test_drawing.py::test_an_axis_datum_on_a_plane_is_refused_before_layout`, `unit/test_drawing_datums.py::test_a_datum_of_the_axis_kind_on_a_plane_is_refused_before_layout` | fails: `drawing.unsupported` from intent, not the role's `drawing.tolerance_invalid` |
| the ADR-0029 checks pass on the painted list | `test_drawing_turned.py::test_the_adr_0029_checks_pass_on_the_painted_list` | fails, as the first |
| a moved datum triangle or a dropped runout symbol is `drawing.characteristic_missing` | `test_a_datum_triangle_off_the_diameters_shoulder_is_characteristic_missing`, `test_the_runout_symbol_left_out_is_characteristic_missing` | fails, as the first |
| the sheet is byte-identical across two runs | `test_a_spindle_sheet_is_byte_identical_across_two_runs` | fails, as the first |

PR #1497 review r1's regressions, in `test_drawing_turned.py` on variants of SPN-0001's STEP made in process. Each
fails on the first cut of this PR (28a90c73). Each refused case is refused before `_layout`, and each control
reaches it.

| Case | Test |
|---|---|
| datum A on the half spindle cut through its axis; the uncut spindle is the control | `test_datum_a_on_half_a_spindle_is_unsupported_before_layout` |
| datum A on a parallel bore 7.5 mm off the axis, the view still along the small bore; the faced spindle without it is the control | `test_datum_a_on_a_parallel_offset_bore_is_unsupported_before_layout` |
| runout about A and B, B on that offset bore | `test_a_runout_about_two_parallel_datum_axes_is_unsupported_before_layout` |
| runout on a second id whose witness lies on datum A's face | `test_a_runout_on_its_datums_face_under_another_id_is_unsupported_before_layout` |
| the runout frame's own leader ends on the large bore's rim; left out or redirected to the small bore's, reconciliation fails | `test_the_runout_frame_has_its_own_leader_to_the_large_bores_rim`, `test_the_runout_frames_leader_left_out_or_redirected_is_characteristic_missing` |

- SPN-0001's sheet is drawn on A3 at 2:1 in one view along A from the large bore's end. It reads `⌀6` with datum A
  below its shoulder, and `⌀10`, with the frame `0.05 | A` on its own leader to the large bore's rim.
- `test_drawing.py`, `test_drawing_frame.py`, `test_drawing_fillets.py`, `test_drawing_detail.py`,
  `test_drawing_section.py` and `test_drawing_turned.py` pass in the build123d suite. The suites ran on Linux
  aarch64 only.

## Known gaps

- **A solid shaft.** The layer dimensions a diameter only on a leader to the feature's own rim in a view along its
  axis, and a domed or coned end hides a solid shaft's rim from every such view. No view selector gives a side view
  of a part with no plane either: `normal_to` needs a plane. So `turned-spindle` is hollow, and its outside diameter
  isn't dimensioned. A diameter across a shaft's outline in a side view is later work.
- **The frame.** The bead says the datum comes from the frame's axis. The spindle states no `coordinate_frame`,
  because an origin needs a plane with an axis or three planes. Its view is planned in the model's frame, along A.
- **A second view.** The view `opposite` the first is placed `rear`, which `drawing/sheet` doesn't accept as a
  `beside`, so the reply fails validation. That is on main already (M4.15b). The spindle draws one view.
- **Turned parts only.** The turning axis is proven only when every face of the part turns about one line. A turned
  part with a cross hole, a flat or a keyway, or a hole datum on a prismatic part, takes no axis datum yet.
- **One datum axis.** A runout about a common axis of two datums (A-B) isn't drawn. Total runout and axial runout
  aren't drawn either.
