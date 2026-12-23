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
@baseUri("https://benchhand.dev/contracts/drawing/sheet/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        Section views on part sheets (design-v8.7 §10 Part sheets; M4.13, bead `bhn-hdcaj.13`). `DrawingSheet` gains the optional `sections`, one `SheetSection` per section view (defined in `drawing/section.tsp`: its view and parent view ids, its letter, its cutting plane and its cut faces' loops in sheet millimetres). `SheetRole` gains `hatch` (a cut face's lining or solid fill) and `section` (the cutting-plane line, its arrows and letters, and the view's label), and `SheetView.beside` gains `section` for a view placed clear of the others. Migration note: additive; a sheet without a section view is unchanged, and a reader that ignores `sections` still paints every item and view.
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
@id("https://benchhand.dev/contracts/drawing/sheet.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model DrawingSheet {
  format: "benchhand.sheet/1";
  pn: SheetPartNumber;
  page: SheetPage;

  /** The scale every view is drawn at, as n:d */
  scale: SheetScale;

  `projection`: "first_angle" | "third_angle";

  /** The font every text is set in. Each glyph advances 1233/2048 em and a line is 1 em tall, so the layout knows every text box */
  font: "DejaVu Sans Mono";

  /** The ISO 7200 title block fields, in the order they are painted */
  @minItems(1)
  @maxItems(32)
  fields: SheetField[];

  /** The views, the principal view first */
  @minItems(1)
  @maxItems(16)
  views: SheetView[];

  /** What is painted over the views: annotations first, then the border and the title block */
  @maxItems(20000)
  items: SheetItem[];

  /** The section views, in view order; omitted when the sheet has none. Each also has its entry in `views` */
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
  beside: "principal" | "above" | "below" | "left" | "right" | "section";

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

/** What a painted item is for. dimension, extension, leader, centre and arrow belong to a dimension or a leader; frame, symbol and value to a tolerance or datum frame or a dimension's value; basic is a basic dimension's box; datum a datum triangle; texture and note the general texture and the notes; furniture, cell and label the border and the title block; hatch a section view's lining or solid fill, and section its cutting-plane line, arrows and letters and its label */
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
