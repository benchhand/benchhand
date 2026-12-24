// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/part-build/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `record/part-build.schema.json` 0.3.0 gives each solid of a part its own box and pose (design-v8.7 §22, O26; bead `bhn-hdcaj.35`). `PartBuildMetrics` gains the optional `per_solid`, at most 1,000 `PartBuildSolid`s, one for each solid of the part's STEP file in the order OCC's reader gives them, which FreeCAD's `Shape.Solids` follows. Each holds `bounds_mm`, the box of the solid's geometry in the part's frame, `[xmin, ymin, zmin, xmax, ymax, zmax]` in mm, without its triangulation or its tolerance, and `pose`, the solid's location in the part's frame as a 4×4 row-major matrix. The kernel measures both from the STEP file it wrote, so the core's expected document tree (M4.18) holds a measurement that is independent of FreeCAD's readback. A kernel provider of provider protocol 2.11.0 or later writes it for a part of at most 1,000 solids; a record without it gives no expected tree that checks the geometry.\n
        Migration note: none: a record that 0.2.0 accepted still validates.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/part-build.schema.json` (version `0.2.0`) is provisional. Its root, `PartBuildRecord`, is one part's build record, `parts/<PN>.build.json` in a staged build (spec 016, FR-020, FR-023 to FR-025, FR-059; research R3). It requires `pn`, `kernel` (`name` and `version`), `outputs`, `metrics`, `readback`, `glb` and `warnings`, takes the optional `part_key` and `report`, and refuses any other key. It holds at most 8 outputs and 64 warnings of at most 4,000 characters, and the kernel version is at most 64 characters. Each `PartBuildOutput` names its path relative to `build/`, at most 1,024 characters (`PartBuildOutputPath`, a bounded variant of `bundle-manifest` `build_output_path`), and its sha256: a `.step` output requires its `step_data_sha256`, and any other refuses one. `readback.agreement` is `agree` or `unknown`, because a part whose GLB disagrees fails and stages no record (FR-024). `glb`, a `PartBuildGlbLayout`, is exactly `{faces, edges_node}`: the face count and the edge layer's node index, which the viewer reads (CAD D-21, FR-023). `report` is an open map with a byte bound: at most 102,400 bytes, counted as the UTF-8 bytes of its canonical JSON (RFC 8785, JCS), stated in its description and as `x-max-bytes`. JSON Schema can't count encoded bytes, so the record's writer refuses a report past the bound. The schema bounds its shape: at most 64 keys of at most 64 characters, each value a number, a boolean, a string of at most 1,000 characters or a list of at most 64 numbers. Spec 016 owns it. Migration note: none, because no file of this shape existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/part-build.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Records.PartBuild;

/** Provisional: one part's build record, parts/<PN>.build.json in a staged build (spec 016, FR-020, FR-023 to FR-025, FR-059; research R3). The kernel provider writes it under the request's outDir, and model.build copies it into the staged build as an ordinary output that build.json lists with its sha256. It holds the kernel and its version, the part key, each output with its sha256 and, for a STEP file, its data-section sha256, the metrics, the build-time read-back, the GLB layout the viewer reads (its face count and edge-layer node), the SDK report hook's values and the kernel warnings. A staged record only exists for a part that passed, so its read-back agreement is agree or unknown: a GLB that disagrees with its STEP fails the part, and no record is staged for it. part_key is absent when the environment key doesn't cover the provider's code, and such a record never stands in for a build. report is an open map of at most 102,400 UTF-8 bytes of canonical JSON, with a bounded shape */
@summary("benchhand part build record, provisional")
@id("https://benchhand.dev/contracts/record/part-build.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model PartBuildRecord {
  pn: Records.Common.pn;

  /** The kernel that built the part, and its version */
  kernel: {
    name: "cadquery" | "build123d";

    @minLength(1)
    @maxLength(64)
    version: string;
  };

  /** The part key from benchhand_core.kernel.keys, which the host fills in. Absent when the provider's code isn't covered by its environment key; the record then never stands in for a build (FR-059) */
  part_key?: Records.Common.sha256;

  /** Each output the part's build wrote, by its path relative to build/ */
  @minItems(1)
  @maxItems(8)
  outputs: PartBuildOutput[];

  metrics: PartBuildMetrics;

  /** The build-time read-back (FR-024, FR-025). It measures the build and judges nothing in the record */
  readback: {
    /** The shape read back from the STEP file is valid */
    valid: boolean;

    /** The read-back solid count equals the record's expected count */
    solids_match: boolean;

    /** Whether the GLB depicts the STEP shape: agree, or unknown when the agreement abstained, never a pass */
    agreement: "agree" | "unknown";
  };

  glb: PartBuildGlbLayout;

  /** The SDK report hook's values (FR-013). Open, with a byte bound: at most 102,400 bytes (100 KiB), counted as the UTF-8 bytes of the report's canonical JSON (RFC 8785, JCS) (x-max-bytes). JSON Schema can't count encoded bytes, so the writer of the record refuses a report past the bound. The schema bounds its shape: at most 64 keys, each a lower-case name of at most 64 characters, and each value a number, a boolean, a string of at most 1,000 characters or a list of at most 64 numbers, so a report nests at most two deep */
  @maxProperties(64)
  @extension("propertyNames", #{ maxLength: 64, pattern: "^[a-z][a-z0-9_]*$" })
  @extension("x-max-bytes", 102400)
  report?: Record<PartBuildReportValue>;

  /** The kernel warnings, for diagnosis only (FR-046): at most 64, each of 1 to 4,000 characters */
  @maxItems(64)
  warnings: PartBuildWarning[];
}

// One value of the SDK report hook: a number, a boolean, a string of at most 1,000 characters, or a list of at most 64 numbers
@extension("x-inline", true)
union PartBuildReportValue {
  float64,
  boolean,
  PartBuildReportText,
  PartBuildReportNumbers,
}

@extension("x-inline", true)
@maxLength(1000)
scalar PartBuildReportText extends string;

@extension("x-inline", true)
@maxItems(64)
model PartBuildReportNumbers is float64[];

// A kernel warning
@extension("x-inline", true)
@minLength(1)
@maxLength(4000)
scalar PartBuildWarning extends string;

/** One output file. step_data_sha256 is the sha256 of a STEP file's data section, from the line after DATA; to the first ENDSEC; after it (research R5): a .step output requires it, and any other output refuses it */
@extension("if", #{ properties: #{ path: #{ pattern: "\\.step$" } } })
@extension("then", #{ required: #["step_data_sha256"] })
@extension("else", #{ not: #{ required: #["step_data_sha256"] } })
model PartBuildOutput {
  path: PartBuildOutputPath;
  sha256: Records.Common.sha256;
  step_data_sha256?: Records.Common.sha256;
}

/** A path relative to build/ of at most 1,024 characters: Records.BundleManifest.build_output_path, bounded */
@maxLength(1024)
scalar PartBuildOutputPath extends Records.BundleManifest.build_output_path;

/** The part's measurements, read back from its STEP file */
model PartBuildMetrics {
  /** The volume, in mm³ */
  @minValue(0)
  volume_mm3: float64;

  @minValue(0)
  solids: integer;

  @minValue(0)
  faces: integer;

  /** The axis-aligned bounds, in mm */
  bounds_mm: {
    @minItems(3)
    @maxItems(3)
    min: float64[];

    @minItems(3)
    @maxItems(3)
    max: float64[];
  };

  /** Each solid of the STEP file, in the order OCC's reader gives them, which FreeCAD's Shape.Solids follows: its box and its pose. Absent from a record of a part of more than 1,000 solids, and from one that a kernel provider before provider protocol 2.11.0 wrote; such a record gives no expected document tree that checks the geometry */
  @minItems(1)
  @maxItems(1000)
  per_solid?: PartBuildSolid[];
}

/** One solid of a part's STEP file, measured by the kernel from the file it wrote */
model PartBuildSolid {
  /** The box of the solid's geometry in the part's frame, [xmin, ymin, zmin, xmax, ymax, zmax] in mm: without its triangulation or its tolerance (OCC's BRepBndLib::AddOptimal, as FreeCAD's optimalBoundingBox(False, False) reads it) */
  @minItems(6)
  @maxItems(6)
  bounds_mm: float64[];

  /** The solid's location in the part's frame, a 4×4 row-major matrix: the Placement FreeCAD gives the solid when it reads the STEP file */
  @minItems(16)
  @maxItems(16)
  pose: float64[];
}

/** The per-face GLB layout the viewer reads (CAD D-21, FR-023): the face count and the edge layer's node index. The face mesh holds one primitive per B-rep face, primitive i being face i */
model PartBuildGlbLayout {
  /** The B-rep face count, which is the face mesh's primitive count */
  @minValue(1)
  faces: integer;

  /** The node index of the edge layer */
  @minValue(0)
  edges_node: integer;
}

@@example(
  PartBuildRecord,
  #{
    pn: "LMP-0003",
    kernel: #{ name: "build123d", version: "0.9.1" },
    part_key: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    outputs: #[
      #{
        path: "parts/LMP-0003.step",
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        step_data_sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
      },
      #{
        path: "parts/LMP-0003.glb",
        sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
      }
    ],
    metrics: #{
      volume_mm3: 43070.75,
      solids: 1,
      faces: 42,
      bounds_mm: #{ min: #[-20.0, -6.0, 0.0], max: #[120.0, 6.0, 12.0] },
      per_solid: #[
        #{
          bounds_mm: #[-20.0, -6.0, 0.0, 120.0, 6.0, 12.0],
          pose: #[
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0
          ],
        }
      ],
    },
    readback: #{ valid: true, solids_match: true, agreement: "agree" },
    glb: #{ faces: 42, edges_node: 1 },
    report: #{
      arm_length_mm: 120.0,
      hole_centres_mm: #[12.0, 24.0, 36.0],
      finish: "anodised",
    },
    warnings: #[],
  }
);
@@example(
  PartBuildRecord,
  #{
    pn: "LMP-0004",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    outputs: #[
      #{
        path: "parts/LMP-0004.step",
        sha256: "4444444444444444444444444444444444444444444444444444444444444444",
        step_data_sha256: "5555555555555555555555555555555555555555555555555555555555555555",
      },
      #{
        path: "parts/LMP-0004.glb",
        sha256: "6666666666666666666666666666666666666666666666666666666666666666",
      }
    ],
    metrics: #{
      volume_mm3: 1200.0,
      solids: 1,
      faces: 6,
      bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[20.0, 10.0, 6.0] },
    },
    readback: #{ valid: true, solids_match: true, agreement: "unknown" },
    glb: #{ faces: 6, edges_node: 1 },
    warnings: #["BOPAlgo_AlertAcquiredSelfIntersection on a coplanar face"],
  }
);

@@example(
  PartBuildOutput,
  #{
    path: "parts/LMP-0003.glb",
    sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
  }
);
@@example(
  PartBuildMetrics,
  #{
    volume_mm3: 1200.0,
    solids: 1,
    faces: 6,
    bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[20.0, 10.0, 6.0] },
  }
);
@@example(PartBuildGlbLayout, #{ faces: 6, edges_node: 1 });
@@example(
  PartBuildSolid,
  #{
    bounds_mm: #[0.0, 0.0, 0.0, 20.0, 10.0, 6.0],
    pose: #[
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
  }
);
