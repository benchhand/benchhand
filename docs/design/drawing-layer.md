<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# benchhand's own drawing layer

This note designs how benchhand draws part drawings on build123d 0.14 `drawing_view` and the Typst wheel, instead of adopting build123d-techdraw. [ADR-0029](../adr/0029-own-drawing-layer.md) records the decision, which the owner accepted on 2026-12-16; it amends D-18. The spike in [`research/drawing-layer/`](../../research/drawing-layer/) draws the study L-bracket this way. Its sheets are in `~/unison/benchhand-drawing-layer/`.

## Owner direction, 2026-12-16

The owner asked for benchhand's own 2D drawing layer instead of build123d-techdraw (spike `bhn-x2k3s`). The layer may borrow that library's ideas, which are Apache-2.0, with attribution. The direction names five pieces:

1. views from `drawing_view`;
2. an annotation model taken from the record;
3. sheet composition in Typst;
4. benchhand's own checks;
5. TechDraw keeps sections, details and `bind` (D-18).

## The pipeline

The stages run in order, and a refusal at any stage writes nothing:

1. **Resolve.** The record's semantic ids resolve to faces and axes of the solid. An unknown id is refused.
2. **Annotate.** The part's `drawing` block becomes the annotation model, and the model's values are measured on the solid.
3. **Plan the views.** The record's views become view directions, placed by the product's projection method.
4. **Draw the views.** `drawing_view` gives each view's visible and hidden edges. `ExportSVG` writes them, and the checks get them as sheet segments.
5. **Lay out.** The annotations become painted primitives on the placed views.
6. **Compose.** The border, the title block, the general surface texture and the notes are added on the smallest of the record's sheet sizes that holds everything.
7. **Check.** The four checks of piece (4) run. Any finding refuses the sheet.
8. **Paint.** The Typst wheel paints the list as PDF/A-3a with PDF/UA-1, then as PNG. Typst's own text measure must match the boxes the checks used.

Stages 1 to 7 run in the kernel-build123d provider, where build123d already runs. Stage 8 runs where the documentation set compiles (D-26).

## Piece 1: views

- Each view comes from `Shape.drawing_view(viewpoint, up, look_at=(0, 0, 0))`. With `look_at` at the model origin, a view's x and y are the dot products of a model point with the view's right and up vectors. Every sheet position therefore follows from one transform per view: sheet x is `origin.x + scale * (p · right)` and sheet y is `origin.y - scale * (p · up)`. The spike checked the sense of `right` on an off-centre box.
- An orthographic view names a plane feature in `normal_to`. The viewpoint is on that plane's outward normal. The first view is the principal view. Every other view must be a principal projection of it. First angle puts the view from above below the principal view and the view from the right on its left. Third angle mirrors both. A view that is not a principal projection is refused.
- The principal view's up is the model's +z in the spike. In production it comes from the record's `coordinate_frame`.
- `ExportSVG` writes each view: visible edges 0.5 mm wide, hidden edges 0.25 mm and ISO dashed (ISO 128-20 and 128-2). Its `viewBox` is in model units with the y axis flipped, so the image's sheet box is the `viewBox` times the scale. The checks sample each curved edge to within 0.005 mm of the exact curve.
- Sections, details and `bind` stay on TechDraw (piece 5).

## Piece 2: the annotation model

The model is read from the part record's `drawing` block, as validated by the generated `PartDrawing` model. A value is always measured on the solid. The record says what to dimension, never the value (`dimension_request`).

| Record | Annotation | Rule |
|---|---|---|
| `dimensions[]` with `plane_separation`, `thickness`, `width`, `length` | linear dimension | two parallel planes, each seen edge-on in the view |
| `dimensions[]` with `axis_distance` | linear dimension to an axis | the axis points at the viewer |
| `dimensions[]` with `diameter` | diameter on a leader | an axis feature |
| `geometric_tolerances[]` | tolerance frame | see below |
| `datum_features` | datum feature indicator (ISO 5459) | a plane feature, seen edge-on |
| `surface_texture` | general indication (ISO 21920-1) | an `open` texture is refused |
| `notes[]` | numbered notes | after "Dimensions in mm." |

The model enforces these rules. A failure is refused before layout:

- **No datum on a form tolerance.** Flatness and cylindricity name no datum. Every other characteristic needs a datum reference frame. Every label in a frame must be declared in `datum_features`. (build123d-techdraw raises on a datum on a form tolerance, in `gdt.py`; the rule is borrowed from there.)
- **Basic dimensions are derived, not stated.** A dimension is theoretically exact (basic, drawn boxed) when it locates a feature that a position tolerance controls, measured from a datum feature of that tolerance's frame. A basic dimension that also states a tolerance is refused. On the bracket, the 25 and the 10 that locate the hole from datums B and C are basic.
- **A position frame needs its exact location.** ISO 1101 centres a position zone on the feature's theoretically exact location. Basic dimensions from the frame's datum planes must therefore fix every direction the feature can move in: both directions square to an axis, or a plane's normal. Otherwise the frame is refused (`frame.location_undefined`). Without the 25 and the 10, the bracket's position frame is refused.
- **MMC and LMC.** `geometric_tolerance` has no material-condition field yet. The contract addition is a `material_condition` of `MMC` or `LMC` on the tolerance zone and on each datum reference. It is valid only on a feature of size, and never on runout or on a form tolerance of a plane. Until the field exists, the layer draws no modifier and refuses none.
- **ISO 286 fits.** A feature that a `fit` names (`hole` and `shaft` endpoints) gets its fit after the size: `⌀6 H7`. The limits come from the ISO 286 data that the plan ports (`cad-fits/data/iso286.json`, plan section 10). The spike draws no fit, because the study bracket has none.
- **Unsupported is refused.** The spike refuses an operation, a characteristic or a view kind that it does not draw.

## Piece 3: sheet composition in Typst

- **The painted list.** `sheet.json` holds the page size, the title block fields, the view images with their sheet boxes, and the primitives: line, polygon, circle, rectangle and text, all in sheet millimetres. `sheet.typ` is a painter of about 60 lines. It places each item and does no layout of its own, so the checks and the PDF can't disagree.
- **The painter message becomes a contract shape before production.** `sheet.json` crosses a boundary: Python writes it, Typst reads it and the PDF embeds it. ADR-0017 requires a contract-owned shape for such a message. Before any of this enters `packages/`, the painter message becomes TypeSpec under `contracts/`, validated at runtime (follow-up 1). The spike hand-builds the JSON, which only code in `research/` may do.
- **Text.** Typst places each text with its top-left corner at the given point, with the text edges set at the ascender and the descender. The spike uses DejaVu Sans Mono, which the wheel embeds. Every glyph in it advances 1233/2048 em and a line is 1 em tall, so the layout knows every text box exactly. The painter reports Typst's `measure` of every text through the `<text-sizes>` label, and the render refuses the sheet if any box differs by more than 0.001 mm. A production font (Osifont, D-34, after the font check) keeps that cross-check, with widths from Typst's measure, not from a constant.
- **GD&T symbols are vectors.** Position is a circle and a cross, and flatness is a parallelogram. Six of the fourteen GD&T glyphs are missing from DejaVu Sans, the font build123d-techdraw bundles (spike `bhn-x2k3s`, defect a), and DejaVu Sans Mono lacks ⌖ too. ⌀ is a glyph; DejaVu Sans Mono has it.
- **The glyph gate.** The PDF is compiled with `pdf_standards=["a-3a", "ua-1"]`. Typst then refuses any text that its font can't display, which a PNG would draw as a box with exit 0 (lane 2, finding 12). The PNG is compiled only after the PDF passes. A Typst warning of any kind also refuses the sheet.
- **The border.** ISO 5457: a 20 mm filing margin and 10 mm elsewhere, a 0.7 mm frame, and centring marks from the trimmed edge to the frame. The grid reference system is not drawn yet.
- **The title block.** ISO 7200: 180 mm wide at the bottom right. Its fields are legal owner, creator, approval person, document type, document status, date of issue, title, identification number, revision, sheet, language, scale, material, finish, general tolerances and the projection symbol (ISO 5456-2; first angle puts the circles on the left). The fields come from the record:
  - legal owner: the record's `identity.legal_owner`, an optional field of `record/product`. A record without it gives a blank field. A draft may show it blank. An APPROVED sheet with no legal owner is refused (`title.legal_owner`);
  - title, identification number, revision, material and finish: the part;
  - general tolerances: the product;
  - document type: the drawing `type`;
  - scale: the record's `sheet.scale`.
- **Status from gate state.** APPROVED needs the effective issue commitment on this sheet's version: a `GateDecision` that is approved, commits `issue` on that version and names a human approver (any channel but `auto`). "Effective" means the latest such decision that no other decision supersedes. Its `commits.basis` must also equal the sealed version's exact basis, because a decision satisfies a commitment only for the basis it names (`contracts/record/decision.tsp`, `commits`). The approval person and the date of issue then come from that decision. Anything else gives DRAFT, `NOT APPROVED` and the draft date, including a valid decision on another basis. Enums are compared by value, so a decision built without validation can't pass.
- **Output.** `sheet.pdf` is PDF/A-3a with PDF/UA-1, with `sheet.json` attached (D-34). The document date is the date of issue, so the PDF carries no wall-clock time. `sheet.png` is at 150 ppi. Each view's SVG and `sheet.typ` are written beside them. The render writes into a staging folder and renames it to the new folder only after every step passes.
- **In a drawing set.** A sheet from this layer is a Typst document, so the set includes it directly and its text stays text. TechDraw sheets still enter as SVG (D-34).

## Piece 4: the checks

Each check reads the painted list, never the layout's intentions. The placed records say only which annotation goes with which feature and dimension. Where each one is, and what each text reads, comes from the painted primitives. Each finding has a stable code.

**The overlap lint** refuses:

- a text or frame over another annotation's text or frame (`overlap.annotation`);
- a text or frame over view geometry (`overlap.geometry`);
- a text or frame that any annotation line crosses (`overlap.line`);
- a dimension line across the view (`overlap.dimension_line`);
- anything outside the frame or on the title block (`sheet.outside`);
- two views closer than 5 mm (`overlap.view`).

The lint compares painted extents: a text's box, a frame's box with half its stroke outside it, and a line's centreline with half its width on each side. A view edge is 0.5 mm wide and a hidden edge 0.25 mm. A 0.5 mm outline whose centreline runs 0.1 mm outside a 0.35 mm frame is therefore an overlap.

**The extension-line check** holds each gap and overshoot to ±0.1 mm. It refuses:

- a gap from the feature other than 1 mm (`extension.gap`);
- an overshoot past the dimension line other than 2 mm (`extension.overshoot`);
- a line that is not square to the dimension line (`extension.angle`);
- a start that is not on the feature's edge or axis (`extension.detached`);
- a line that lies on the part outline (`extension.on_outline`);
- a line whose run misses the painted dimension line, even when its gap and overshoot are right against the dimension line's supporting line (`extension.off_dimension`).

**The frame-attachment check** refuses:

- a frame on a feature of size that is not painted directly beneath the painted value of that feature's size dimension, or that has no painted shoulder of that dimension's leader beneath it (`frame.detached`);
- such a frame with a painted leader of its own (`frame.leader`);
- a frame on a surface whose leader ends off the surface's edge or inside a hole (`frame.leader_target`).

**The title-block check** reads the texts as painted in the title block. It refuses:

- a blank value, or one of the placeholder words and template defaults it lists, such as MECHANICAL PROJECT (`title.placeholder`). The legal owner is the one field a draft may leave blank;
- an APPROVED sheet whose record has no `identity.legal_owner` (`title.legal_owner`);
- a status, approver or date that gate state doesn't back (`title.unbacked`);
- an approval word in any other field (`title.unbacked`);
- a value that overflows its cell (`title.overflow`). A value is shrunk first, down the ISO 3098-0 heights to 1.8 mm, then wrapped at a space onto two lines. The size is the font's em, not a measured capital height. The fit and the measure are `benchhand_provider.sheet_text`'s, which the core's record checks share: they refuse a record value that fits neither way where it is written (`drawing.cell_unfit`), so this check is the last guard. A text is sent in normalization form C, and only the characters of `benchhand_provider.sheet_glyphs` are painted, each one cell wide; the table is generated from the Typst wheel's DejaVu Sans Mono (`task sheet-glyphs`), and the core refuses any other character at input (`drawing.text_unsupported`).

Touching is not overlapping: each painted extent shrinks by 0.05 mm before each test. Extension and leader lines may cross a view, as in the prototype's layout check (`reference/skills/cad-drawings/tests/test_part_drawings.py`, `AnnotationClasses`). Text, frames and dimension lines may not.

The checks cover spike `bhn-x2k3s`'s defects:

- **a (missing glyphs):** the vector symbols and the PDF/A glyph gate;
- **b (extension lines):** the extension-line check;
- **c (collisions):** the overlap lint, which also catches a frame over the part outline, the case that `sheet.lint()` missed;
- **d (leaders into the hole centre):** the frame-attachment check;
- **e (APPROVED placeholders):** the title-block check;
- **f (manual placement, free-text scale):** the sheet-size fallback and the scale taken from the record. Placement is still manual (see Follow-up work).

## Piece 5: what TechDraw keeps

Sections with material hatch, detail views and `bind` mode stay in the freecad provider (D-18, lane 5 §4.3). A drawing comes from one path or the other, never both. At this commit the layer refuses a `section` or `detail` view. The router (follow-up 8) will send such a drawing to TechDraw. Keynoted section details (plan section 11) stay on TechDraw too.

## The spike

`research/drawing-layer/` has its own `pyproject.toml` and `uv.lock`, with build123d 0.14.0, the typst 0.15.2 wheel and the generated `benchhand-contracts` from this checkout. Run it like this:

```sh
cd research/drawing-layer
uv run python -m drawing_layer /tmp/sheet
uv run python -m drawing_layer /tmp/approved --decisions fixtures/bracket/issue-decisions.yaml  # APPROVED, with the fixture's legal owner
```

The spike's tests were removed once the layer was ported (ADR-0029); the drawing tests now live in `providers/kernel/tests/kernel/test_drawing.py`. The test results below were measured with the spike's tests.

The study bracket is t 2 mm, inner bend radius 2 mm, 40 × 30 × 20 mm outside, with one ⌀6 hole; its volume is 2611.9469 mm³. Its record, `fixtures/bracket/part.yaml`, validates against the generated `Part` model. `product.yaml` holds the general tolerance and the drawing defaults, validated by `ProductDrawing`. The sheet carries:

- front, top and right views at 2:1, first angle;
- dimensions 40, 30, 2, 2 and 20;
- ⌀6 with the position frame ⌀0.1 | A | B | C beneath it, and the basic 25 and 10;
- datums A, B and C;
- a flatness frame on A;
- Ra 3.2 removal required;
- notes;
- the title block.

The record's first size, A4, can't hold the layout, so the sheet is A3.

Results on macOS arm64, 2026-12-16:

- All four checks pass on the bracket. Every extension line has a gap of 1.000 mm and an overshoot of 2.000 mm.
- Separate processes write the same bytes, with `PYTHONHASHSEED` 0 and 42, TZ UTC and Pacific/Auckland, and different working folders. The draft's sha256 values begin `1b24a707c09c7c10` for the PDF and `5b243b933d576e26` for the PNG. The fixture's issue decision gives an APPROVED sheet, whose values begin `863e5a75e072419b` for the PDF and `3affa10e29dcaa41` for the PNG. Without `identity.legal_owner` in the record, that APPROVED sheet is refused with `title.legal_owner`.
- A cold run takes 4 to 8 s, most of it importing build123d.
- 35 tests pass. Each check passes on the bracket and fails on a built defect. The defects follow spike `bhn-x2k3s` and the first review of this note:
  - an extension-line stub that ends short of the dimension line, a line on the outline, and a witness with the right gap and overshoot that misses the finite dimension line;
  - a frame on its own leader into the hole's centre, a frame painted away from its size dimension, and a size dimension painted without its shoulder;
  - a 0.5 mm outline that paints into a 0.35 mm frame;
  - a position frame without its basic location dimensions;
  - APPROVED with no decision, APPROVED painted over a DRAFT, a placeholder, an `auto` approval, a decision on another version and a decision on another basis;
  - a glyph the font lacks.
- The negative tests of the frame and title checks change the painted primitives, not only the placed records.
- Other tests cover two runs in separate processes and the PDF/A-3a and UA-1 markers with the attached JSON. They also cover a text that Typst measures otherwise than the checks.

What the spike stands in for:

- **The feature table** (`bracket.py`) resolves the record's ids. The kernel provider's feature resolution is not built, so the spike checks that each id names real faces.
- **The layout hints** give the side, the tier and the leader angle of each annotation. The record has no placement, and the hints are not record data.
- **The sealed version's basis** is the sha256 of the fixture part record (`render.fixture_basis`), and the fixture decision commits that hash. The spike reads no sealed version.
- **The spike does not judge whether a commitment is stale.** The engine derives that (product record, `flow.commitments`). A stale issue commitment would still show APPROVED until the layer reads the engine's derived state.

Known gaps in the spike's output:

- DejaVu Sans Mono draws a dotted zero, which ISO 3098 lettering doesn't have.
- An extension line to an axis starts 1 mm off the circle. ISO practice often extends the centre line instead.
- The frame sits beneath the ⌀6 value, with the leader's shoulder under the frame. This placement follows ISO 1101 as recalled; nobody has checked it against the standard's text.

## Borrowed from build123d-techdraw

build123d-techdraw 0.11.0 (Tomasz Szuba, Apache-2.0, https://github.com/szubster/build123d-techdraw) supplied these ideas. They were reimplemented here, and no code was copied:

- refuse a datum on a form tolerance (`gdt.py`);
- a sheet lint with named finding codes (`sheet.lint()`, `OVERLAP_ANNOTATION`);
- the ISO 7200 field set and the first-angle symbol with its circles on the left (`title_block.py`, `symbols.py`);
- the A-size sheet with a filing margin (`SheetSize`).

## Follow-up work

These are not built. Each needs its own bead:

1. **Contracts:** the painter message (`sheet.json`) as TypeSpec under `contracts/`, validated at runtime, before any of the layer enters `packages/` (ADR-0017). Then the annotation model as a contract shape, and `material_condition` on `geometric_tolerance` and its datum references.
2. **The kernel feature resolution** that replaces the spike's table.
3. **An automatic placer** that replaces the layout hints. It tries candidate sides and tiers until the overlap lint passes.
4. **ISO 286 fit text on size dimensions**, from the ported fit data.
5. **The production font:** Osifont after the D-34 font check, with widths from Typst's measure, and veraPDF on the golden sheets.
6. **Linux byte parity** for the sheet. It has been checked on macOS arm64 only.
7. **Gate state from the engine's derived commitments**, including staleness, instead of the raw decisions.
8. **The router** that sends section and detail drawings to TechDraw, and the ISO 5457 grid reference system.

## Assumptions taken fail-closed

Nobody could be asked during the spike. Each choice below is the smallest one that never claims too much. All are open for the owner's review:

- the legal owner is blank when the record has no `identity.legal_owner`. A draft may show it blank, and an APPROVED sheet is refused;
- creator is `benchhand`, the program that drew the sheet, never a person;
- the status reads APPROVED or DRAFT, and only an approved `issue` commitment on the same version and the same basis gives APPROVED; a `freeze` doesn't;
- the spike refuses `scale: auto` and draws stated scales only;
- an `open` surface texture is refused, because a sheet with no texture indication would claim more than the record says.
