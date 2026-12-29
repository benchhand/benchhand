<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch B1: one whole wall across faces joined at a circle

Bead bhn-hdcaj.36, batch B part 1 of the lamp reference sheets plan. Design-v8.7 §10 (Part sheets, Draw). LMP-0004's
`seat` is two cylinder faces, each a full turn, joined at one circle. The resolver found it as one axis feature, but
`resolve_whole_axes` couldn't prove its wall whole, so the diameter and fit that batch A (#1527) adds on it stayed
`drawing.unsupported`. This batch proves that wall whole from its exact topology. Datum B on the seat, an axis datum
on a part that isn't turned, is the rest of batch B.

## What landed

The only module this touches is `providers/kernel/src/benchhand_kernel/drawing/resolve.py`. No contract, code or
protocol version changes.

- **Rings joined end to end** (`_whole_run`, `_joined`). Each edge-connected set of a feature's cylinder faces splits
  into rings: faces that share a seam or another line along the axis. The set is whole when:
  - each ring is whole between its own ends, by #1498's trims (`_whole_ring`, the old test on one set);
  - the rings lie end to end along the axis, with no gap and no overlap: where one ends, the next starts;
  - each two in turn share one B-rep edge there, an arc of the cylinder at that end that goes once round alone.

  The faces already share one axis line and one radius, and one id names them, as before. A valid closed solid
  holds each edge on two faces, so no other face meets the shared circle.
- A set of one ring is read as before, so a seam-split bore and batch E's grooved cap and shaft are unchanged. The
  rule doesn't bridge a gap: faces apart along the axis still need batch E's checks (`_bridged`).

### What this means on LMP-0004

- **`seat`** is whole: face 6 over y −3.1 to 0 and face 13 over y 0 to 2.5, joined at the circle at y = 0.
- **With batch A applied** (below), the seat's fit draws as its diameter, `⌀7.77 ±0.04`.

## Acceptance

Cases are in `providers/kernel/tests/kernel/test_drawing_frame.py`, on the committed LMP-0004 STEP and on small
build123d parts made with `SkipClean`, so the fused cylinder keeps its two faces.

| Item | Test | On origin/main |
|---|---|---|
| LMP-0004's seat is the whole wall of its bore | `test_the_seat_s_two_faces_joined_at_a_circle_are_one_whole_wall` | fails: not whole |
| A shaft and a bore of two faces joined at a whole circle are one whole axis | `test_two_faces_joined_end_to_end_at_a_whole_circle_are_one_whole_axis[shaft]`, `[bore]` | fails: not whole |
| A cross hole through one of the two faces leaves the union not whole | `test_two_faces_joined_at_a_whole_circle_are_not_whole_when_a_cross_hole_trims_one` | passes: a guard |
| Part one's and batch E's guards: bores from opposite ends, wide cavities round a thin web, an oblique web, every gap rule | their tests, unchanged | pass |

## Verified against copies of the real records

The committed LMP-0004 STEP and `features.json` are part one's kernel-cadquery build of `lamp-fdm`. The plan's strip
probe ran in the kernel-build123d environment on a scratch tree: this branch with batch A's three commits (#1527)
applied on top, not merged here.

- **Verbatim with the fits**, LMP-0004 has 22 findings and none on `seat`. On batch A alone, the seat's fit was
  refused because its wall wasn't whole.
- **The fits-and-diameters ladder** ends clean on A2 at 1:2 with `seat` and `seat_diameter` kept. The sheet paints
  `⌀7.77 ±0.04` for the seat and `⌀11.95 ±0.05 unconfirmed` for the insert hole. On the way, datum B's refusal moves
  on from the seat's wall to `the part has no proven turning axis`, the rest of batch B.
- **LMP-0001**'s ladder is unchanged: its seat was already whole, and `seat_diameter` still has no placement there
  (batch F).

## Known gaps

- **A junction cut into arcs.** Seams may split a ring so that its end at the junction is two or more arcs. No one
  edge there is then a whole circle, and the union stays not whole. Neither lamp part has such a junction. The
  junction must be one closed edge whose curve is an analytic circle over its full interval; arcs that sum to a turn
  are refused, however near (`test_a_junction_split_into_two_arcs_is_no_whole_circle`).
- **Radii 0.5 nm apart.** Two cylinders whose radii differ by less than the 1e-6 mm equal-radius tolerance
  (`AXIS_MM`, shared with #1498) are one feature, and the sheet measures the diameter on the first face. The
  difference is far below any tolerance the sheet states. Near a rounding boundary it can still move the last printed
  digit: R5.00024975 and R5.00025025 print as 10.000 and 10.001. The tolerance is unchanged.
- **Datum B on the seat** needs an axis datum on a part that isn't turned (the rest of batch B, decision D7).
