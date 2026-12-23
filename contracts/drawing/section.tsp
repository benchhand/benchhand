// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A section view on a part sheet (design-v8.7 §10 Part sheets, Section views [O24]; ADR-0029 decision 2 as amended;
// bead bhn-hdcaj.13, M4.13). The models share the namespace of drawing/sheet.tsp and so land in drawing/sheet.schema.json:
// a section's image is a SheetView, its lining, cutting-plane line, arrows, letters and label are SheetItem painted
// primitives (roles hatch and section), and these models hold what the section checks read beside them: the cutting
// plane and the cut faces' loops in sheet millimetres. Each lives in this file rather than in sheet.tsp so that a view
// kind of its own (detail views, M4.14) adds a file of its own.

import "@typespec/json-schema";
import "./sheet.tsp";

using TypeSpec.JsonSchema;

namespace Drawing.Sheet;

/** One section view: its view and its parent view's ids in `views`, its letter, its cutting plane in the coordinates of the part's STEP, and its cut faces. The view keeps the side of the part that lies behind the plane, seen along `plane.normal` from the removed side; the arrows on the parent view point the way the section is seen */
model SheetSection {
  /** The section's own entry in `views`, which holds the image of the kept side without hidden edges */
  view: SheetSlug;

  /** The view the cutting-plane line, arrows and letters are painted on: the first one that shows the plane edge-on */
  parent: SheetSlug;

  /** Letters run A, B, C in view order and skip I, O and Q, so the view is labelled "A-A" */
  letter: SheetSectionLetter;

  plane: SheetPlane;

  /** The faces the plane cuts in the part, the material the lining covers; at least one */
  @minItems(1)
  @maxItems(64)
  faces: SheetCutFace[];
}

/** A section's letter: A to Z without I, O and Q */
@pattern("^[A-HJ-NPR-Z]$")
scalar SheetSectionLetter extends string;

/** A cutting plane: a point on it and its unit normal, in the coordinates of the part's STEP, in mm */
model SheetPlane {
  origin_mm: SheetVec3;
  normal: SheetVec3;
}

/** One cut face: its outer loop first, then the loops of its own holes */
model SheetCutFace {
  @minItems(1)
  @maxItems(16)
  loops: SheetLoop[];
}

/** A closed loop of sheet points in sheet millimetres; the last point joins the first without repeating it */
@minItems(3)
@maxItems(2048)
model SheetLoop is SheetPoint[];
