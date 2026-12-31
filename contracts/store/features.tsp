// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A build's features.json, and what a model's drawing_features hook returns (design-v8.7 §2 Features, §3 Build tree;
// bead bhn-ni4ib.29). The kernel worker calls drawing_features(params, shape) while it holds the part's shape and
// writes the part's FeaturesDocument; the build's features.json holds every made part's entry. Meshing (§6, M3.15)
// and part sheets (§10, M4.11) read it: each resolves a feature id to the faces of the part's STEP that hold that
// id's witness points, and refuse an id with none (fea.feature_unknown, drawing.feature_unknown).

import "@typespec/json-schema";
import "../project/shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/features/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `store/features.schema.json` 0.3.0 adds `ribbed_bore` to `RecordFeatureKind`, and the optional `ribs`, a rib count from 1 to 1,024, to `RecordFeature` and `Feature` (bead `bhn-gaqnh`, design note bhn-7m48k sections 3 and 4). A `ribbed_bore` is a crush-rib hole: each of its patches has the region `tip`, `seat`, `flank` or `lead_in`, and it states `ribs`, which no other kind states. The kernel checks its geometry: its tips are cylinders of one axis and one radius, R_tip, that face it; its seats are cylinders on that axis of one radius, R_seat, larger than R_tip, that face it; its flanks are planes whose normal isn't along the axis, and its lead-ins cones about the axis that face it and hold no apex. Each flank and lead-in shares an edge with a tip, or with a lead-in that does, and lies wholly between R_tip and R_seat, to 1e-6 mm. Its tips, flanks and lead-ins, its *rib set*, fall into exactly `ribs` groups joined by shared edges. A table that fails any of these is `kernel.features_invalid`. A press fit reads a `ribbed_bore` by its rib set, and `fdm.min_feature` holds the rays that run from one face of the rib set to another against the rib limit, not the wall limit. The kernel writes `ribs` into the stored `Feature`. Migration note: none: a document or a table that 0.2.0 accepted still validates.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/features.schema.json` 0.2.0 adds `record` to `FeatureSource`, and `RecordFeatures`, the `[features]` table a `part.toml` of a part imported as STEP may state (bead `bhn-4umo9`, design note bhn-7m48k section 1). An imported part runs no `drawing_features` hook, so before this its entry held no feature and no press fit on it could resolve. Each `RecordFeature` holds a `kind`, one of `bore`, `shaft` and `plane_face`, and 1 to 4,096 `FeaturePatch`es; a table holds 1 to 1,024 features by lower_snake_case id. The kernel checks them as it checks a hook's, and more: each witness lies on exactly one face of the shape the part's STEP reads back as, with the patch's normal that face's outward normal and its `support_type` that face's surface type, and each kind's geometry holds. A `bore`'s faces are cylinders of one axis and one radius that face it, and its patches of region `lead_in` coaxial cones that face the axis, hold no apex, lie wholly outside that radius and share an edge with the bore or with such a lead-in. A `shaft`'s faces are cylinders and cones about one axis that face away from it, which at least one cylinder gives, and planes across that axis or along it that never face it. A `plane_face`'s faces are planes of one plane. A table that fails any of these is `kernel.features_invalid`. The checks hold the table to the shape the current STEP reads back as, not to the STEP it was written against: a STEP file replaced after its table was written fails when a witness, its normal, its support type or its kind no longer validates on it, and a replacement on which all of them still hold is read with the table. The kernel writes the features with `source` `record`. Migration note: a reader that matched `source` against `drawing_features` alone now also meets `record`; a document that 0.1.0 accepted still validates.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/features.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §2 Features, §3 Build tree; bead `bhn-ni4ib.29`). Its root, `FeaturesDocument`, is `features.json`: `format` `benchhand.features/1` and `parts`, at most 5,000 by part number as the kernel build names it, each a `PartFeatures` that holds at most 1,024 `Feature`s by lower_snake_case id. A part whose model has no `drawing_features` hook has an entry with no feature. A `Feature` holds its `kind`, its `source` (`drawing_features`), its `locator` and its optional `relations`. The `locator` holds 1 to 4,096 `patches`, each a face reference: a witness point on the face, the face's unit normal there, its surface type and an optional `region`, and up to 64 named `anchors`, each a point with an optional unit direction. Every point is in the coordinates of the part's STEP file, in mm. `DrawingFeaturesResult` is what the hook returns, wrapped as `{features}`: the prototype's feature locator, with its optional `frame`, which the document doesn't keep. The kernel writer checks what JSON Schema can't: each normal and direction is a unit vector within 1e-6, each relation names another feature of the same part, and each patch's witness point lies on exactly one face of the shape the part's STEP reads back as, within 1e-6 mm. It validates the hook's result, as JSON, against `DrawingFeaturesResult` first, so an optional member set to null is refused rather than dropped. A result that fails any of these is `kernel.features_invalid`, and no features file is written. `provider/protocol.schema.json` gives `KernelPartRequest.outputs` the optional `features` destination, so a request that the schema accepted before still validates. Migration note: none, because the contract is new and the destination optional.
        """,
    }
  ]
)
namespace Store.Features;

/** Provisional: features.json, the named features of a build's parts, by part number (design-v8.7 §2 Features, §3 Build tree). The kernel writes one such document for each part it builds, holding that part alone; the build's features.json holds the entries of all of them. A part whose model has no drawing_features hook has an entry with no feature, so an empty document is still valid. Every point and direction is in the coordinates of the part's STEP file, in mm */
@summary("FeaturesDocument")
@id("https://benchhand.dev/contracts/store/features.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model FeaturesDocument {
  format: "benchhand.features/1";

  /** The parts, by part number as the kernel build names it (KernelPartNumber), at most 5,000, that build's bound */
  @maxProperties(5000)
  @extension("propertyNames", #{ pattern: "^[A-Z0-9][A-Z0-9-]{1,31}$" })
  parts: Record<PartFeatures>;
}

/** One part's features, by feature id: at most 1,024, none when the model defines no drawing_features */
model PartFeatures {
  @maxProperties(1024)
  @extension("propertyNames", #{ maxLength: 64, pattern: "^[a-z][a-z0-9_]*$" })
  features: Record<Feature>;
}

/** A named feature: its kind, the hook it came from, where it is on the part's STEP, and how it relates to the part's other features */
model Feature {
  /** What the feature is, such as bore or plane_face */
  kind: FeatureSlug;

  source: FeatureSource;
  locator: FeatureLocator;
  relations?: FeatureRelations;

  /** A `ribbed_bore`'s rib count, as its part.toml [features] table states it (store/features 0.3.0) */
  ribs?: FeatureRibCount;
}

/** Where a feature came from: the model's drawing_features hook, or `record`, the part.toml [features] table of a part imported as STEP */
union FeatureSource {
  "drawing_features",
  "record",
}

/** Where a feature is on the part's STEP: a witness point on each face that carries it, and named points such as a bore's entry. A consumer finds the feature's faces as those that hold its witness points */
model FeatureLocator {
  /** One witness for each face of the feature, at least one and at most 4,096 */
  @minItems(1)
  @maxItems(4096)
  patches: FeaturePatch[];

  anchors?: FeatureAnchors;
}

/** A face reference: a point on the face, the face's unit outward normal there, and the type of its surface. The writer checks that the point lies on exactly one face of the part's STEP, within 1e-6 mm. region names a part of the feature, such as one cheek of a split bore */
model FeaturePatch {
  support_type: FeatureSupport;
  point_mm: Project.Shared.ProjectVec3;

  /** A unit vector: its length is within 1e-6 of 1, which the writer checks */
  normal: Project.Shared.ProjectVec3;

  region?: FeatureSlug;
}

/** The surface type of a face, as OCCT names it */
union FeatureSupport {
  "plane",
  "cylinder",
  "cone",
  "sphere",
  "torus",
  "bezier",
  "bspline",
  "revolution",
  "extrusion",
  "offset",
  "other",
}

/** A feature's named points, at most 64 */
@maxProperties(64)
@extension("propertyNames", #{ maxLength: 64, pattern: "^[a-z][a-z0-9_]*$" })
model FeatureAnchors is Record<FeatureAnchor>;

/** A point reference, with an optional unit direction, such as the axis a bore is entered along */
model FeatureAnchor {
  point_mm: Project.Shared.ProjectVec3;

  /** A unit vector: its length is within 1e-6 of 1, which the writer checks */
  direction?: Project.Shared.ProjectVec3;
}

/** A feature's relations, such as coaxial_with or perpendicular_to, each naming 1 to 64 other features of the same part: at most 16 relations. That each named feature is another of the part's features is the writer's check */
@maxProperties(16)
@extension("propertyNames", #{ maxLength: 64, pattern: "^[a-z][a-z0-9_]*$" })
model FeatureRelations is Record<FeatureTargets>;

@minItems(1)
@maxItems(64)
model FeatureTargets is FeatureSlug[];

/** A feature id, kind, region, anchor or relation name: lower_snake_case, at most 64 characters */
@minLength(1)
@maxLength(64)
@pattern("^[a-z][a-z0-9_]*$")
scalar FeatureSlug extends string;

/** The [features] table of the part.toml of a part imported as STEP, which runs no drawing_features hook: 1 to 1,024 features by id. A part with a model has no such table. The kernel checks each patch as it checks a hook's, that its support_type is its face's surface type, and that each kind's geometry holds, else the part fails with kernel.features_invalid (bead bhn-4umo9) */
@minProperties(1)
@maxProperties(1024)
@extension("propertyNames", #{ maxLength: 64, pattern: "^[a-z][a-z0-9_]*$" })
model RecordFeatures is Record<RecordFeature>;

/** One feature of a part.toml [features] table: its kind and a witness on each of its faces, in the coordinates of the part's STEP file, in mm. A `ribbed_bore` states its rib count, `ribs`, and no other kind does */
@extension(
  "if",
  #{ properties: #{ kind: #{ `const`: "ribbed_bore" } }, required: #["kind"] }
)
@extension("then", #{ required: #["ribs"] })
@extension("else", #{ not: #{ required: #["ribs"] } })
model RecordFeature {
  kind: RecordFeatureKind;

  @minItems(1)
  @maxItems(4096)
  patches: FeaturePatch[];

  /** A `ribbed_bore`'s rib count: its tips, flanks and lead-ins must fall into exactly this many groups joined by shared edges. There is no rib recogniser: the count is the author's, and the kernel holds the faces to it */
  ribs?: FeatureRibCount;
}

/** How many ribs a `ribbed_bore` has, 1 to 1,024 */
@minValue(1)
@maxValue(1024)
scalar FeatureRibCount extends integer;

/** The kinds a [features] table states, each with the geometry the kernel checks. `bore`: cylinders of one axis and one radius that face it, the hole's material outside, and its patches of region `lead_in` coaxial cones that face the axis, hold no apex, lie wholly outside that radius and share an edge with the bore or with such a lead-in, as an entry chamfer does. `shaft`: cylinders and cones about one axis, which at least one cylinder gives, that face away from it, and planes across that axis or along it that never face it, as a journal's flats do. `plane_face`: planes of one plane. `ribbed_bore` (store/features 0.3.0): a crush-rib hole whose every patch has the region `tip`, `seat`, `flank` or `lead_in`. Its tips are cylinders of one axis and one radius, R_tip, that face it; its seats cylinders on that axis of one radius, R_seat, over R_tip, that face it; its flanks planes whose normal isn't along the axis; its lead-ins cones about the axis that face it and hold no apex. Each flank and lead-in shares an edge with a tip, or with a lead-in that does, and lies wholly between R_tip and R_seat, and the tips, flanks and lead-ins fall into exactly `ribs` groups joined by shared edges */
union RecordFeatureKind {
  "bore",
  "shaft",
  "plane_face",
  "ribbed_bore",
}

/** What a model's drawing_features(params, shape) returns, wrapped by the kernel as `{features: <the result>}` before it is checked: at least one feature by id. The hook's frame, from the prototype's model_frame, names the coordinates the model builds in, which are the STEP's, so the document doesn't keep it. A result that breaks this shape, sets an optional member to null, holds a non-unit normal or direction, a relation to an unknown feature or to itself, or a witness point on no face or on more than one face of the part's STEP, fails the part with kernel.features_invalid */
@summary("DrawingFeaturesResult")
model DrawingFeaturesResult {
  @minProperties(1)
  @maxProperties(1024)
  @extension("propertyNames", #{ maxLength: 64, pattern: "^[a-z][a-z0-9_]*$" })
  features: Record<DrawingFeature>;
}

/** One feature as the hook returns it, the prototype's feature locator */
model DrawingFeature {
  kind: FeatureSlug;
  frame?: "assembly_zero" | "part_local";

  @minItems(1)
  @maxItems(4096)
  patches: FeaturePatch[];

  anchors?: FeatureAnchors;
  relations?: FeatureRelations;
}

@@example(
  FeaturesDocument,
  #{
    format: "benchhand.features/1",
    parts: #{
      `BEAM-0001`: #{
        features: #{
          fixed_end: #{
            kind: "plane_face",
            source: "drawing_features",
            locator: #{
              patches: #[
                #{
                  support_type: "plane",
                  point_mm: #[0.0, 0.0, 0.0],
                  normal: #[-1.0, 0.0, 0.0],
                }
              ],
            },
          },
          load_end: #{
            kind: "plane_face",
            source: "drawing_features",
            locator: #{
              patches: #[
                #{
                  support_type: "plane",
                  point_mm: #[100.0, 0.0, 0.0],
                  normal: #[1.0, 0.0, 0.0],
                }
              ],
            },
            relations: #{ parallel_to: #["fixed_end"] },
          },
        },
      },
    },
  }
);
@@example(
  FeaturesDocument,
  #{
    format: "benchhand.features/1",
    parts: #{
      `LMP-0002`: #{
        features: #{
          elbow_bore: #{
            kind: "bore",
            source: "drawing_features",
            locator: #{
              patches: #[
                #{
                  support_type: "cylinder",
                  point_mm: #[3.0, 0.0, 10.0],
                  normal: #[-1.0, 0.0, 0.0],
                  region: "head_side_cheek",
                }
              ],
              anchors: #{
                entry: #{
                  point_mm: #[0.0, 0.0, 20.0],
                  direction: #[0.0, 0.0, -1.0],
                },
              },
            },
          },
        },
      },
    },
  }
);
@@example(
  FeaturesDocument,
  #{
    format: "benchhand.features/1",
    parts: #{ `LMP-0003`: #{ features: #{} } },
  }
);
@@example(
  DrawingFeaturesResult,
  #{
    features: #{
      bed_face: #{
        kind: "plane_face",
        frame: "assembly_zero",
        patches: #[
          #{
            support_type: "plane",
            point_mm: #[0.0, 0.0, 0.0],
            normal: #[0.0, 0.0, -1.0],
          }
        ],
      },
    },
  }
);
@@example(
  RecordFeatures,
  #{
    bore: #{
      kind: "bore",
      patches: #[
        #{
          support_type: "cylinder",
          point_mm: #[0.0, 20.0, 4.0],
          normal: #[0.0, -1.0, 0.0],
        },
        #{
          support_type: "cone",
          point_mm: #[0.0, 20.25, 0.25],
          normal: #[0.0, -0.7071067811865476, -0.7071067811865476],
          region: "lead_in",
        }
      ],
    },
  }
);
@@example(
  RecordFeatures,
  #{
    bearing_seat: #{
      kind: "ribbed_bore",
      ribs: 1,
      patches: #[
        #{
          support_type: "cylinder",
          point_mm: #[25.0, 0.0, 4.0],
          normal: #[-1.0, 0.0, 0.0],
          region: "tip",
        },
        #{
          support_type: "cylinder",
          point_mm: #[0.0, 26.0, 4.0],
          normal: #[0.0, -1.0, 0.0],
          region: "seat",
        },
        #{
          support_type: "plane",
          point_mm: #[25.5, 1.0, 4.0],
          normal: #[0.0, -1.0, 0.0],
          region: "flank",
        }
      ],
    },
  }
);
