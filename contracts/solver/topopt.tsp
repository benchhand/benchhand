// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The record the core writes beside a topology field (design-v8.7 §6 Topology optimisation; M3.21, bead
// bhn-ni4ib.22). A density field is a suggestion that judges nothing, so the record says what it came from: the
// commit of the saved version and the digests of the part's STEP and features document, which the core copied from
// that version's build after holding the build to its receipt, the digest of the mesh the core kept, the scikit-topt
// version, the part, the load cases in terms of the mesh's groups, and the keep set. The provider's `solver/density` output holds the run's figures and never this record
// (provider/protocol, `SolverDensityOutput`); the core joins them with the mesh hook's output, and measures the
// field's density bounds itself from the bytes it keeps.

import "@typespec/json-schema";
import "../project/shared.tsp";
import "../provider/protocol.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/solver/topopt/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `solver/topopt.schema.json` (version `0.1.0`) is provisional and new. Its root, `TopoptRecord`, is the record the core writes beside a density field (design-v8.7 §6 Topology optimisation; M3.21, bead `bhn-ni4ib.22`): the part, its `source` (the commit of the saved version whose build gave the design space, and the sha256 of the part's STEP and features document as the build's receipt lists them), the units, the mesh the core kept (its digest, the gmsh version, the counts, the mesh quality and each group's role, feature and size, with the digest of the group map), the scikit-topt version, the material, the load cases and the keep set in terms of the groups, the run's targets and figures, the density bounds the core measured in the field, and the field's name and digest. A run that converged has no `code`, and one that reached its iteration limit has `topopt.not_converged`: a refusal writes no field and so no record. The field and the record are published together in a new folder of `.benchhand/cache/topopt/`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Solver.Topopt;

/** Provisional: the record beside a density field. Two runs of one request on one mesh give the same units, groups, mesh quality, density bounds and achieved fraction */
@summary("TopoptRecord")
@id("https://benchhand.dev/contracts/solver/topopt.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ converged: #{ `const`: true } } },
      then: #{ not: #{ required: #["code"] } },
      `else`: #{ required: #["code"] },
    }
  ]
)
model TopoptRecord {
  /** The part whose design space was optimised */
  part: Project.Shared.ProjectPartNumber;

  source: TopoptSource;

  /** What the field is: a suggestion for the agent to model from, never a solid or a check result */
  label: "density field; a suggestion, not a solid or a check result";

  units: TopoptUnits;

  /** The library that ran, with the version the provider reported */
  library: TopoptLibrary;

  mesh: TopoptMesh;
  material: Provider.Protocol.SolverElasticMaterial;

  /** The load cases, in terms of the mesh's group ids, as the provider received them */
  @minItems(1)
  @maxItems(16)
  cases: Provider.Protocol.SolverDensityCase[];

  /** The groups kept solid at density 1, which the mesh's groups name by feature */
  @maxItems(64)
  keep: TopoptKept[];

  /** The share of the design space's volume the field may keep */
  @minValueExclusive(0)
  @maxValue(1)
  volumeFraction: float64;

  /** The density filter's radius in mm */
  @minValueExclusive(0)
  filterRadiusMm: float64;

  /** The iteration limit the run had */
  @minValue(1)
  @maxValue(200)
  maxIterations: integer;

  /** The run stopped on its criteria. False is a run that reached its limit, with the code `topopt.not_converged` */
  converged: boolean;

  code?: "topopt.not_converged";

  /** The iterations run */
  @minValue(1)
  @maxValue(200)
  iterations: integer;

  /** The compliance at each iteration */
  @minItems(1)
  @maxItems(200)
  compliance: float64[];

  /** The share of the design space's volume the field keeps, from 0 to 1 */
  @minValue(0)
  @maxValue(1)
  achievedVolumeFraction: float64;

  density: TopoptDensity;
  field: TopoptField;
}

/** The build the design space came from: the saved version by its commit, and the part's files the core copied from the build, each the file the build's receipt lists */
model TopoptSource {
  /** The commit of the saved version that was built, the build's identity */
  versionCommit: Store.Manifest.CommitId;

  /** The sha256 of the part's STEP, which solver/mesh meshed */
  stepSha256: Provider.Protocol.Sha256;

  /** The sha256 of the part's features document, which resolved the feature ids to faces */
  featuresSha256: Provider.Protocol.Sha256;
}

/** The units of every number in the record and of the mesh behind it */
model TopoptUnits {
  length: "mm";
  force: "N";
  stress: "MPa";
}

/** The optimisation library and its version */
model TopoptLibrary {
  name: "scikit-topt";

  /** The version `SolverDensityOutput.libraryVersion` gave */
  @minLength(1)
  @maxLength(32)
  version: string;
}

/** The mesh the core kept and the group map that belongs to it, as the core checked them */
model TopoptMesh {
  /** The digest of the core's copy of the mesh, which the group map's `meshSha256` equals and the density request names */
  sha256: Provider.Protocol.Sha256;

  /** The digest of the core's copy of the group map: its groups' membership is that file */
  groupMapSha256: Provider.Protocol.Sha256;

  /** The gmsh version that wrote the mesh */
  @minLength(1)
  @maxLength(32)
  gmshVersion: string;

  /** The element size the mesh was asked for, in mm */
  @minValueExclusive(0)
  sizeMm: float64;

  /** The nodes of the mesh */
  @minValue(1)
  nodes: integer;

  /** The volume elements of the mesh: the field holds one value for each */
  @minValue(1)
  elements: integer;

  quality?: Provider.Protocol.SolverMeshQuality;

  /** One entry per group, in the mesh request's order */
  @minItems(1)
  @maxItems(64)
  groups: TopoptGroup[];
}

/** One group of the mesh: its id, role and feature, and how many nodes and volume elements it holds */
model TopoptGroup {
  id: Provider.Protocol.SolverGroupId;
  role: Provider.Protocol.SolverGroupRole;
  feature: Provider.Protocol.SolverFeatureId;

  @minValue(0)
  nodes: integer;

  @minValue(0)
  elements: integer;
}

/** A kept group, by its id and by the feature it marks */
model TopoptKept {
  group: Provider.Protocol.SolverGroupId;
  feature: Provider.Protocol.SolverFeatureId;
}

/** The lowest and the highest density the core read from the field's bytes, each from 0 to 1 */
model TopoptDensity {
  @minValue(0)
  @maxValue(1)
  min: float64;

  @minValue(0)
  @maxValue(1)
  max: float64;
}

/** The field the record sits beside: its name in the same folder, and the digest of the bytes the core kept */
model TopoptField {
  /** The file name of the VTU, with one `density` per volume element */
  @minLength(1)
  @maxLength(255)
  @pattern("^[A-Za-z0-9._-]+$")
  name: string;

  sha256: Provider.Protocol.Sha256;

  /** The values in the field, one per volume element of the mesh */
  @minValue(1)
  elements: integer;
}

@@example(
  TopoptSource,
  #{
    versionCommit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
    stepSha256: "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae",
    featuresSha256: "fcde2b2edba56bf408601fb721fe9b5c338d10ee429ea04fae5511b68fbf8fb9",
  }
);

@@example(TopoptUnits, #{ length: "mm", force: "N", stress: "MPa" });

@@example(TopoptLibrary, #{ name: "scikit-topt", version: "0.3.15" });

@@example(
  TopoptGroup,
  #{ id: 1, role: "held", feature: "fixed_end", nodes: 25, elements: 32 }
);

@@example(TopoptKept, #{ group: 3, feature: "top_pad" });

@@example(TopoptDensity, #{ min: 0, max: 1 });

@@example(
  TopoptField,
  #{
    name: "density.vtu",
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    elements: 25200,
  }
);

@@example(
  TopoptRecord,
  #{
    part: "BEAM-0001",
    source: #{
      versionCommit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      stepSha256: "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae",
      featuresSha256: "fcde2b2edba56bf408601fb721fe9b5c338d10ee429ea04fae5511b68fbf8fb9",
    },
    label: "density field; a suggestion, not a solid or a check result",
    units: #{ length: "mm", force: "N", stress: "MPa" },
    library: #{ name: "scikit-topt", version: "0.3.15" },
    mesh: #{
      sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      groupMapSha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
      gmshVersion: "4.15.0",
      sizeMm: 5,
      nodes: 5605,
      elements: 25200,
      quality: #{ worst: 0.41, mean: 0.83 },
      groups: #[
        #{
          id: 1,
          role: "held",
          feature: "fixed_end",
          nodes: 25,
          elements: 32,
        },
        #{ id: 2, role: "loaded", feature: "load_end", nodes: 25, elements: 32 }
      ],
    },
    material: #{ eMpa: 2000, nu: 0.35 },
    cases: #[
      #{ id: "tip", held: #[1], loads: #[#{ group: 2, forceN: #[0, -100, 0] }] }
    ],
    keep: #[],
    volumeFraction: 0.4,
    filterRadiusMm: 7.5,
    maxIterations: 200,
    converged: true,
    iterations: 4,
    compliance: #[412.5, 301.2, 288.9, 288.8],
    achievedVolumeFraction: 0.4,
    density: #{ min: 0, max: 1 },
    field: #{
      name: "density.vtu",
      sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      elements: 25200,
    },
  }
);
