// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// solver/mesh: what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

// ---- The topology handoff: `solver/mesh` and `solver/density` (design-v8.7 §6 Topology optimisation; C-25) --
// `solver-calculix` serves `solver/mesh`: it meshes a design space with gmsh, as for a solve, with the held,
// loaded and kept faces as physical groups, and writes no deck and runs no solve. The core checks the mesh and
// the group map, and keeps its own copy of both. `topopt-scikit` serves `solver/density`: it takes that copy,
// never the mesh the first provider wrote, and returns a density field. Neither provider calls the other. The
// definitions below are what each request carries in `input` and each result in `output`, so the change is
// additive. Both hooks are in the `solver` kind; the manifest of each provider names its own hook id.

/** A physical group's id, which the core chooses so the mesh request and the density request name the same group. It is the group's gmsh physical tag */
@minValue(1)
@maxValue(2147483647)
scalar SolverGroupId extends integer;

/** A node or an element of the mesh, by the id the mesh file gives it */
@minValue(1)
@maxValue(9007199254740991)
scalar SolverMeshId extends integer;

/** A feature id of the part's `features.json`, as a load case names it */
@pattern("^[a-z][a-z0-9_]*$")
@maxLength(64)
scalar SolverFeatureId extends string;

/** What a group of faces is for. held: fixed in every direction. loaded: carries a force. keep: stays solid in the topology run */
union SolverGroupRole {
  "held",
  "loaded",
  "keep",
}

/** A vector [x, y, z] */
@minItems(3)
@maxItems(3)
model SolverVec3 is float64[];

/**
 * What a `solver/mesh` request carries in `input`: one design space to mesh, with the groups to mark on it. The
 * host checks `input` against this definition before it sends the request, and refuses a `mesh` or `groupMap`
 * that isn't a plain path beneath the request's `outDir`. The provider refuses with `invalid-params`, before it
 * writes anything, a `mesh` and `groupMap` that name one file, and either of them that names `step` or `features`,
 * each compared by what it names on disk, not by its spelling, and it meshes one copy of `step` that it reads once.
 * A feature with a witness point on no face of the STEP, on more than one, or on one face whose outward normal there
 * isn't the patch's normal, resolves to no face, and is a `fail` with no `output`, as `fea.feature_unknown`. A
 * mesh that gmsh refuses is a `fail` with no `output`, as `fea.mesh_failed`, and so is a mesh where no volume
 * element has a face on the faces of a `loaded` group, as `fea.load_unapplied`: its force would reach no node of
 * the volume. Each such `fail` is the hook's, never a check's: the `fea.strength` and `fea.stiffness` results of the
 * load case are `unknown` with the same code and no `measured`.
 */
model SolverMeshInput {
  /** The design space's solid, as a STEP */
  step: AbsPath;

  /** The part's `features.json`, which resolves each feature id to faces */
  features: AbsPath;

  /** The target element size in mm */
  @minValueExclusive(0)
  sizeMm: float64;

  /** The element order: 1 for linear tetrahedra, 2 for second-order ones */
  @minValue(1)
  @maxValue(2)
  order: integer;

  /** The groups to mark, one per feature and role. At least one, and at most 128: a load case may hold 64 features and load 64 more (`project/part` `LoadCase`) */
  @minItems(1)
  @maxItems(128)
  groups: SolverGroupRequest[];

  /** Where the provider writes the mesh, as a gmsh MSH 4.1 ASCII file, under `outDir`. Its artifact role is `mesh` */
  mesh: AbsPath;

  /** Where the provider writes the group map, a `SolverGroupMap` as JSON, under `outDir`. Its artifact role is `group-map` */
  groupMap: AbsPath;
}

/** One group to mark: the faces of one feature, under an id the core chose */
model SolverGroupRequest {
  id: SolverGroupId;
  role: SolverGroupRole;
  feature: SolverFeatureId;
}

/**
 * What a `solver/mesh` result carries in `output`. The counts let the core refuse a group that holds no node,
 * as `fea.load_unapplied`, before it reads the group map.
 */
model SolverMeshOutput {
  /** The gmsh version that wrote the mesh */
  @minLength(1)
  @maxLength(32)
  gmshVersion: string;

  @minValue(1)
  @maxValue(2)
  order: integer;

  /** The nodes of the mesh */
  @minValue(1)
  nodes: integer;

  /** The volume elements of the mesh */
  @minValue(1)
  elements: integer;

  /** One count per requested group, in the request's order */
  @minItems(1)
  @maxItems(128)
  groups: SolverGroupCount[];

  /** The shape of the volume elements. Two runs of one request on one gmsh give the same counts, groups and quality */
  quality?: SolverMeshQuality;
}

/**
 * The shape quality of a mesh's volume elements, by the mean ratio of each element's four corner nodes:
 * 12 (3 V)^(2/3) over the sum of the squares of its six edges. It is 1 for a regular tetrahedron and falls toward 0
 * as the element flattens.
 */
model SolverMeshQuality {
  /** The lowest mean ratio of any volume element */
  @minValue(0)
  @maxValue(1)
  worst: float64;

  /** The mean of the elements' mean ratios */
  @minValue(0)
  @maxValue(1)
  mean: float64;
}

/** How many nodes and volume elements one group holds */
model SolverGroupCount {
  id: SolverGroupId;

  @minValue(0)
  nodes: integer;

  @minValue(0)
  elements: integer;
}

/**
 * The group map, the JSON file a `solver/mesh` request writes at its `groupMap`: which nodes and volume elements
 * belong to each group. The core checks it against the mesh and passes its own copy to `solver/density`.
 * `topopt-scikit` refuses a request with `invalid-params` when a group id of the request isn't in the map, when
 * a node or element id of the map isn't in the mesh, or when the mesh's digest isn't `meshSha256`.
 */
model SolverGroupMap {
  /** The digest of the mesh file the map belongs to */
  meshSha256: Sha256;

  @minItems(1)
  @maxItems(128)
  groups: SolverGroup[];
}

/** One group: the nodes on its faces, and the volume elements that own a face of it */
model SolverGroup {
  id: SolverGroupId;
  role: SolverGroupRole;
  feature: SolverFeatureId;

  @uniqueItems
  nodes: SolverMeshId[];

  @uniqueItems
  elements: SolverMeshId[];
}

@@example(SolverGroupRequest, #{ id: 1, role: "held", feature: "fixed_end" });

@@example(
  SolverMeshInput,
  #{
    step: "/work/beam/out/BEAM-0001.step",
    features: "/work/beam/out/BEAM-0001.features.json",
    sizeMm: 2.5,
    order: 1,
    groups: #[
      #{ id: 1, role: "held", feature: "fixed_end" },
      #{ id: 2, role: "loaded", feature: "load_end" }
    ],
    mesh: "/work/beam/out/BEAM-0001.msh",
    groupMap: "/work/beam/out/BEAM-0001.groups.json",
  }
);

@@example(SolverGroupCount, #{ id: 1, nodes: 25, elements: 32 });

@@example(
  SolverMeshOutput,
  #{
    gmshVersion: "4.13.1",
    order: 1,
    nodes: 5605,
    elements: 25200,
    groups: #[
      #{ id: 1, nodes: 25, elements: 32 },
      #{ id: 2, nodes: 25, elements: 32 }
    ],
    quality: #{ worst: 0.41, mean: 0.83 },
  }
);

@@example(SolverMeshQuality, #{ worst: 0.41, mean: 0.83 });

@@example(
  SolverGroup,
  #{
    id: 1,
    role: "held",
    feature: "fixed_end",
    nodes: #[1, 2, 3],
    elements: #[1, 2],
  }
);

@@example(
  SolverGroupMap,
  #{
    meshSha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    groups: #[
      #{
        id: 1,
        role: "held",
        feature: "fixed_end",
        nodes: #[1, 2, 3],
        elements: #[1, 2],
      }
    ],
  }
);
