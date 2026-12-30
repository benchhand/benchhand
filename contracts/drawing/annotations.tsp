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
@extension(
  "x-history",
  #[
    #{
      version: "0.7.0",
      note: """
        `drawing/annotations.schema.json` 0.7.0 lets `AnnotationFrame.characteristic` be `profile_surface` (bead `bhn-hdcaj.36`, batch G, the lead's ruling D6): a profile of a surface whose true profile the 3D model defines. The sheet draws one frame on each surface the tolerance controls, so `frames` holds one entry per surface, each with its own `id` (`<tolerance>_on_<feature>`) and `feature`, the surface. Migration note: none: an annotation model that 0.6.0 accepted still validates, and a consumer that matches on the characteristic meets one more value.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `drawing/annotations.schema.json` 0.6.0 lets `AnnotationFrame.characteristic` be `perpendicularity` or `coaxiality` (bead `bhn-hdcaj.36`, batch C): a part sheet draws a perpendicularity frame on a bore's or shaft's axis to one datum plane, and a coaxiality frame on one to one datum axis, each with a cylindrical zone, beneath the feature's diameter. Migration note: none: an annotation model that 0.5.0 accepted still validates, and a consumer that matches on the characteristic meets two more values.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `drawing/annotations.schema.json` 0.5.0 lets `AnnotationDimension.operation` be `location` (bead `bhn-hdcaj.36`, batch D): the distance of one plane feature from the coordinate frame's origin plane parallel to it, which a part sheet draws as a linear dimension between the two planes. Its `features` list the record's one plane. Migration note: none: an annotation model that 0.4.0 accepted still validates, and a consumer that matches on the operation meets one more value.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `drawing/annotations.schema.json` 0.4.0 lets `AnnotationDimension.operation` be `depth` (design-v8.8 §M6.4c, bead `bhn-bn3w.9.13`): a depth between two parallel planes, measured along their normal, which a part sheet draws in an orthographic or section view that sees both planes edge-on. Migration note: none: an annotation model that 0.3.0 accepted still validates.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `drawing/annotations.schema.json` 0.3.0 lets `AnnotationFrame.characteristic` be `circular_runout` (M6.4b, bead `bhn-bn3w.9.12`): a part sheet draws a circular runout frame on a bore or shaft, measured about an axis datum, beside `position` and `flatness`. Migration note: none: an annotation model that 0.2.0 accepted still validates, and a consumer that matches on the characteristic meets one more value.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `drawing/annotations.schema.json` 0.2.0 lets `AnnotationDimension.features` list up to 1,024 features, the most a part's `features.json` entry holds, where 0.1.0 allowed two (M6.4a, bead `bhn-bn3w.9.11`): a radius with `count` states the equal radii of every feature it lists once, as `2x R3`. Migration note: none: an annotation model that 0.1.0 accepted still validates.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `drawing/annotations.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). Its root, `DrawingAnnotations`, is a part sheet's annotation model: the `dimensions`, each with the value measured on the part's STEP and whether it is basic, a diameter or a radius among them, the tolerance `frames`, the `datums`, the optional general `texture`, the optional `edges` (the record's ISO 13715 limits and the indication painted from them) and the `notes`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Drawing.Annotations;

/** Provisional: the annotations of one part sheet. Each dimension's value is measured on the part's STEP, never stated by the record; a basic dimension locates a position-toleranced feature from a datum of its frame and is drawn boxed. The object is closed (design-v8.7 §10 Part sheets) */
@summary("DrawingAnnotations")
@id("https://benchhand.dev/contracts/drawing/annotations.schema.json")
@extension("x-version", "0.7.0")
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

  /** The general indication of the edges of undefined shape (ISO 13715), when the record states one */
  edges?: AnnotationEdges;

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
    | "diameter"
    | "radius"
    | "depth"
    | "location";

  /** The features it measures, as the record names them: one or two, or for a radius with count every feature whose radius it states; a location names its one plane, measured from the origin plane parallel to it, and a thickness from a blind bore names the bore, measured from its floor */
  @minItems(1)
  @maxItems(1024)
  features: Drawing.Sheet.SheetSlug[];

  /** The value measured on the part's STEP, in mm */
  @minValue(0)
  value_mm: float64;

  basic: boolean;

  /** The value as painted, such as 40, ⌀6 or R2 */
  @minLength(1)
  @maxLength(32)
  text: string;
}

model AnnotationFrame {
  /** The tolerance's id; for a profile of a surface, the id of its frame on one surface, `<tolerance>_on_<feature>` */
  id: Drawing.Sheet.SheetSlug;

  characteristic:
    | "position"
    | "flatness"
    | "circular_runout"
    | "perpendicularity"
    | "coaxiality"
    | "profile_surface";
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

/** ISO 13715 edge size limits [lower, upper] in mm, as the record states them */
@minItems(2)
@maxItems(2)
model AnnotationEdgeLimits is float64[];

/** The edges' general indication: the record's external and internal limits, and the note that paints them */
model AnnotationEdges {
  external: AnnotationEdgeLimits;
  internal: AnnotationEdgeLimits;

  /** The indication as painted, such as Edges of undefined shape ISO 13715: external −0.3, internal +0.3. */
  @minLength(1)
  @maxLength(200)
  text: string;
}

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
    edges: #{
      external: #[-0.3, 0.0],
      internal: #[0.0, 0.3],
      text: "Edges of undefined shape ISO 13715: external −0.3, internal +0.3.",
    },
    notes: #["Remove burrs; edges per ISO 13715."],
  }
);
@@example(
  DrawingAnnotations,
  #{
    format: "benchhand.annotations/1",
    dimensions: #[],
    frames: #[
      #{
        id: "form_profile_on_neck_transition",
        characteristic: "profile_surface",
        feature: "neck_transition",
        zone_mm: 0.4,
        zone: "0.4",
        datums: #["A", "B", "C"],
      },
      #{
        id: "form_profile_on_shade_profile",
        characteristic: "profile_surface",
        feature: "shade_profile",
        zone_mm: 0.4,
        zone: "0.4",
        datums: #["A", "B", "C"],
      }
    ],
    datums: #[
      #{ label: "A", feature: "knuckle_seating_face" },
      #{ label: "B", feature: "seat" },
      #{ label: "C", feature: "cap" }
    ],
    notes: #[],
  }
);
