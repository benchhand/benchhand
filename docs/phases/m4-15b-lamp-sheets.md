<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b: the lamp's reference sheets, in part (the frame, the views and the axes)

Bead bhn-hdcaj.36. Design-v8.7 §10 (Part sheets) and §14 (M4.15); the follow-up that M4.15's Known gaps filed
(`docs/phases/m4-15-lamp-sheets.md`). The bead is done when LMP-0001's and LMP-0004's reference blocks draw with no
`drawing.unsupported` and the `lamp-fdm-sheets` fixture passes from installed wheels. This branch does the first
three of the bead's items: the coordinate frame, the views it names, and the axis features of several faces. The
blocks still draw `drawing.unsupported` for the rest (Known gaps), so the fixture isn't built, and the bead is in
part done.

## What landed

The drawing modules this touches are `resolved.py`, `frame.py` (new), `plan.py`, `section.py`, `intent.py`,
`compose.py` and `resolve.py`, all under `providers/kernel/src/benchhand_kernel/drawing/`. No contract, code or
protocol version changes.

- **The coordinate frame** (`frame.py`). A `coordinate_frame` is no longer refused outright. A reference is a datum
  label, read as its feature, or a feature id.
  - The origin is where a plane meets an axis, or where three planes meet.
  - An axis's line is fixed `normal_to` a plane, with the plane's outward normal, or `parallel_to` an axis feature.
    An axis with only `toward` points from the origin toward the feature's centre, made square to the axes whose
    line is fixed and to no other: two such axes must come out square to each other, so neither is turned to fit.
  - `toward` a feature's centre, or `toward_axis` the nearest point of an axis, gives a line its sense.
  - Two or three axes are stated, square to one another, and the third completes a right-handed frame.

  Everything else is `drawing.unsupported`, naming the field:
  - an origin `at` a reference, or any other intersection;
  - a line that names the wrong kind of feature, or a `parallel_to` with no sense;
  - one stated axis, axes that aren't square, a `toward` that gives no sense or no direction;
  - a left-handed frame.
- **The views** (`plan.py`, `intent.py`).
  - In a stated frame the principal view's up is the frame's z, or the frame's y when the view looks along z. A
    principal view along no axis of the frame is refused. Without a frame nothing changes: the model's +z is up,
    and a principal view along z is refused.
  - `along_axis` with `toward` looks along the axis from the side of the feature it is toward.
  - `opposite` looks from the other side of an earlier view. The view from the rear is drawn to the right of every
    other view, in both projection methods.
  - An `along_axis` without `toward`, an `opposite` that names no earlier view, a `toward` without `along_axis`,
    and more than one of `normal_to`, `along_axis` and `opposite` on one view are refused.
- **Sections in the frame** (`section.py`). A section through a single axis holds the frame's x axis, its up is the
  frame's z, and `normal_axis` names the frame's axes. A section square to the principal view, such as one normal
  to z under a plan, keeps the principal's up, however little the principal leans off it. In the model's frame
  these are the model's, as before.
- **Axis features of several faces** (`resolve.py`). An axis feature holds several cylinder faces when they share
  one axis line and one radius, within 1e-6 mm, and form one edge-connected set: each shares a B-rep edge with
  another, as the halves of a seam-split cylinder do, as LMP-0004's seat does. Faces apart by any gap, even with void
  across it, are separate features, so a groove or the web between two bores drilled from opposite ends refuses the
  feature; no sampling decides it. It holds plane faces when each is a floor square to its axis at one of its ends
  with an edge of its cylinder as its outer boundary, as LMP-0004's insert hole's floor does; the face round a
  through-hole's mouth only touches the rim from outside and is no floor. Cylinder faces of several axes or radii or
  not edge-connected, and a plane that isn't such a floor, are `drawing.unsupported`. LMP-0004's cap, two ⌀34 faces
  split by a groove at z 49.4..50.6, is therefore refused, and the head sheet is framed and sectioned along the
  insert hole, which shares its axis.
- **Centres.** A feature that the frame or a view is only `toward` is taken as the centre of the box round the
  faces its witnesses lie on, whatever they are (`resolve_centres`). So LMP-0001's mount slots fix its x axis.
- **Fixture.** `providers/kernel/tests/fixtures/lamp-fdm-cq/` gains LMP-0001's STEP and both parts'
  `features.json`, built by kernel-cadquery, beside the LMP-0004 STEP it held.

## Acceptance

Unit cases are in `providers/kernel/tests/unit/test_drawing_frame.py` (U), kernel-free, with the lamp's features as
the resolver finds them. Kernel cases are in `providers/kernel/tests/kernel/test_drawing_frame.py` (K), composed in
process by kernel-build123d on the committed STEPs and checked as `draw_sheet` checks them.

| Item | Test |
|---|---|
| `coordinate_frame` is no longer refused for LMP-0001 or LMP-0004 | U `test_the_base_plates_frame_stands_z_off_its_bed_and_x_toward_its_mount_slots`, `test_the_head_s_frame_keeps_the_seating_face_s_normal_and_points_z_to_the_cap_top`; K `test_the_reference_blocks_are_refused_only_for_what_the_layer_still_lacks` |
| A frame the table doesn't fix is refused, naming the field | U `test_a_frame_the_table_doesnt_fix_refuses_the_sheet` (10 cases), `test_a_left_handed_frame_refuses_the_sheet`, `test_two_axes_toward_features_that_aren_t_square_refuse_the_sheet_rather_than_turn_one` |
| Views `along_axis` with `toward`, and `opposite`, draw on the real parts | K `test_the_base_plate_s_plan_is_seen_down_its_frame_s_z_with_the_mount_slots_on_the_right`, `test_the_head_is_seen_along_its_cap_from_the_cap_top_and_along_its_seat_from_the_knuckle`; U `test_a_principal_view_along_the_frame_s_z_has_its_y_up_and_the_view_opposite_it_is_mirrored_on_the_right`, `test_a_view_along_an_axis_is_seen_from_the_side_it_is_toward` |
| A view whose direction isn't fixed is refused | U `test_a_view_whose_direction_the_table_doesnt_fix_refuses_the_sheet` (5 cases), `test_a_view_that_names_more_than_one_direction_is_refused_before_anything_is_drawn` (2 cases) |
| Without a frame the views are planned as before | U `test_a_view_in_the_model_s_frame_is_planned_as_before`; the bracket's K cases in `test_drawing.py`, `test_drawing_section.py` and `test_drawing_detail.py` |
| The resolver places seat, cap and insert_hole on LMP-0004 | K `test_a_bore_split_into_two_cylinder_faces_is_one_axis`, `test_the_shade_cap_s_two_faces_split_by_a_groove_are_refused`, `test_two_bores_with_wide_cavities_round_a_thin_web_are_not_one_bore`, `test_two_bores_split_by_an_oblique_web_are_not_one_bore`, `test_a_seam_split_cylinder_is_one_feature`, `test_the_face_round_a_through_hole_s_mouth_is_not_its_floor`, `test_a_blind_bore_is_its_cylinder_with_the_floor_at_its_end`, `test_cylinder_faces_of_two_bores_are_not_one_axis`, `test_the_floor_that_caps_a_blind_bore_is_its_floor` |
| Faces that share an axis but form no one feature are refused | K `test_two_blind_bores_from_opposite_ends_on_one_axis_are_not_one_bore`, `test_a_plane_face_at_a_bore_s_end_height_that_doesn_t_cap_it_is_not_its_floor` |
| A section normal to the principal keeps its up | K `test_a_section_normal_to_z_under_a_plan_principal_keeps_the_plan_s_y_up` (exact, leaning) in `test_drawing_section.py` |
| Both reference sheets draw with no `drawing.unsupported`; `lamp-fdm-sheets` passes from installed wheels | **not done** (Known gaps) |

The asymmetric check: LMP-0001's frame x points toward its mount slots, at -x of the model. The plan draws them
right of the seat, and the underside, seen from below, draws them left of it. A mirrored view fails this.

## Verified against copies of the real records

LMP-0001 and LMP-0004 of `lamp-fdm` were built by the real kernel-cadquery provider through `part_stages`, with
the font input and the `features` output. Their reference blocks, without `manufacturing`, went through `compose`
in the kernel-build123d environment:

- **Verbatim.** `coordinate_frame` is no longer refused. LMP-0001 gets 19 `drawing.unsupported` findings, not 20,
  and LMP-0004 gets 28, not 33: the views `opposite`, `along_axis` and `toward` are drawn. What is left is listed
  below.
- **Trimmed** to the frame, the views and what the layer draws beside them (the K tables `BASE_PLATE` and `HEAD`):
  both sheets compose and pass every check. LMP-0001 on A2 at 1:1, with the section through the seat; LMP-0004 on
  A2 at 1:1, with the section through the insert hole, the side view below the plan and the underside to the right.
- The resolver places LMP-0004's seat (⌀7.77 along y, two faces) and insert hole (⌀11.95 with its floor at 63.7 mm)
  and refuses its cap (two faces with a groove between them), and LMP-0001's seat, boss, clip pocket, cavity wall and rim.

## Decisions the design leaves open

- **`normal_to` without `toward`** keeps the plane's outward normal, as LMP-0004's `y: {normal_to: A}` asks.
  `parallel_to` has no sense of its own, so it needs `toward` or `toward_axis`.
- **A view's `toward`** names the side the view is seen from, so the viewer is on that side, as a frame axis
  `toward` a feature points toward it. LMP-0004's plan, toward the cap top, is then seen from above.
- **The principal view's up** in a stated frame is the frame's z, or its y for a view along z. That is a plan's
  usual up. A principal along no frame axis is refused rather than given an up.
- **The view from the rear** goes to the right of every other view in both methods. ISO 5456-2 lets it go on
  either side.
- **A feature only `toward`** needs only a centre, so it may be any shape, such as the mount slots.

## Known gaps

The reference blocks still draw `drawing.unsupported` for:

- **15 and 22 `size = "general"` features** on LMP-0001 and LMP-0004 that no dimension of the block sizes. The
  reference's generator made those dimensions itself. The layer would have to choose a dimension per feature kind:
  rounds, chamfers, slots, the engraving and the flutes.
- **`size = "interface"`** on both seats and the insert hole: the fixture's `interfaces.toml` would state the fits,
  and each needs a diameter dimension that the block doesn't list.
- **Datums of role `axis`** (LMP-0001's B, LMP-0004's B and C) and **`clocking_feature`** (LMP-0001's C). ISO 5459
  puts an axis datum's triangle on the feature's size dimension.
- **`profile = "controlled_model"`** on LMP-0004's neck transition and shade profile, and **a note's `reference`**
  on LMP-0001's engraving note.
- Behind these, the blocks' `perpendicularity`, `coaxiality` and `profile_surface` frames, the stated tolerances on
  LMP-0004's `location` dimensions, and `length` on a cylinder face aren't drawn yet. On the trimmed tables the placer
  also found no place for LMP-0001's plate and roof thickness, between planes that the plan and the underside see
  face-on, or for a datum on the bed face. A section view carries no dimension yet.

So `lamp-fdm-sheets` isn't built, and the `lamp-*` `MAPPING.md` files still point at it.
