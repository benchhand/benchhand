// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A part's [drawing] table in parts/<PN>/part.toml, and the product's [drawing] defaults in benchhand.toml
// (design-v8.7 §2, §10 Part sheets; bead bhn-hdcaj.11, M4.11). The fields are those of the record's drawing block in
// part.yaml and product.yaml, in TOML, so each definition is the record's (record/drawing.tsp). The part's table
// leaves out the record's manufacturing block, which no part sheet reads.

import "@typespec/json-schema";
import "../record/drawing.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/drawing/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `project/drawing.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §2, §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). A definitions-only contract: `ProjectPartDrawing` is a part's `[drawing]` table, the record's `part_drawing` without its `manufacturing` block, and `ProjectProductDrawing` is `benchhand.toml`'s `[drawing]`, the record's `product_drawing`. Each field is the record's own definition, referred to and not copied. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Drawing;

/** Provisional: the drawing tables of a project. A definitions-only contract: part.toml's [drawing] is ProjectPartDrawing and benchhand.toml's is ProjectProductDrawing */
@summary("ProjectDrawing")
@id("https://benchhand.dev/contracts/project/drawing.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
union ProjectDrawing {
  unknown,
}

/** A part's [drawing] table: type, tolerance_policy, datum_features, coordinate_frame, views, features, dimensions, geometric_tolerances, edges, surface_texture, notes and sheet, each as the record's part drawing states it (design-v8.7 §2). The record says what to dimension, never a value: every value is measured on the part's STEP. Feature ids name the features of the part's features.json, which the sheet resolves (drawing.feature_unknown) */
model ProjectPartDrawing {
  ...OmitProperties<Records.Drawing.part_drawing, "manufacturing" | "edges">;

  /** The general indication of the edges of undefined shape (ISO 13715:2017 §4.5.4), as the record's */
  @extension(
    "allOf",
    #[
      #{ $ref: "../record/drawing.schema.json#/$defs/edges" },
      #{ required: #["external", "internal"] }
    ]
  )
  edges?: unknown;
}

/** The product's [drawing] defaults in benchhand.toml: the projection method, the standards, the default sheet sizes and the tolerance policies, with the general one the title block names (design-v8.7 §10 Part sheets, Title block) */
model ProjectProductDrawing {
  ...OmitProperties<Records.Drawing.product_drawing, "default_sheet">;

  /** The sheet sizes, orientation and scale a part's [drawing] takes when its own sheet table leaves them out */
  @extension(
    "allOf",
    #[
      #{ $ref: "../record/drawing.schema.json#/$defs/sheet" },
      #{ required: #["sizes"] }
    ]
  )
  default_sheet: unknown;
}

@@example(
  ProjectDrawing,
  #{
    type: "detail",
    views: #[#{ id: "front", kind: "orthographic", normal_to: "front_face" }],
    dimensions: #[
      #{
        id: "width",
        operation: "width",
        features: #["front_face", "back_face"],
      }
    ],
    sheet: #{ sizes: #["A4", "A3"], scale: "2:1" },
  }
);
