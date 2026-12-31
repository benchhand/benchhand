<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.4d: each characteristic in its best view

Bead bhn-bn3w.9.14. It rewrites bhn-7hs, and closes bhn-g77s once bhn-66b9 moves to bhn-7hs. The lead closes or
moves those beads. The design is design-v8.8 §M6.4d.

**Status: partly met.** The score, the rear-view relief and the lamp golden landed. The reference's multi-sheet
cases aren't supported in 0.3.0 (see [The reference's cases](#the-references-cases)), and bead bhn-ap1t7 holds them.

## What landed

- **The score** (`layout.ranked`, `layout.view_score`). For each characteristic, the placer tries the orthographic
  views in score order, and no longer in record order. It still keeps the first placement that has room, so a view
  with no room passes the characteristic to the next view. The marks rank in this order:
  1. **Shown** (`layout.shows`): each feature is at true size or edge-on. A plane is edge-on with its own edge drawn
     (`edge_on`), or face-on. An axis is end-on or square to the view.
  2. **Clear** (`layout.clear`): no hidden edge lies under the feature. In a view of the whole part, a plane seen
     edge-on needs each projected corner among the corners the view draws as the plane's own (`View.edges`), no
     such corner only on a hidden stroke, and the view's visible strokes along its whole projected span between
     them (`_span_visible`). The corners are point evidence only, so a hidden stretch between two visible corners
     isn't clear. In a section, its own trace counts. An axis seen end-on needs its own rim at every leader angle
     (`View.rims`). An axis square to a section needs its own wall there (`View.wall`). Anything unprobed is not
     clear, so an unknown never outranks a view that proves the mark.
  3. **Datum**: the indicator of each datum in the characteristic's frame could stand in the same view. A plane
     datum needs a clear edge, and an axis datum needs its own rim seen. Every datum of the frame counts. A datum
     whose indicator only a section draws (`section_layout.split`) fails the mark in every orthographic view, so it
     never reads as "no datum required". With no datum, every view has this mark. A radius carries no frame, so
     its score reads no datum, even on a feature whose diameter carries one.

  Ties go to the earlier view in the record. `compose._placed_views` positions a rear view after every other view,
  but returns the views in record order, so a rear view before a side view wins a tie with it. The score only
  orders candidates and credits nothing. The checks and the reconciliation read the painted list alone, so a
  characteristic in another view is credited only from that view's strokes.
- **The rear view's relief** (`reference`). A rear view goes right of every other orthographic view, in the
  principal's row. When that row doesn't fit the sheet at a scale, `compose` tries the same scale with the rear view
  packed below the other views, which keep their projected places, before it tries a smaller scale or the next
  size. The relieved rear view is lettered as ISO 5456-2's reference arrangement asks. A reference arrow stands on
  the first view in record order that sees the rear view's direction in its plane (its base), pointing the way the
  rear view is seen, with the letter beyond its tail. The same letter stands over the rear view. The letter is the
  first one no detail or section view takes. A sheet whose other views all look along the rear view's direction has
  no base, so its rear view stays in the row. The fallback moves the drawn views as they are. `checks._reference_findings`
  refuses a rear view out of its projected place without its arrow and letters as painted, or with a letter
  another view takes (`drawing.characteristic_missing`). The arrow is a filled polygon and a line of role `arrow`,
  the letters are texts of role `label`, all owned by `view_<id>`. `drawing/sheet.schema.json` 0.4.1 describes this
  in `SheetView.beside`. Only the description changes.
- **Unchanged.** A section still holds only what no orthographic view holds (`section_layout.split`), and the
  sections are tried in record order. Cutting-plane letters already stand beyond each arrowhead of their section's
  line on the parent view (`sectionview.plane_marks`). A detail already draws its parent view's hidden edges,
  clipped to its circle (`detail_draw`).

## Acceptance

Each row's last column says what the test does on 2dd25028, the head before this round's fixes, with this round's
tests, or on origin/main for the rows that round 1 added.

| Item | Test | Before |
|---|---|---|
| A view that hides the feature's edge loses to a later view that sees it | `test_drawing_view_assignment.py::test_a_thickness_goes_to_the_later_view_that_sees_its_floor_s_edge_not_the_one_that_hides_it` | fails on main: front |
| A hidden stretch between two visible corners isn't clear | `test_drawing_view_assignment.py::test_a_plane_whose_corners_are_visible_but_whose_middle_is_hidden_is_not_clear` | fails on 2dd25028: clear |
| Ties go to the earlier view | `test_drawing_view_assignment.py::test_a_tie_goes_to_the_earlier_view` | passes on main: the old rule was record order |
| Ties go to the earlier record view, a rear view too | `test_drawing_view_assignment.py::test_a_tie_goes_to_the_earlier_record_view_though_the_rear_view_is_placed_last` | fails on 2dd25028: side before rear |
| The datum in the same view | `test_drawing_view_assignment.py::test_a_diameter_with_its_frame_goes_to_the_view_where_its_datum_stands` | fails on main: right |
| A datum only a section draws fails the mark | `test_drawing_frame.py::test_the_base_plate_s_seat_frame_scores_no_datum_in_the_plan_where_datum_a_cant_stand` | fails on 2dd25028: no datum scored |
| A moved characteristic is credited only from its own view | `test_drawing_view_assignment.py::test_a_characteristic_moved_to_another_view_is_credited_only_from_that_view` | passes on main: the reconciliation was already strict |
| A rear view with no room is lettered and packed under the projected views | `test_drawing_view_assignment.py::test_a_rear_view_with_no_room_in_the_row_is_lettered_and_packed_under_the_projected_views` | fails on 2dd25028: sheet too small |
| A rear view with room stays in the row | `test_drawing_view_assignment.py::test_a_rear_view_with_room_stays_in_the_row_with_no_letter` | fails on 2dd25028: no `references` |
| A relieved rear view without its arrow and letters is refused | `test_drawing_view_assignment.py::test_a_rear_view_out_of_its_place_without_its_arrow_and_letters_is_characteristic_missing` | fails on 2dd25028: sheet too small |
| A pocket's detail shows hidden edges | `test_drawing_view_assignment.py::test_a_pocket_s_detail_shows_the_hidden_edges_its_parent_view_draws` | passes on main already |
| Cutting letters by their section's line | `test_drawing_section.py::test_the_planes_line_arrows_and_letters_are_on_the_parent_view` | passes on main already |
| The lamp's golden of (characteristic, view), every scored one | `test_drawing_frame.py::test_each_lamp_characteristic_lands_in_the_view_its_score_picks` | passes on 2dd25028: the lamp sheets don't change |
| A painted-only characteristic moved to another view fails the golden | `test_drawing_frame.py::test_a_painted_only_characteristic_moved_to_another_view_fails_the_lamp_golden` | round 1's golden stays equal under each move, which the test asserts |
| M4.11 to M4.15 still pass | the kernel drawing suites, and `tests/test_acceptance_rc10.py` from wheels | |

The lamp golden covers every scored characteristic: each placed dimension and frame, both LMP-0004 `form_profile`
frames, which are painted only, each drawable datum indicator, and LMP-0001's engraving flag (`note_flag_3`).
`lamp_views` reads the painted-only ones from the painted list: a profile frame by the point its leader ends on, a
datum by what its triangle stands on, and a flag by the point of its feature its frame stands by. Each of those
moved by the offset between its view and another view's origin fails the golden, while the placed dimensions and
frames, all that round 1's golden compared, stay equal: that golden passed each move. The lamp sheets don't change. On
LMP-0001 and LMP-0004, every characteristic in record order already sat in a view that scores best for it. LMP-0001
has no base for a reference arrow. LMP-0004's row fits at the scale it is drawn at.

## The reference's cases

The bead names `reference/skills/cad-drawings/tests/test_view_planning.py:62-122`. The acceptance is **partly met**.
Per constitution VIII, the single-sheet behaviour is ported or cited, and each multi-sheet case is recorded as not
supported in 0.3.0:

- **A detail follows its base (`:62-67`), the detail and parent part: covered.** The prototype's detail and its
  parent are both on sheet 1. `test_drawing_detail.py::test_the_sheet_has_detail_b_5_to_1_and_the_parent_view_has_its_circle_with_its_letter`
  (`:116-125`) checks each detail's parent view in the painted list.
- **A rear view with no room is lettered and packed under the projected views (`:99-110`): ported.** See
  [What landed](#what-landed) and the three rear-view rows of the acceptance table.
- **Views go to their sheets (`:62-67`, the cross-sheet assignment and the label of a view off sheet 1): not
  supported in 0.3.0.** The layer draws one sheet. It refuses a view's `sheet` other than 1 and `multi_sheet` with
  `drawing.unsupported` (`test_drawing.py:839,852`).
- **The principal is on sheet 1 and sheets have no gaps (`:69-74`): not supported in 0.3.0.** The gap rule needs
  more than one sheet. The single-sheet refusal at `test_drawing.py:839` covers a principal on sheet 2, but that is
  no port of the gap rule.
- **Views that find no room go to the next sheet (`:112-120`): not supported in 0.3.0.** With one sheet there is no
  next sheet to overflow to. The layer tries the next scale or sheet size, and otherwise refuses with
  `drawing.sheet_too_small` or `drawing.layout_unplaced`.
- **A sheet without the principal packs its views (`:122-133`): not supported in 0.3.0.** The prototype calls it
  with `principal=False`, for a further sheet's sections. On one sheet the principal is always present, and the
  sections go in a row beside it (`compose._arranged`), so the layer has no principal-free packing to apply.

Bead bhn-ap1t7 (rc.13, discovered from bhn-bn3w.9.14) holds multi-sheet layout.

The prototype's view choice is `sheet._best_view`: the share of a feature's outline the view shows. The layer
already proves the visibility of each attachment exactly (rims, plane corners, traces, walls), so the score reads
those proofs instead of sampling the outline.

## Known gaps

- The sections are tried in record order, and a section holds only what no orthographic view holds.
- A datum indicator itself has no datum, so it ranks on its feature alone.
- A flag or a profile frame on a surface that is neither plane nor axis ranks on its datums alone.
- Only a rear view is relieved. A view above, below or beside the principal stays in its projected place.

## Verification

`tests/test_acceptance_rc10.py` ran from wheels on a copy of `tests/fixtures/lamp-fdm-sheets`, before and after
round 1, and again after the review r1 fixes (`pytest -m rc10`: 1 passed). The kernel drawing suites
(`task kernel-test -- build123d providers/kernel/tests/kernel/test_drawing*.py`) passed: 481 passed, 1 skipped. The
new tests ran on 2dd25028 as the acceptance table says.
