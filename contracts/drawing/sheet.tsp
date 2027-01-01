// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A part sheet's painted list, sheet.json (design-v8.7 §10 Part sheets; ADR-0029 decision 3; bead bhn-hdcaj.11,
// M4.11): a flat list of lines, polygons, circles, rectangles and texts in sheet millimetres, with the view images
// and the title block fields. The kernel's draw_sheet writes it, the four fatal checks read it, and the core's
// painter paints it and nothing else (M4.12). The origin is the sheet's top-left corner and y runs down.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}drawing/sheet/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `drawing/sheet.schema.json` 0.5.0 adds drawings of several sheets (design-v8.8 §M6.4d; bead `bhn-ap1t7`). `DrawingSheet` gains the optional `sheets`, one `SheetFurther` for each sheet after the first, in order: its `number`, from 2, its title block `fields`, whose Sheet field reads `n/m`, and its own `views`, `details`, `items` and `sections`, each as `DrawingSheet` holds them for sheet 1, on a page of the same `page` size at the same `scale`. The top level stays sheet 1, with the principal view. A view's reference arrow or a section's cutting plane may stand on a view of another sheet. The change is minor, because `sheets` is optional. Migration note: additive over 0.4.1; a 0.4.1 sheet is a valid 0.5.0 sheet of one page, and a reader that ignores `sheets` paints sheet 1 alone.
        """,
    },
    #{
      version: "0.4.1",
      note: """
        `drawing/sheet.schema.json` 0.4.1 changes a description only (design-v8.8 §M6.4d; bead `bhn-bn3w.9.14`). `SheetView.beside` `rear` names the view `opposite` the principal view wherever it stands: right of every other view, in the principal's row, or, when that row doesn't fit the sheet, packed below the other views, which keep their projected places. A rear view packed below is lettered as ISO 5456-2's reference arrangement asks: a filled polygon and a line of role `arrow` on another orthographic view, pointing the way the rear view is seen, with its letter beside it, and the same letter over the rear view, both texts of role `label`, all owned by `view_<id>`. The change is a patch, because no shape changes. Migration note: none; a reader that places a `rear` view by its `origin` and `box` already places it.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `drawing/sheet.schema.json` 0.4.0 lets `SheetView.beside` be `rear`, for the view `opposite` the principal view (design-v8.7 §10 Part sheets; M4.15b; bug `bhn-b3skz`). The drawing layer has placed that view right of every other view since M4.15b, in both projection methods, but the contract left `rear` out, so `draw_sheet` refused the sheet it had drawn. The change is minor, because it adds an enum value. Migration note: additive over 0.3.0; a 0.3.0 sheet is a valid 0.4.0 sheet, and a reader that switches on `beside` must place `rear` too.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `drawing/sheet.schema.json` 0.3.0 adds section views on part sheets (design-v8.7 §10 Part sheets; M4.13, bead `bhn-hdcaj.13`). `DrawingSheet` gains the optional `sections`, one `SheetSection` per section view (defined in `drawing/section.tsp`: its view and parent view ids, its letter, its cutting plane and its cut faces' loops in sheet millimetres). `SheetRole` gains `hatch` (a cut face's lining or solid fill) and `section` (the cutting-plane line, its arrows and letters, and the view's label), and `SheetView.beside` gains `section` for a view placed clear of the others. The change is minor, because `sections` is optional. Migration note: additive over 0.2.0; a 0.2.0 sheet, with or without detail views, is a valid 0.3.0 sheet, and a reader that ignores `sections` still paints every item and view.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `drawing/sheet.schema.json` 0.2.0 adds detail views (design-v8.7 §10 Part sheets, Detail views; M4.14, bead `bhn-hdcaj.14`). `DrawingSheet` gains the optional `details`, one `SheetDetail` for each detail view: the view's id, its parent view, the feature it enlarges, its letter and its scale. A detail view is one of `views` with `beside` `detail`, whose `svg` is clipped to the detail's circle, and the parent view holds the circle as an item with role `detail`, with the letter as a text of the same role. `SheetRole` gains `detail`, and `label` now also names a detail view's label, such as `B (5:1)`. The change is minor, because `details` is optional and a `0.1.0` sheet holds no detail view. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `drawing/sheet.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §10 Part sheets; ADR-0029 decision 3; M4.11, bead `bhn-hdcaj.11`). Its root, `DrawingSheet`, is a part sheet's painted list, `sheet.json`: `format` `benchhand.sheet/1`, the `pn`, the `page` (an ISO A size in landscape), the `scale`, the `projection`, the `font`, the title block `fields`, 1 to 16 `views` (each with its directions, its origin, the sheet box of its image and the `svg` of its edges, at most 4 MiB) and at most 20,000 `items`, each a line, polygon, circle, rectangle or text in sheet millimetres with its `role` and `owner`. `SheetFinding` is a finding that refused a sheet. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Drawing.Sheet;

/** Provisional: one part sheet's painted list. Every length is in sheet millimetres, from the sheet's top-left corner with y down. Each item names its role and the annotation that owns it, so a check reads where a thing is painted, never where the layout meant it to be. The object is closed (design-v8.7 §10 Part sheets) */
@summary("DrawingSheet")
@id("${ID_PREFIX}drawing/sheet.schema.json")
@extension("x-version", "0.5.0")
@extension("x-status", "provisional")
model DrawingSheet {
  format: "benchhand.sheet/1";
  pn: SheetPartNumber;
  page: SheetPage;

  /** The scale every view but a detail view is drawn at, as n:d */
  scale: SheetScale;

  `projection`: "first_angle" | "third_angle";

  /** The font every text is set in. Each glyph advances 1233/2048 em and a line is 1 em tall, so the layout knows every text box */
  font: "DejaVu Sans Mono";

  /** The ISO 7200 title block fields, in the order they are painted */
  @minItems(1)
  @maxItems(32)
  fields: SheetField[];

  /** The views on sheet 1, the principal view first */
  @minItems(1)
  @maxItems(16)
  views: SheetView[];

  /** One entry for each detail view in views, in view order; omitted when the sheet has none */
  @maxItems(15)
  details?: SheetDetail[];

  /** What is painted over the views: annotations first, then the border and the title block */
  @maxItems(20000)
  items: SheetItem[];

  /** The section views, in view order; omitted when the sheet has none. Each also has its entry in `views` */
  @maxItems(16)
  sections?: SheetSection[];

  /** The drawing's further sheets, sheet 2 on, in order; omitted for a drawing of one sheet. Each is painted on a page of `page`'s size at `scale`, with its own border and title block */
  @minItems(1)
  @maxItems(15)
  sheets?: SheetFurther[];
}

/** One sheet after the first of a drawing of several: its number, its title block fields, and its views and items as `DrawingSheet` holds sheet 1's, in sheet millimetres from its own page's top-left corner. Sheet 1 holds the notes and the general surface texture */
model SheetFurther {
  /** The sheet's number, one more than the sheet before it */
  @minValue(2)
  @maxValue(16)
  number: int32;

  /** The ISO 7200 title block fields, in the order they are painted; the Sheet field reads `n/m` */
  @minItems(1)
  @maxItems(32)
  fields: SheetField[];

  /** The views on this sheet, in view order */
  @minItems(1)
  @maxItems(16)
  views: SheetView[];

  /** One entry for each detail view in views, in view order; omitted when the sheet has none */
  @maxItems(15)
  details?: SheetDetail[];

  /** What is painted over the views: annotations first, then the border and the title block */
  @maxItems(20000)
  items: SheetItem[];

  /** The section views on this sheet, in view order; omitted when it has none. Each also has its entry in `views` */
  @maxItems(16)
  sections?: SheetSection[];
}

/** A part number, as the kernel build names it */
@pattern("^[A-Z0-9][A-Z0-9-]{1,31}$")
scalar SheetPartNumber extends string;

@pattern("^[1-9][0-9]*:[1-9][0-9]*$")
scalar SheetScale extends string;

/** An ISO 216 sheet in landscape */
model SheetPage {
  size: "A4" | "A3" | "A2" | "A1" | "A0";

  @minValueExclusive(0)
  width_mm: float64;

  @minValueExclusive(0)
  height_mm: float64;
}

/** One title block field: its key, the label painted above it and its value, which may be blank only for the legal owner */
model SheetField {
  key: SheetFieldKey;

  @minLength(1)
  @maxLength(64)
  label: string;

  @maxLength(200)
  value: string;
}

union SheetFieldKey {
  "legal_owner",
  "creator",
  "approval_person",
  "document_type",
  "document_status",
  "date_of_issue",
  "title",
  "identification_number",
  "revision",
  "material",
  "finish",
  "general_tolerances",
  "language",
  "sheet",
  "scale",
}

/** One orthographic view: its id, where it sits beside the principal view, the model directions it looks along and up, the sheet position of the model origin, and the SVG of its visible and hidden edges with the sheet box that image fills */
model SheetView {
  id: SheetSlug;

  /** Where the view sits beside the principal view. `rear`, the view opposite the principal, sits right of every other view in the principal's row, or, when that row doesn't fit the sheet, below the other views, lettered with a reference arrow of role `arrow` on another view and its letter, of role `label`, there and over it, all owned by `view_<id>` */
  beside:
    | "principal"
    | "above"
    | "below"
    | "left"
    | "right"
    | "detail"
    | "section"
    | "rear";

  /** From the part toward the viewer, a unit vector in the coordinates of the part's STEP */
  direction: SheetVec3;

  /** The model direction that points up the sheet, a unit vector */
  up: SheetVec3;

  origin_mm: SheetPoint;
  box: SheetBox;

  /** ExportSVG's drawing of the view: visible edges 0.5 mm wide, hidden edges 0.25 mm and dashed */
  @minLength(1)
  @maxLength(4194304)
  svg: string;
}

/** A detail view of the part sheet (design-v8.7 §10 Part sheets, Detail views): the region round `feature` in its `parent` view, drawn again at `scale` and clipped to the circle that the parent view paints with `letter`. The view's label reads `letter (scale)`, such as B (5:1) */
model SheetDetail {
  /** The id of the detail view in `views` */
  view: SheetSlug;

  /** The id of the view that holds the detail's circle */
  parent: SheetSlug;

  /** The feature id of the part that the circle holds */
  feature: SheetSlug;

  /** The capital letter that names the detail, never I, O or Q */
  letter: SheetLetter;

  /** The scale the detail view is drawn at, as n:d */
  scale: SheetScale;
}

@pattern("^[A-HJ-NP-PR-Z]$")
scalar SheetLetter extends string;

/** An id of a view, an annotation or a feature: lower_snake_case, at most 64 characters */
@minLength(1)
@maxLength(64)
@pattern("^[a-z][a-z0-9_]*$")
scalar SheetSlug extends string;

@minItems(3)
@maxItems(3)
model SheetVec3 is float64[];

/** A point [x, y] on the sheet, in mm */
@minItems(2)
@maxItems(2)
model SheetPoint is float64[];

/** A box on the sheet, in mm: x0 <= x1 and y0 <= y1 */
model SheetBox {
  x0: float64;
  y0: float64;
  x1: float64;
  y1: float64;
}

/** One painted item */
@oneOf
union SheetItem {
  SheetLine,
  SheetPolygon,
  SheetCircle,
  SheetRect,
  SheetText,
}

/** What a painted item is for. dimension, extension, leader, centre and arrow belong to a dimension or a leader; frame, symbol and value to a tolerance or datum frame or a dimension's value; basic is a basic dimension's box; datum a datum triangle; texture and note the general texture and the notes; detail a detail view's circle and its letter on the parent view; furniture, cell and label the border and the title block, and label also a detail view's label; hatch a section view's lining or solid fill, and section its cutting-plane line, arrows and letters and its label */
union SheetRole {
  "dimension",
  "extension",
  "leader",
  "centre",
  "arrow",
  "frame",
  "symbol",
  "value",
  "basic",
  "datum",
  "detail",
  "texture",
  "note",
  "furniture",
  "cell",
  "label",
  "hatch",
  "section",
}

/** The annotation or furniture an item belongs to, such as a dimension id, datum_A or title_block */
@minLength(1)
@maxLength(80)
@pattern("^[A-Za-z0-9_]+$")
scalar SheetOwner extends string;

/** A stroke width in mm */
@minValueExclusive(0)
@maxValue(5)
scalar SheetStroke extends float64;

model SheetLine {
  kind: "line";
  role: SheetRole;
  owner: SheetOwner;
  a: SheetPoint;
  b: SheetPoint;
  width_mm: SheetStroke;

  /** ISO 128-2: dashed or chain; omitted, continuous */
  dash?: "dashed" | "chain";
}

model SheetPolygon {
  kind: "polygon";
  role: SheetRole;
  owner: SheetOwner;

  @minItems(3)
  @maxItems(64)
  points: SheetPoint[];

  filled: boolean;
  width_mm: SheetStroke;
}

model SheetCircle {
  kind: "circle";
  role: SheetRole;
  owner: SheetOwner;
  centre: SheetPoint;

  @minValueExclusive(0)
  radius_mm: float64;

  width_mm: SheetStroke;
}

model SheetRect {
  kind: "rect";
  role: SheetRole;
  owner: SheetOwner;
  box: SheetBox;
  width_mm: SheetStroke;
}

/** A text whose box has its top-left corner where it is placed; a rotated text reads from the right */
model SheetText {
  kind: "text";
  role: SheetRole;
  owner: SheetOwner;

  @maxLength(200)
  text: string;

  @minValueExclusive(0)
  size_mm: float64;

  box: SheetBox;
  rotated: boolean;
}

/** A finding that refused a sheet: its stable code, such as drawing.feature_unknown or extension.gap, and a message that names the annotation */
model SheetFinding {
  @minLength(3)
  @maxLength(128)
  @pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$")
  code: string;

  @minLength(1)
  @maxLength(4000)
  message: string;
}

@@example(
  DrawingSheet,
  #{
    format: "benchhand.sheet/1",
    pn: "BRK-0001",
    page: #{ size: "A3", width_mm: 420.0, height_mm: 297.0 },
    scale: "2:1",
    `projection`: "first_angle",
    font: "DejaVu Sans Mono",
    fields: #[
      #{ key: "document_status", label: "Document status", value: "DRAFT" },
      #{ key: "approval_person", label: "Approved by", value: "NOT APPROVED" },
      #{ key: "legal_owner", label: "Legal owner", value: "" }
    ],
    views: #[
      #{
        id: "front",
        beside: "principal",
        direction: #[0.0, -1.0, 0.0],
        up: #[0.0, 0.0, 1.0],
        origin_mm: #[100.0, 120.0],
        box: #{ x0: 100.0, y0: 60.0, x1: 180.0, y1: 120.0 },
        svg: "<svg xmlns=\"http://www.w3.org/2000/svg\"/>",
      }
    ],
    items: #[
      #{
        kind: "line",
        role: "extension",
        owner: "length",
        a: #[100.0, 59.0],
        b: #[100.0, 48.0],
        width_mm: 0.25,
      },
      #{
        kind: "text",
        role: "value",
        owner: "length",
        text: "40",
        size_mm: 3.5,
        box: #{ x0: 137.9, y0: 45.7, x1: 142.1, y1: 49.2 },
        rotated: false,
      }
    ],
  }
);
@@example(
  SheetFinding,
  #{
    code: "drawing.sheet_too_small",
    message: "no sheet of A4 holds the views and annotations (180 x 150 mm)",
  }
);
