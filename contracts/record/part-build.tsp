// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/record/part-build/")
namespace Records.PartBuild;

/** Provisional: one part's build record, parts/<PN>.build.json in a staged build (spec 016, FR-020, FR-023 to FR-025, FR-059; research R3). The kernel provider writes it under the request's outDir, and model.build copies it into the staged build as an ordinary output that build.json lists with its sha256. It holds the kernel and its version, the part key, each output with its sha256 and, for a STEP file, its data-section sha256, the metrics, the build-time read-back, the GLB layout the viewer reads (its face count and edge-layer node), the SDK report hook's values and the kernel warnings. A staged record only exists for a part that passed, so its read-back agreement is agree or unknown: a GLB that disagrees with its STEP fails the part, and no record is staged for it. part_key is absent when the environment key doesn't cover the provider's code, and such a record never stands in for a build. inputs_digest is the digest of the build's full input map, and a record stands in only for a build whose input map has the same digest. report is an open map of at most 102,400 UTF-8 bytes of canonical JSON, with a bounded shape */
@summary("benchhand part build record, provisional")
@id("https://benchhand.github.io/benchhand/contracts/record/part-build.schema.json")
@extension("x-version", "0.1.0")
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

  /** The digest of the full input map of the build the part was built from (benchhand_core.kernel.keys.inputs_digest): the sha256 of every file below design/ that its build.json's inputs list, which the host fills in. A model can read any file of the snapshot, not only its own part folder, so until each part's dependencies are tracked the record stands in only for a build whose input map has the same digest, and an absent one never matches (FR-020) */
  inputs_digest?: Records.Common.sha256;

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
    inputs_digest: "3c9e1a7f5b2d8e4c6a0f9b3d7e1c5a8f2b6d0e4a9c3f7b1e5d8a2c6f0b4e9d3a",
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
