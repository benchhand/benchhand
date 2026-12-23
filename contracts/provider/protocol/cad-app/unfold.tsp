// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// cad-app/unfold: its params and result, and what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

union CadAppUnfoldParams {
  HookParamsBase,
}

union CadAppUnfoldResult {
  HookResultBase,
}

/**
 * What a `cad-app/unfold` request carries in `input`: one folded sheet-metal part for flatmat to unfold
 * (CAD-libraries D-44, amended 2026-12-16). The host checks `input` against this definition before it sends
 * the request, and refuses a `dxf` or `flatStep` that isn't a plain path beneath the request's `outDir`.
 */
model CadAppUnfoldInput {
  /** The part's folded sheet-metal solid, as a STEP. */
  step: AbsPath;

  /** The K-factor for the part's thickness, from the supplier capability profile (D-25). */
  @minValue(0)
  @maxValue(1)
  kFactor: float64;

  /** Where the provider writes the flat pattern's DXF, under `outDir`. Its artifact role is `dxf`. */
  dxf: AbsPath;

  /**
   * Where the provider writes a flat STEP, extruded from the pattern's outline and holes, under `outDir`. Its
   * artifact role is `flat-step`. Without it, no flat STEP is made.
   */
  flatStep?: AbsPath;
}

/** The flat pattern's bounding box in its own plane, in mm: flatmat's `FlatPattern.size`. */
model CadAppUnfoldFlatSize {
  @minValueExclusive(0)
  x: float64;

  @minValueExclusive(0)
  y: float64;
}

/** One row of the bend table, from flatmat's bend table. */
model CadAppUnfoldBend {
  kind: "bend" | "hem" | "sharp" | "joggle";
  direction: "up" | "down";

  /** The bend angle, in degrees: 90 for a right-angle bend, 180 for a hem. */
  @minValueExclusive(0)
  @maxValue(180)
  angle: float64;

  /** The inner bend radius, in mm. */
  @minValue(0)
  innerRadius: float64;

  @minValue(0)
  @maxValue(1)
  kFactor: float64;

  /** The bend allowance, in mm. */
  @minValue(0)
  bendAllowance: float64;

  /** The bend deduction, in mm; null where the setback is undefined, at 179 degrees and over. */
  bendDeduction: float64 | null;

  /** The outside setback, in mm; null where it is undefined, at 179 degrees and over. */
  outsideSetback: float64 | null;
}

/** A warning flatmat gave with the flat pattern. */
model CadAppUnfoldWarning {
  @pattern("^[A-Z][A-Z0-9_]{0,63}$")
  code: string;

  message: string;
}

/**
 * What a `cad-app/unfold` result carries in `output`. Every number is rounded to 6 decimal places, so
 * floating-point noise doesn't change the record. The host checks `output` against this definition, and holds
 * three rules the schema can't, because they join `coverage` with `output` and the artifacts: a `pass` has an
 * `output`, a `pass` has no warnings, and a `pass` lists a verified artifact at the input's `dxf` with role
 * `dxf`, and at its `flatStep`, when given, with role `flat-step`. A part flatmat refuses, such as one that
 * isn't sheet metal, is a `fail` with no `output`.
 */
model CadAppUnfoldOutput {
  /** The sheet thickness flatmat measured, in mm. */
  @minValueExclusive(0)
  thickness: float64;

  flatSize: CadAppUnfoldFlatSize;

  /** The flat pattern's area with its holes taken out, in mm². */
  @minValueExclusive(0)
  flatArea: float64;

  /** One row per bend, in flatmat's order. */
  bends: CadAppUnfoldBend[];

  warnings: CadAppUnfoldWarning[];
}

@@example(
  CadAppUnfoldInput,
  #{
    step: "/work/lamp/out/LMP-0007.step",
    kFactor: 0.44,
    dxf: "/work/lamp/out/LMP-0007.dxf",
  }
);

@@example(CadAppUnfoldFlatSize, #{ x: 66.523893, y: 20.0 });

@@example(
  CadAppUnfoldBend,
  #{
    kind: "hem",
    direction: "down",
    angle: 180.0,
    innerRadius: 1.0,
    kFactor: 0.44,
    bendAllowance: 4.523893,
    bendDeduction: null,
    outsideSetback: null,
  }
);

@@example(
  CadAppUnfoldWarning,
  #{
    code: "SHARP_BEND_ASSUMED_RADIUS",
    message: "bend 1 is sharp; an inner radius of 0.5 mm was assumed",
  }
);

@@example(
  CadAppUnfoldOutput,
  #{
    thickness: 2.0,
    flatSize: #{ x: 66.523893, y: 20.0 },
    flatArea: 1302.203535,
    bends: #[
      #{
        kind: "bend",
        direction: "up",
        angle: 90.0,
        innerRadius: 2.0,
        kFactor: 0.44,
        bendAllowance: 4.523893,
        bendDeduction: 3.476107,
        outsideSetback: 4.0,
      }
    ],
    warnings: #[],
  }
);
