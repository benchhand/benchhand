// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// solver/solve: what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

// ---- The static solve: `solver/solve` (design-v8.7 §6 Static analysis; M3.16) --------------------------------
// `solver-calculix` serves `solver/solve` on a mesh that its `solver/mesh` wrote, at one mesh size: the core's copy
// of the mesh and of its group map, as for `solver/density`. The convergence over refining sizes, the checks and
// the analysis report are the core's (M3.17).

/**
 * What a `solver/solve` request carries in `input`: one load case on one mesh. The provider writes a CalculiX deck
 * for one linear static step, with the part isotropic and linear elastic, every node of each `held` group's faces
 * fixed in every direction, and each force a uniform traction over its group's faces, as the consistent nodal loads
 * of each face's own shape, summed by node over every force. A group's faces are the triangles of the mesh's
 * physical surface whose tag is the group's id, as `solver/mesh` writes them: the provider never rebuilds them from
 * the group's nodes. It runs ccx once and reads back the displacement, the von Mises stress and the force at each node, the
 * reaction at the held nodes and the force at each loaded group's nodes that aren't held, and refuses results that
 * aren't of this deck: of another mesh, material, load, step or increment, with any result block of another
 * increment than the rest, cut short, or with a node twice.
 * It refuses with `invalid-params`, before ccx starts, a mesh whose digest isn't `meshSha256`, a group map that
 * names one key twice in an object, is of another mesh, holds one group id twice, or names a node or element the
 * mesh lacks, a `held` id that isn't a `held` group of the map, a force on a group that isn't a `loaded` group of
 * the map, either one named twice, a held or loaded group that holds no node, or whose nodes and elements aren't
 * those of the mesh's triangles of its physical surface, each of which must be one volume element's face, and a
 * loaded group whose every node is held.
 */
model SolverSolveInput {
  /** The core's copy of the mesh, a gmsh MSH 4.1 ASCII file of tetrahedra of one order */
  mesh: AbsPath;

  /** The digest of that copy, which the group map's `meshSha256` must equal */
  meshSha256: Sha256;

  /** The core's copy of the group map */
  groupMap: AbsPath;

  material: SolverElasticMaterial;

  /** The groups whose nodes are fixed in every direction. At least one, or the part is free to move */
  @minItems(1)
  @maxItems(64)
  held: SolverGroupId[];

  /** The forces of the load case, one per loaded group */
  @minItems(1)
  @maxItems(64)
  forces: SolverSolveForce[];

  /** The distance in mm from the faces of the held and loaded groups within which a node's stress isn't read, so the stress singularity at a held face's edge is left out. Design-v8.7's default is 5. A curved second-order face is measured by flat triangles through points of its surface, each with a bound on how far it lies from the surface: a node is in the zone when it lies within `excludeMm` of one of those points, or within `excludeMm` less that bound of a triangle. So a node farther than `excludeMm` from every face is always outside the zone, and the zone falls short of the true one by at most twice the bound */
  @minValueExclusive(0)
  excludeMm: float64;
}

/** A total force in N, in the part's frame, spread over one group's faces as a uniform traction */
model SolverSolveForce {
  group: SolverGroupId;
  forceN: SolverVec3;
}

/** A force against what ccx took of it, all in N: the force of the request, the deck's loads at its group's nodes that aren't held, from every force, and the sum of the forces ccx gives at those nodes */
model SolverForceCheck {
  group: SolverGroupId;
  appliedN: SolverVec3;

  /** Equals `appliedN` when no node of the group is held or loaded by another group's force */
  expectedN: SolverVec3;

  resultantN: SolverVec3;
}

/**
 * What a `solver/solve` result carries in `output`: what one ccx run gave back, which judges nothing on its own.
 * The loads check first (design-v8.7 §6, C-05), each force on its own. A loaded group's resultant less the deck's
 * loads of the other forces at the same nodes must lie within 0.1 % of its own force's loads there, and never be
 * zero under a nonzero force; the reaction must balance the deck's loads at the nodes that aren't held within 0.1 %
 * of the sum of the forces' magnitudes. A solve that fails either check, or with a force whose 0.1 % ccx's seven
 * printed digits of its group's total can't resolve, as when a far larger force shares the group's nodes, or that
 * gives no displacement or no stress under a nonzero force, as a solver that drops the loads does, has the code
 * `fea.load_mismatch` and neither value, so no check can take a measured value from it. Any other solve has the largest displacement, and the largest von Mises stress
 * over the nodes outside the zone when any node lies outside it, with the peak's clearance, the band of each held and loaded group and the nominal stress of the sections through its zone beside it.
 */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ required: #["code"] },
      then: #{
        not: #{
          anyOf: #[
            #{ required: #["maxDisplacementMm"] },
            #{ required: #["maxVonMisesMpa"] }
          ],
        },
      },
      `else`: #{ required: #["maxDisplacementMm"] },
    },
    #{
      `if`: #{ properties: #{ nodesOutsideZone: #{ `const`: 0 } } },
      then: #{ not: #{ required: #["maxVonMisesMpa"] } },
      `else`: #{
        `if`: #{ required: #["code"] },
        `else`: #{ required: #["maxVonMisesMpa"] },
      },
    }
  ]
)
model SolverSolveOutput {
  /** The CalculiX version that solved the deck */
  @minLength(1)
  @maxLength(32)
  ccxVersion: string;

  /** The identity of what the provider solved: the sha256 of the ASCII line `benchhand.solver-solve/1` and a newline, then the 32 bytes of the sha256 of the mesh's bytes as it read them, the 32 bytes of the sha256 of the group map's bytes as it read them, `eMpa` and `nu`, the count of `held` and each held id, the count of `forces` and each force's group and its three components, and `excludeMm`. Each count and id is a 4-byte big-endian unsigned integer, each number an 8-byte big-endian IEEE 754 double, with -0 as 0. The core works it out from its own request and takes nothing from a reply whose identity isn't that one, so no reply stands for another mesh, group map, material, load or zone. A core that gets a reply without it can't tell what it solved, so it credits nothing from it */
  solvedSha256?: Sha256;

  /** The nodes of the mesh's volume elements, which the deck holds */
  @minValue(1)
  nodes: integer;

  /** Present only when the loads don't check */
  code?: SolverSolveCode;

  /** One check per force, in the request's order */
  @minItems(1)
  @maxItems(64)
  forces: SolverForceCheck[];

  /** The sum of the forces ccx gives at the held nodes in N, which balances the deck's loads at the nodes that aren't held when the solve kept its loads */
  reactionN: SolverVec3;

  /** The largest displacement of any node in mm */
  @minValue(0)
  maxDisplacementMm?: float64;

  /** The largest von Mises stress in MPa over the nodes outside the zone, from ccx's stresses at the nodes */
  @minValue(0)
  maxVonMisesMpa?: float64;

  /** A lower bound in mm on the distance from the node of `maxVonMisesMpa` to the faces of the held and loaded groups: the least distance to the zone's flat triangles less each one's bound, never more than the true distance to the faces. Present only beside `maxVonMisesMpa`. The core reads it to tell a peak at the zone's edge, which a held face's singularity governs, from one inside the part (design-v8.7 §6, C-06) */
  @minValue(0)
  peakClearanceMm?: float64;

  /** The nodes outside the zone: each node farther than `excludeMm` from every face of the held and loaded groups, and any the zone's flat triangles of a curved face leave out short of that (`excludeMm`) */
  @minValue(0)
  nodesOutsideZone: integer;

  /** The band just outside the zone round each held and loaded group, one per group, the held groups first, each in the request's order. Present only beside `maxVonMisesMpa`, a rule the provider keeps and the core checks. The core reads them to tell whether a stress rises into a zone, where the part may carry a greater stress than any node it reads (design-v8.7 §6, C-06): a core that gets a stress without them gives it no strength credit */
  @minItems(1)
  @maxItems(128)
  bands?: SolverZoneBand[];

  /** The nominal stress of the part's sections through the zone round each held and loaded group, one per group, in the order of `bands`. Present only beside `maxVonMisesMpa`, a rule the provider keeps and the core checks. A notch wholly inside a zone can carry a greater stress than any node outside it while every band reads low, so the core reads these as the zone's own, separate assessment (design-v8.7 §6, C-06): a core that gets a stress without them gives it no strength credit */
  @minItems(1)
  @maxItems(128)
  sections?: SolverZoneSection[];
}

/** The cuts of the part through the zone round one group's faces and the largest nominal stress among them. The provider cuts the mesh's tetrahedra, by their corner nodes, with planes across each of the part's three axes, evenly spaced over the extent along that axis of the nodes in the group's zone, at most 64 to an axis. Each connected piece of a cut that holds a corner node of the zone is judged on its own: the force and the moment it carries are the sum, about its centroid, of the forces ccx gives at the nodes of every held and loaded group in the body on one side of it that the piece alone bounds, or, when no body is bounded by it alone, of whichever body on either side gives the greater stress, as though the piece carried all of it. Its nominal stress is the axial stress plus the bending stress about both principal axes at the piece's farthest corners, with 1.5 times the mean shear stress and the twisting moment T's shear T P / (2 × 0.208 A²), for its area A and perimeter P, combined as von Mises. Either `nominalMpa` with its `cut`, or `unassessed` */
model SolverZoneSection {
  group: SolverGroupId;

  /** The pieces of cuts judged, each with its nominal stress */
  @minValue(0)
  cuts: integer;

  /** The largest nominal von Mises stress in MPa over those pieces. Absent with `unassessed` */
  @minValue(0)
  nominalMpa?: float64;

  /** The piece of a cut that gave `nominalMpa` */
  cut?: SolverSectionCut;

  /** Why the zone's sections weren't judged: a piece of no area or no bending stiffness, a mid-side node it can't place in a body, or no cut through a corner node of the zone */
  unassessed?: SolverSectionUnassessed;
}

/** One piece of one cut: the axis the plane lies across and where along it, in mm, its area, and what it carries: the force along the axis, the force across it, the bending moment and the twisting moment */
model SolverSectionCut {
  axis: "x" | "y" | "z";
  atMm: float64;

  @minValueExclusive(0)
  areaMm2: float64;

  @minValue(0)
  axialN: float64;

  @minValue(0)
  shearN: float64;

  @minValue(0)
  bendingNmm: float64;

  @minValue(0)
  torsionNmm: float64;
}

/** section_irregular: a piece of a cut through the zone has no area or no bending stiffness, a node of a group can't be placed in a body, or no cut meets the zone */
union SolverSectionUnassessed {
  "section_irregular",
}

/** The nodes outside the zone that lie within twice `excludeMm` of one group's faces, and the largest von Mises stress among them. The band is never smaller than the true one: a curved second-order face's flat triangles each widen it by their bound on how far they lie from its surface */
model SolverZoneBand {
  group: SolverGroupId;

  /** The nodes outside the zone within twice `excludeMm` of the group's faces */
  @minValue(0)
  nodes: integer;

  /** The largest von Mises stress in MPa at those nodes, from ccx's stresses at the nodes. Present only when `nodes` isn't 0 */
  @minValue(0)
  maxVonMisesMpa?: float64;
}

/** fea.load_mismatch: what ccx took of a force or the reaction is off, a force is too small for ccx's printed total to check, or a nonzero force moved nothing */
union SolverSolveCode {
  "fea.load_mismatch",
}

@@example(SolverSolveForce, #{ group: 2, forceN: #[0, 0, -10] });

@@example(
  SolverSolveInput,
  #{
    mesh: "/work/beam/out/BEAM-0001.msh",
    meshSha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    groupMap: "/work/beam/out/BEAM-0001.groups.json",
    material: #{ eMpa: 2000, nu: 0.35 },
    held: #[1],
    forces: #[#{ group: 2, forceN: #[0, 0, -10] }],
    excludeMm: 20,
  }
);

@@example(
  SolverForceCheck,
  #{
    group: 2,
    appliedN: #[0, 0, -10],
    expectedN: #[0, 0, -10],
    resultantN: #[0, 0, -10],
  }
);

@@example(
  SolverSolveOutput,
  #{
    ccxVersion: "2.23",
    solvedSha256: "6d1f0c8a4e2b9d7f3a5c1e8b0d4f6a2c9e7b5d3f1a8c6e4b2d0f9a7c5e3b1d8f",
    nodes: 75246,
    forces: #[
      #{
        group: 2,
        appliedN: #[0, 0, -10],
        expectedN: #[0, 0, -10],
        resultantN: #[0, 0, -10],
      }
    ],
    reactionN: #[0, 0, 10],
    maxDisplacementMm: 2.0023,
    maxVonMisesMpa: 4.8004,
    peakClearanceMm: 20.01,
    nodesOutsideZone: 44109,
    bands: #[
      #{ group: 1, nodes: 3120, maxVonMisesMpa: 4.79 },
      #{ group: 2, nodes: 2210, maxVonMisesMpa: 0.61 }
    ],
    sections: #[
      #{
        group: 1,
        cuts: 31,
        nominalMpa: 3.07,
        cut: #{
          axis: "x",
          atMm: 0.6,
          areaMm2: 192,
          axialN: 0,
          shearN: 10,
          bendingNmm: 1000,
          torsionNmm: 0.2,
        },
      },
      #{ group: 2, cuts: 0, unassessed: "section_irregular" }
    ],
  }
);

@@example(
  SolverZoneSection,
  #{ group: 2, cuts: 0, unassessed: "section_irregular" }
);

@@example(SolverZoneBand, #{ group: 1, nodes: 3120, maxVonMisesMpa: 4.79 });

@@example(
  SolverSolveOutput,
  #{
    ccxVersion: "2.23",
    solvedSha256: "6d1f0c8a4e2b9d7f3a5c1e8b0d4f6a2c9e7b5d3f1a8c6e4b2d0f9a7c5e3b1d8f",
    nodes: 75246,
    code: "fea.load_mismatch",
    forces: #[
      #{
        group: 2,
        appliedN: #[0, 0, -10],
        expectedN: #[0, 0, -10],
        resultantN: #[0, 0, 0],
      }
    ],
    reactionN: #[0, 0, 0],
    nodesOutsideZone: 44109,
  }
);
