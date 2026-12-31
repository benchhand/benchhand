<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.4d: each characteristic in its best view

Bead bhn-bn3w.9.14. It rewrites bhn-7hs, and closes bhn-g77s once bhn-66b9 moves to bhn-7hs. The lead closes or
moves those beads. The design is design-v8.8 §M6.4d.

## What landed

- **The score** (`layout.ranked`, `layout.view_score`). For each characteristic, the placer tries the orthographic
  views in score order, and no longer in record order. It still keeps the first placement that has room, so a view
  with no room passes the characteristic to the next view. The marks rank in this order:
  1. **Shown** (`layout.shows`): each feature is at true size or edge-on. A plane is edge-on with its own edge drawn
     (`edge_on`), or face-on. An axis is end-on or square to the view.
  2. **Clear** (`layout.clear`): no hidden edge lies under the feature. In a view of the whole part, a plane seen
     edge-on needs each projected corner among the corners the view draws as the plane's own (`View.edges`), and
     no such corner may lie only on a hidden stroke. In a section, its own trace counts. An axis seen end-on needs
     its own rim at every leader angle (`View.rims`). An axis square to a section needs its own wall there
     (`View.wall`). Anything unprobed is not clear, so an unknown never outranks a view that proves the mark.
  3. **Datum**: the indicator of each datum in the characteristic's frame could stand in the same view. A plane
     datum needs a clear edge, and an axis datum needs its own rim seen. With no datum, every view has this mark.

  Ties go to the earlier view, because the sort is stable. The score only orders candidates and credits nothing.
  The checks and the reconciliation are unchanged and read the painted list alone, so a characteristic in another
  view is credited only from that view's strokes.
- **Unchanged.** A section still holds only what no orthographic view holds (`section_layout.split`), and the
  sections are tried in record order. Cutting-plane letters already stand beyond each arrowhead of their section's
  line on the parent view (`sectionview.plane_marks`). A detail already draws its parent view's hidden edges,
  clipped to its circle (`detail_draw`).

## Acceptance

| Item | Test | On origin/main |
|---|---|---|
| A view that hides the feature's edge loses to a later view that sees it | `test_drawing_view_assignment.py::test_a_thickness_goes_to_the_later_view_that_sees_its_floor_s_edge_not_the_one_that_hides_it` | fails: front |
| Ties go to the earlier view | `test_drawing_view_assignment.py::test_a_tie_goes_to_the_earlier_view` | passes: the old rule was record order |
| The datum in the same view | `test_drawing_view_assignment.py::test_a_diameter_with_its_frame_goes_to_the_view_where_its_datum_stands` | fails: right |
| A moved characteristic is credited only from its own view | `test_drawing_view_assignment.py::test_a_characteristic_moved_to_another_view_is_credited_only_from_that_view` | passes: the reconciliation was already strict |
| A pocket's detail shows hidden edges | `test_drawing_view_assignment.py::test_a_pocket_s_detail_shows_the_hidden_edges_its_parent_view_draws` | passes: on main already |
| Cutting letters by their section's line | `test_drawing_section.py::test_the_planes_line_arrows_and_letters_are_on_the_parent_view` | passes: on main already |
| The lamp's golden of (characteristic, view) | `test_drawing_frame.py::test_each_lamp_characteristic_lands_in_the_view_its_score_picks` | passes: the score keeps every lamp placement |
| M4.11 to M4.15 still pass | the kernel drawing suites, and `tests/test_acceptance_rc10.py` from wheels | |

The lamp sheets don't change. On LMP-0001 and LMP-0004, every characteristic in record order already sat in a
view that scores best for it, so the golden passes on origin/main as well. It now guards the score against moving
any lamp placement.

## The reference's cases

The bead names `reference/skills/cad-drawings/tests/test_view_planning.py:62-122`. Those are the prototype's sheet
planning cases, not its view scoring. Per constitution VIII, none is ported:

- `test_views_go_to_their_sheets_and_a_detail_follows_its_base` and
  `test_the_principal_view_is_on_sheet_one_and_sheets_have_no_gaps` need more than one sheet. The layer draws one
  sheet. It refuses a view's `sheet` other than 1 and `multi_sheet` with `drawing.unsupported`
  (`intent.py`, covered by `test_drawing.py`'s unstood cases `views.id=top.sheet` and `sheet.multi_sheet`).
- `test_a_rear_view_with_no_room_is_lettered_and_packed_under_the_projected_views` and
  `test_views_that_find_no_room_go_to_the_next_sheet` guard relieving a view that finds no room: a reference arrow
  and letter, or a further sheet. The layer has neither. It tries the next sheet size or scale, and otherwise refuses
  with `drawing.layout_unplaced`.
- `test_a_sheet_without_the_principal_packs_its_views` starts on line 122. It needs a second sheet as well.

The prototype's view choice is `sheet._best_view`: the share of a feature's outline the view shows. The layer
already proves the visibility of each attachment exactly (rims, plane corners, traces, walls), so the score reads
those proofs instead of sampling the outline.

## Known gaps

- The sections are tried in record order, and a section holds only what no orthographic view holds.
- A datum indicator itself has no datum, so it ranks on its feature alone.
- A flag or a profile frame on a surface that is neither plane nor axis ranks on its datums alone.

## Verification

`tests/test_acceptance_rc10.py` ran from wheels on a copy of `tests/fixtures/lamp-fdm-sheets`, both before and
after the change. It passed both times.
