// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A part sheet's annotation model (design-v8.7 §10 Part sheets; ADR-0029 consequences; bead bhn-hdcaj.11, M4.11):
// what the part's [drawing] table asks the sheet to show, with every value measured on the part's STEP. draw_sheet
// returns it beside the painted list, and the reconciliation check holds the list to it.

import "@typespec/json-schema";
import "./sheet.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/drawing/annotations/")
namespace Drawing.Annotations;

/** Provisional: the annotations of one part sheet. Each dimension's value is measured on the part's STEP, never stated by the record; a basic dimension locates a position-toleranced feature from a datum of its frame and is drawn boxed. The object is closed (design-v8.7 §10 Part sheets) */
@summary("DrawingAnnotations")
@id("https://benchhand.dev/contracts/drawing/annotations.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model DrawingAnnotations {
  format: "benchhand.annotations/1";

  @maxItems(1000)
  dimensions: AnnotationDimension[];

  @maxItems(1000)
  frames: AnnotationFrame[];

  @maxItems(26)
  datums: AnnotationDatum[];

  /** The general surface texture, when the record states one */
  texture?: AnnotationTexture;

  /** The record's notes, in order; the sheet numbers them after "Dimensions in mm." */
  @maxItems(100)
  notes: AnnotationNote[];
}

model AnnotationDimension {
  id: Drawing.Sheet.SheetSlug;
  operation:
    | "plane_separation"
    | "thickness"
    | "width"
    | "length"
    | "axis_distance"
    | "diameter";

  @minItems(1)
  @maxItems(2)
  features: Drawing.Sheet.SheetSlug[];

  /** The value measured on the part's STEP, in mm */
  @minValue(0)
  value_mm: float64;

  basic: boolean;

  /** The value as painted, such as 40 or ⌀6 */
  @minLength(1)
  @maxLength(32)
  text: string;
}

model AnnotationFrame {
  id: Drawing.Sheet.SheetSlug;
  characteristic: "position" | "flatness";
  feature: Drawing.Sheet.SheetSlug;

  @minValueExclusive(0)
  zone_mm: float64;

  /** The zone as painted, with ⌀ for a cylindrical zone */
  @minLength(1)
  @maxLength(32)
  zone: string;

  /** The datum reference frame, in order; none on a form tolerance */
  @maxItems(3)
  datums: AnnotationDatumLabel[];
}

model AnnotationDatum {
  label: AnnotationDatumLabel;
  feature: Drawing.Sheet.SheetSlug;
}

@pattern("^[A-HJ-NPR-Z]{1,2}$")
scalar AnnotationDatumLabel extends string;

model AnnotationTexture {
  parameter: "Ra" | "Rz";

  @minValueExclusive(0)
  limit_um: float64;

  process: "any" | "removal_required" | "removal_prohibited";
}

@minLength(1)
@maxLength(500)
scalar AnnotationNote extends string;

@@example(
  DrawingAnnotations,
  #{
    format: "benchhand.annotations/1",
    dimensions: #[
      #{
        id: "hole_location_x",
        operation: "axis_distance",
        features: #["upright_outer_face", "hole"],
        value_mm: 25.0,
        basic: true,
        text: "25",
      }
    ],
    frames: #[
      #{
        id: "hole_position",
        characteristic: "position",
        feature: "hole",
        zone_mm: 0.1,
        zone: "⌀0.1",
        datums: #["A", "B", "C"],
      }
    ],
    datums: #[#{ label: "A", feature: "base_bottom_face" }],
    texture: #{ parameter: "Ra", limit_um: 3.2, process: "removal_required" },
    notes: #["Inside bend radius R2, outside R4."],
  }
);
