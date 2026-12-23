// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// solver/density: what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

/**
 * What a `solver/density` request carries in `input`: the core's own verified copy of a mesh and its group map,
 * the material, one or more load cases in terms of the map's groups, and the run's targets. The provider
 * returns a density field and never a solid or a check result. The host checks `input` against this definition
 * before it sends the request, and refuses a `field` that isn't a plain path beneath the request's `outDir`.
 */
model SolverDensityInput {
  /** The core's copy of the mesh */
  mesh: AbsPath;

  /** The digest of that copy, which the group map's `meshSha256` must equal */
  meshSha256: Sha256;

  /** The core's copy of the group map */
  groupMap: AbsPath;

  material: SolverElasticMaterial;

  /** The load cases to optimise for. More than the provider supports is `topopt.cases_unsupported` */
  @minItems(1)
  @maxItems(16)
  cases: SolverDensityCase[];

  /** The groups whose elements stay solid at density 1 */
  @maxItems(64)
  keep: SolverGroupId[];

  /** The share of the design space's volume the field may keep, above 0 and up to 1 */
  @minValueExclusive(0)
  @maxValue(1)
  volumeFraction: float64;

  /** The density filter's radius in mm */
  @minValueExclusive(0)
  filterRadiusMm: float64;

  /** The iteration limit, at most 200 */
  @minValue(1)
  @maxValue(200)
  maxIterations: integer;

  /** Where the provider writes the density field, a VTU file with one value per element, under `outDir`. Its artifact role is `density-field` */
  field: AbsPath;
}

/** The isotropic, linear elastic data of the design space, from the part's material */
model SolverElasticMaterial {
  /** Young's modulus in MPa */
  @minValueExclusive(0)
  eMpa: float64;

  /** Poisson's ratio, from 0 up to but not including 0.5 */
  @minValue(0)
  @maxValueExclusive(0.5)
  nu: float64;
}

/** One load case in terms of the group map: the groups held, and a force on each loaded group, in N and in the part's frame */
model SolverDensityCase {
  /** The load case's id in the part's `[[load_case]]` tables */
  @pattern("^[a-z][a-z0-9_-]*$")
  @maxLength(64)
  id: string;

  /** At least one group, or the case has no support (`topopt.no_support`) */
  @maxItems(64)
  held: SolverGroupId[];

  @minItems(1)
  @maxItems(64)
  loads: SolverDensityLoad[];
}

/** A total force on one group of nodes, spread evenly over them */
model SolverDensityLoad {
  group: SolverGroupId;
  forceN: SolverVec3;
}

/** The code of a run that isn't a plain converged run. `topopt.not_converged` keeps its field. The other two are refusals before any iteration */
union SolverDensityCode {
  "topopt.not_converged",
  "topopt.no_support",
  "topopt.cases_unsupported",
}

/**
 * What a `solver/density` result carries in `output`. A converged run has no code. A run that reached the
 * iteration limit has `topopt.not_converged` and its field. A refusal has `topopt.no_support` or
 * `topopt.cases_unsupported` and no run figures, and no field is written. The host holds one rule the schema
 * can't, because it joins `output` with the artifacts: a run with figures lists a verified artifact at the
 * input's `field` with role `density-field`. The record beside the field, with the version, the part, the load
 * cases and the keep set, is the core's.
 */
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{
          code: #{ `enum`: #["topopt.no_support", "topopt.cases_unsupported"] },
        },
        required: #["code"],
      },
      then: #{
        not: #{
          anyOf: #[
            #{ required: #["iterations"] },
            #{ required: #["compliance"] },
            #{ required: #["achievedVolumeFraction"] },
            #{ required: #["elements"] }
          ],
        },
      },
      `else`: #{
        required: #[
          "iterations",
          "compliance",
          "achievedVolumeFraction",
          "elements"
        ],
      },
    },
    #{
      `if`: #{ properties: #{ converged: #{ `const`: true } } },
      then: #{ not: #{ required: #["code"] } },
      `else`: #{ required: #["code"] },
    }
  ]
)
model SolverDensityOutput {
  /** The run stopped on its criteria: the largest density change under 0.01 and the compliance change under 0.1 % */
  converged: boolean;

  code?: SolverDensityCode;

  /** The iterations run */
  @minValue(0)
  @maxValue(200)
  iterations?: integer;

  /** The compliance at each iteration */
  @maxItems(200)
  compliance?: float64[];

  /** The share of the design space's volume the field keeps, from 0 to 1 */
  @minValue(0)
  @maxValue(1)
  achievedVolumeFraction?: float64;

  /** The values in the field, one per volume element of the mesh */
  @minValue(1)
  elements?: integer;

  /** The scikit-topt version that ran */
  @minLength(1)
  @maxLength(32)
  libraryVersion: string;
}

@@example(SolverElasticMaterial, #{ eMpa: 2000, nu: 0.35 });

@@example(SolverDensityLoad, #{ group: 2, forceN: #[0, 0, -10] });

@@example(
  SolverDensityCase,
  #{ id: "tip", held: #[1], loads: #[#{ group: 2, forceN: #[0, 0, -10] }] }
);

@@example(
  SolverDensityInput,
  #{
    mesh: "/work/beam/cache/topopt/mesh.msh",
    meshSha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    groupMap: "/work/beam/cache/topopt/groups.json",
    material: #{ eMpa: 2000, nu: 0.35 },
    cases: #[
      #{ id: "tip", held: #[1], loads: #[#{ group: 2, forceN: #[0, 0, -10] }] }
    ],
    keep: #[],
    volumeFraction: 0.4,
    filterRadiusMm: 3,
    maxIterations: 200,
    field: "/work/beam/out/density.vtu",
  }
);

@@example(
  SolverDensityOutput,
  #{
    converged: true,
    iterations: 87,
    compliance: #[412.5, 301.2, 288.9],
    achievedVolumeFraction: 0.4,
    elements: 25200,
    libraryVersion: "0.3.15",
  }
);

@@example(
  SolverDensityOutput,
  #{ converged: false, code: "topopt.no_support", libraryVersion: "0.3.15" }
);
