<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.14: detail views on part sheets

Bead bhn-hdcaj.14. Design-v8.7 §10 (Part sheets, Detail views) and §14 (M4.14). It extends M4.11's `draw_sheet`. M4.13 (section views) runs beside it, so a detail view lives in its own modules and the shared code gets a registration only.

## What landed

- **Contract**: `drawing/sheet` 0.2.0 (x-history). `DrawingSheet.details` holds one `SheetDetail` per detail view: its view id, parent view, feature, letter and scale. `SheetView.beside` gains `detail`, and `SheetRole` gains `detail`.
- **`benchhand_kernel.drawing.detail`**:
  - The boundary is a circle round the feature's projected faces in the first view that shows them, 20 % larger. A view shows a round feature when it looks along the axis, draws an edge on the circle, and sees the feature's own rim. Rays toward the viewer, from the rim itself (0.0001 mm toward the axis) at the end nearest the viewer, test the rim on the part. So a blind hole behind a coaxial hole's rim is drawn from the view that sees it, even when the two diameters differ by less than the 0.01 mm the drawn circle is matched within.
  - The parent view is drawn again at the detail's scale. Each sampled segment is cut at the circle. The view's SVG gets a clip path of the same circle, and a size and viewBox that crop it to the circle's box. The SVG writes them to nine significant digits, and the check reads them at that precision, so a part far from its origin still passes.
  - The parent view paints the circle and the letter. The detail view is labelled "B (5:1)". Letters run A, B, C in view order and skip I, O and Q.
  - Two views of one id, and a view id or a detail's feature longer than 64 characters, are refused with `drawing.unsupported` before any view is drawn.
- **`detail_layout`**:
  - Detail views stand to the right of the other views, top to bottom. The circles are strokes for the overlap lint, so the ordinary placer and the detail placer keep texts, frames and dimension lines off them. Two circles that cross give `drawing.layout_unplaced`.
  - A dimension with `presentation = "detail"` is drawn in the detail view of its feature, as a linear diameter across the circle. Its value is measured on the part, and its extension lines are laid out in sheet millimetres. It still makes its feature one of size, so the ordinary views draw the feature's centre lines. When it is the feature's only diameter, the feature's frames are stacked beneath its value, below its extension lines.
- **`detail_checks`**: `detail.boundary` and `detail.label`, both fatal. They read the painted circle, letter and label, the detail's edges and its SVG, and hold each to the circle computed again from the parent view. They also check each detail view the record asks for against the sheet. The reconciliation reads a detail diameter's extension lines at the circle's two ends, on the rim the view draws. The frame attachment reads a frame beneath it.
- **Shared code**: `compose` draws the detail views before any annotation is placed, and holds all the views' SVGs together to 10 MiB before layout. `intent` honours a detail view's `feature` and `scale` and the `detail` presentation, and refuses repeated and overlong ids. `annotations` gives a dimension its detail view. `layout` leaves a detail's dimensions to `detail_layout` and takes the circles as strokes. `checks` runs the detail checks and lints the circles; its title scale and centre lines skip what a detail view doesn't hold. `sheet` adds the painted list's `details`, and `serve` refuses a reply past the `maxMessageBytes` that initialize negotiated with `drawing.over_budget`. The runtime gives a hook that limit as `Context.max_message_bytes`.
- **`tests/fixtures/bracket-sheet-detail`**: BRK-0001 with detail A, the outer bend R4 at 4:1, and detail B, the 6 mm hole at 5:1. Detail B has its own ⌀6 dimension.

## Known gaps

- A detail of a plane feature, or of an axis that no view draws as a circle, gives `drawing.unsupported`. So does a detail scale that doesn't enlarge the sheet's, and `auto`.
- A detail's diameter is drawn across the circle with horizontal extension line pairs only. A frame on the feature goes with the ordinary view's diameter when the feature has one.
- An ordinary view's diameter leader still credits any visible edge on the feature's circle (M4.11's `layout` and `checks`). The rim test covers only the detail's parent and its diameter.
- The painter (M4.12) paints the SVG as the list gives it. Its clip path is the only thing that clips the image, so a painter that ignores clip paths would show the whole view. The sampled edges the checks read are cut regardless.
- The fixture holds two details, so that the hole's detail reads B, as the design's example does. M4.13's section letters share this sequence when it merges: the letters of sections and details run in view order.
