# ADR-0029: benchhand draws part drawings with its own layer; TechDraw keeps sections, details and bind

Status: accepted 2026-12-16, owner-decided after review of [docs/design/drawing-layer.md](../design/drawing-layer.md). Source: the owner's direction of 2026-12-16 on bead `bhn-8zkdj`: design benchhand's own 2D drawing layer instead of adopting build123d-techdraw (spike `bhn-x2k3s`). It amends D-18 of [the CAD library decisions](../design/cad-libraries-2026-11-27.md) and narrows D-34 for the sheets this layer draws.

## Context

D-18 keeps drawings on FreeCAD TechDraw, with build123d `project_to_viewport` on the watch list. Since then, three findings have changed the inputs to that decision:

- **build123d 0.14 `drawing_view`** (lane 2 of the December library study, a1) returns exact hidden-line removal as lines, circles and ellipses, and the same bytes on every run. Lane 2 adopted it for edge overlays.
- **TechDraw 1.1.4 has no object for an ISO 1101 tolerance frame or an ISO 1302 roughness symbol**, and its full page could not be rendered headless (spike `bhn-x2k3s`, finding 10).
- **build123d-techdraw 0.11.0 fills that gap, but an engineer would reject its output.** The position symbol renders as a box, the extension lines are wrong, the annotations collide, the leaders end in the hole's centre and a new sheet claims APPROVED. The project is also six weeks old and has one maintainer (spike `bhn-x2k3s`, findings 6 and 9).

The Typst wheel (D-26) already composes, rasterises and writes PDF/A for the documentation set.

## Decision

1. **Part drawings are drawn by benchhand's own layer.** build123d 0.14 `drawing_view` makes the views in the kernel-build123d provider. The annotations come from the part record's drawing intent and are laid out in benchhand's code. The Typst wheel paints the sheet.
2. **TechDraw keeps only `bind` mode** (D-18, lane 5 §4.3). Amended 2026-12-23 (design-v8.7 §10 Part sheets, O24, C-37; bead `bhn-hdcaj.13`): the layer draws section views (M4.13) and will draw detail views (M4.14), so no part drawing goes to TechDraw for either. Until M4.14 a drawing that asks for a detail view is refused with `drawing.unsupported`. The four fatal checks of decision 4 apply to those views' primitives, and five section and detail checks join them: `section.no_material`, `section.hatch` and `section.plane_marked` (M4.13), and `detail.boundary` and `detail.label` (M4.14). The decision first read "TechDraw keeps sections, details and `bind` mode. A part drawing that asks for a section or a detail view uses TechDraw until the layer draws them."
3. **The sheet is a painted list: a flat list of lines, polygons, circles, rectangles and texts in sheet millimetres.** Typst paints that list and nothing else. The checks read the same list.
4. **Four checks are fatal.** A sheet that fails one is never written:
   - the overlap lint;
   - extension lines with a 1 mm gap from the feature and a 2 mm overshoot;
   - the tolerance frame attached to its size dimension;
   - no placeholder in the title block, and no approval that gate state doesn't back. APPROVED needs the effective issue commitment on the sheet's version, with `commits.basis` equal to the sealed version's exact basis.
5. **GD&T symbols are drawn as vectors, not as glyphs.** The PDF is written as PDF/A-3a with PDF/UA-1, and the PDF/A profile refuses any glyph that the font lacks.
6. **build123d-techdraw is not adopted.** Its ideas are borrowed with attribution (Apache-2.0); none of its code is.

## Consequences

- D-18 now reads: "Drawings: benchhand's own layer on build123d `drawing_view` and Typst (ADR-0029). TechDraw keeps only `bind`." (It first read "TechDraw keeps only sections, details and `bind`"; decision 2 explains the amendment.) The plan's D-18 summary and its Part drawings row (section 12a) match.
- D-34 still holds for TechDraw sheets, which enter a drawing set as SVG. A sheet from this layer is already a Typst document, so the drawing set includes it directly, without an SVG round trip. Its text stays text in the PDF.
- The painter message, the `sheet.json` that Typst paints and the PDF embeds, becomes a contract-owned shape before any of this enters `packages/`: TypeSpec under `contracts/`, validated at runtime (ADR-0017). The spike in `research/` hand-builds that JSON, which only a spike may do. The annotation model becomes a contract shape when it crosses the provider boundary. The spike defines it as Python classes only.
- The record has no field for the ISO 7200 legal owner; `identity.licensor` only names who grants the licence. Until a contract field exists, the legal owner stays blank and the layer refuses an APPROVED sheet.
- The record needs one addition before MMC and LMC can be drawn: a material-condition modifier on a tolerance and on each datum reference. Basic dimensions need no field, because the layer derives them.
- Two drawing paths exist until details move over (sections moved over in M4.13). A drawing comes from one path or the other, never from both.
