<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.14: detail views on part sheets

Bead bhn-hdcaj.14. Design-v8.7 §10 (Part sheets, Detail views) and §14 (M4.14). It extends M4.11's `draw_sheet`. M4.13 (section views) runs beside it, so a detail view lives in its own modules and the shared code gets a registration only.

## What landed

- **Contract**: `drawing/sheet` 0.2.0 (x-history). `DrawingSheet.details` holds one `SheetDetail` per detail view: its view id, parent view, feature, letter and scale. `SheetView.beside` gains `detail`, and `SheetRole` gains `detail`.
- **`benchhand_kernel.drawing.detail`**:
  - The boundary is a circle round the feature's projected faces in the first view that shows them, 20 % larger. A view shows a round feature when it looks along the axis and draws an edge on the circle.
  - The parent view is drawn again at the detail's scale. Each sampled segment is cut at the circle. The view's SVG gets a clip path of the same circle and an image box that is the circle's box.
  - The parent view paints the circle and the letter. The detail view is labelled "B (5:1)". Letters run A, B, C in view order and skip I, O and Q.
  - Detail views stand to the right of the other views, top to bottom, and the placer finds each letter, label and dimension a place that passes the overlap lint.
  - A dimension with `presentation = "detail"` is drawn in the detail view of its feature, as a linear diameter across the circle. Its value is measured on the part, and its extension lines are laid out in sheet millimetres.
- **`detail_checks`**: `detail.boundary` and `detail.label`, both fatal. They read the painted circle, letter and label, the detail's edges and its SVG. The reconciliation reads a detail diameter's extension lines at the circle's two ends.
- **Registration in shared code**: `compose` (the views are split into ordinary and detail ones), `intent` (a detail view's `feature` and `scale`, and the `detail` presentation, are honoured), `annotations` (a dimension knows its detail view), `checks` (the detail checks run, the title scale and the centre lines skip what a detail view doesn't hold), `sheet` (the painted list's `details`).
- **`tests/fixtures/bracket-sheet-detail`**: BRK-0001 with detail A, the outer bend R4 at 4:1, and detail B, the 6 mm hole at 5:1. Detail B has its own ⌀6 dimension.

## Known gaps

- A detail of a plane feature, or of an axis that no view draws as a circle, gives `drawing.unsupported`. So does a detail scale that doesn't enlarge the sheet's, and `auto`.
- A detail's diameter is drawn across the circle with horizontal extension line pairs only. A frame on the feature stays with the ordinary view's diameter.
- The painter (M4.12) paints the SVG as the list gives it. Its clip path is the only thing that clips the image, so a painter that ignores clip paths would show the whole view. The sampled edges the checks read are cut regardless.
- The fixture holds two details, so that the hole's detail reads B, as the design's example does. M4.13's section letters share this sequence when it merges: the letters of sections and details run in view order.
