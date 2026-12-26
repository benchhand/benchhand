// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// solver/render: what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

// ---- The field image: `solver/render` (design-v8.8 §M6.8; M6.8b, bead `bhn-bn3w.9.23`) -----------------------
// `solver-calculix` serves `solver/render`: one picture of the von Mises stress on the deformed mesh of a solve
// that `solver/solve` kept the ccx results of. The picture is for a person. It judges nothing, earns no credit and
// is read by no check: `fea.strength` and `fea.stiffness` read `solver/solve`'s numbers.

/**
 * What a `solver/render` request carries in `input`: the solve to draw, the core's own copy of ccx's results file of
 * that solve, and what the picture says besides the field. `solve` is the very `SolverSolveInput` the solve was
 * sent, less its `results`, so the provider reads the same mesh and group map, makes the same deck and checks the
 * results file against it, as a solve does: a file of another mesh, material, load or increment, cut short or with a
 * node twice, is refused with `invalid-params`. The host checks `input` against this definition before it sends the
 * request, and refuses an `image` that isn't a plain path beneath the request's `outDir`. The provider refuses, with
 * `invalid-params`, an `image` that names the request's mesh, group map or results file, or one that exists. It
 * draws the von Mises stress at each node on the mesh moved by its displacement, scaled so that the largest move is a
 * tenth of the bounding diagonal, and writes the PNG as an artifact of the role `image`. The picture says where the
 * part bends, never by how much.
 */
model SolverRenderInput {
  /** The solve's request, which the results file answers, with no `results` */
  solve: SolverSolveInput;

  /** The core's copy of ccx's results file the solve kept, which the solve wrote at its `results` as an artifact of the role `results` */
  results: AbsPath;

  /** The digest of that copy */
  resultsSha256: Sha256;

  /** Where the provider writes the PNG, under `outDir`. Its artifact role is `image` */
  image: AbsPath;

  /** The mesh level the picture is of, from 1, which it says */
  @minValue(1)
  @maxValue(64)
  level: integer;

  /** Whether the study that this level ended converged, which the picture says as `converged` or `not converged` */
  converged: boolean;

  /** The model's label (design-v8.7 §6, C-31), which the picture says in its own line */
  @minLength(1)
  @maxLength(200)
  label: string;
}

/**
 * What a `solver/render` result carries in `output`: the figures and the lines the picture says, so that what is
 * drawn is also data. The PNG itself holds the same lines in its `benchhand-caption` text chunk, a JSON array of
 * strings. A render that can't draw, such as a host with no offscreen graphics, is `unknown` with a reason that
 * names `fea.render_failed` and no `output`.
 */
model SolverRenderOutput {
  /** The identity of the solve the picture is of: the `solvedSha256` of `solve`, worked out as `solver/solve` does */
  solvedSha256: Sha256;

  /** The factor by which the displacement is drawn: the largest move is a tenth of the bounding diagonal, so a picture of a part that didn't move has the factor 1 */
  @minValueExclusive(0)
  scaleFactor: float64;

  /** The lines the picture says, top to bottom: the level, `converged` or `not converged`, the scale factor and the label */
  @minItems(4)
  @maxItems(4)
  caption: string[];

  /** The picture's width in pixels */
  @minValue(1)
  width: integer;

  /** The picture's height in pixels */
  @minValue(1)
  height: integer;
}

@@example(
  SolverRenderInput,
  #{
    solve: #{
      mesh: "/work/beam/out/BEAM-0001.msh",
      meshSha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      groupMap: "/work/beam/out/BEAM-0001.groups.json",
      material: #{ eMpa: 2000, nu: 0.35 },
      held: #[1],
      forces: #[#{ group: 2, forceN: #[0, 0, -10] }],
      excludeMm: 5,
    },
    results: "/work/beam/out/results.frd",
    resultsSha256: "6d1f0c8a4e2b9d7f3a5c1e8b0d4f6a2c9e7b5d3f1a8c6e4b2d0f9a7c5e3b1d8f",
    image: "/work/beam/out/tip.png",
    level: 3,
    converged: true,
    label: "homogeneous solid model; infill and orientation not modelled",
  }
);

@@example(
  SolverRenderOutput,
  #{
    solvedSha256: "6d1f0c8a4e2b9d7f3a5c1e8b0d4f6a2c9e7b5d3f1a8c6e4b2d0f9a7c5e3b1d8f",
    scaleFactor: 5.04,
    caption: #[
      "mesh level 3",
      "converged",
      "displacement scale x5.04",
      "homogeneous solid model; infill and orientation not modelled"
    ],
    width: 800,
    height: 600,
  }
);
