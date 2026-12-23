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
 * (CAD-libraries D-44, amended 2026-12-16), with the K model that develops its bends and an optional block of
 * manufacturability checks. The host checks `input` against this definition before it sends
 * the request, and refuses a `dxf` or `flatStep` that isn't a plain path beneath the request's `outDir`.
 *
 * Exactly one K model is given, as `kFactor`, `kTable` or `kStandard`: the host refuses to send a request with none
 * or more than one, and a provider refuses one as `invalid-params`, because the schema can't say "exactly one" for
 * a receiver that drops unknown properties. A host that doesn't know the provider takes `kTable`, `kStandard` or
 * `check` sends `kFactor` alone.
 */
model CadAppUnfoldInput {
  /** The part's folded sheet-metal solid, as a STEP. */
  step: AbsPath;

  /** A scalar K-factor for every bend, from the supplier capability profile (D-25). */
  @minValue(0)
  @maxValue(1)
  kFactor?: float64;

  /**
   * K by inner radius over thickness, as rows in ascending `rOverT`, interpolated linearly between rows. A bend
   * whose r/t lies outside the rows gets the nearest row's K and a `K_EXTRAPOLATED` warning, so the unfold is
   * `unknown`, never a pass.
   */
  @minItems(1)
  @maxItems(64)
  kTable?: CadAppUnfoldKRow[];

  /** The K of DIN 6935 (K = k / 2), per bend by its r/t. A bend with r/t at or below 0.65 warns `K_OUTSIDE_STANDARD`. */
  kStandard?: "din6935";

  /** Where the provider writes the flat pattern's DXF, under `outDir`. Its artifact role is `dxf`. */
  dxf: AbsPath;

  /**
   * Where the provider writes a flat STEP, extruded from the pattern's outline and holes, under `outDir`. Its
   * artifact role is `flat-step`. Without it, no flat STEP is made.
   */
  flatStep?: AbsPath;

  /** Without it, the output has no `check`. */
  check?: CadAppUnfoldCheckInput;
}

/** One row of a K table: the K at an inner radius over thickness. */
model CadAppUnfoldKRow {
  @minValue(0)
  rOverT: float64;

  @minValue(0)
  @maxValue(1)
  k: float64;
}

/** A material's figures for the checks (flatmat's `Material`). The caller states them: the provider has no table of its own. */
model CadAppUnfoldMaterial {
  @minLength(1)
  @maxLength(64)
  name: string;

  /** Tensile strength in MPa, for the bending force. */
  @minValueExclusive(0)
  rmMpa: float64;

  /** The air-bent inner radius as a fraction of the die's V. */
  @minValueExclusive(0)
  @maxValue(1)
  airRadiusPct: float64;

  /** The smallest inner radius over thickness, for a bend line across the rolling direction. */
  @minValue(0)
  minROverT: float64;

  /** The same, for a bend line along the rolling direction. */
  @minValue(0)
  minROverTAlongGrain: float64;

  hemAllowed: boolean;

  /** The thickest sheet that can be hemmed, in mm; without it there is no limit. */
  @minValueExclusive(0)
  hemMaxT?: float64;
}

/** The press brake's tools, by flatmat's built-in catalogue names: a die is also `V<opening in mm>`. */
model CadAppUnfoldTooling {
  @minLength(1)
  @maxLength(64)
  punch: string;

  @minLength(1)
  @maxLength(64)
  die: string;
}

/**
 * The manufacturability checks to run on the flat pattern (flatmat's `check`). A rule that lacks an input it needs
 * doesn't run, and the output's `check.notRun` says so: it is never read as no finding.
 */
model CadAppUnfoldCheckInput {
  material: CadAppUnfoldMaterial;

  /** Without it the tool-angle and tool-length rules don't run, and the die's V comes from the thickness. */
  tooling?: CadAppUnfoldTooling;

  /** The press brake's largest force in kN; without it the tonnage rule doesn't run. */
  @minValueExclusive(0)
  maxForceKn?: float64;

  /** The rolling direction in the flat pattern's frame in degrees (0 is +X); without it every bend is held to the normal minimum radius. */
  rollingDirectionDeg?: float64;

  /** Overrides of flatmat's rule figures, by the field's name in camelCase, such as `minFlangeT`. An unknown name is refused. */
  @maxProperties(32)
  ruleOverrides?: Record<float64>;

  /** Rule codes to skip, such as `DFM_U_CHANNEL`. */
  @maxItems(64)
  disabledRules?: CadAppUnfoldDfmCode[];

  /**
   * Search a collision-free bend order with the tools (flatmat's `plan_bends`). It needs `tooling`: a plan against
   * tools the press brake may not have is no evidence about it. Without either, `check.notRun` lists the collision
   * rule with the field it lacked.
   */
  sequence?: boolean;
}

@pattern("^DFM_[A-Z0-9_]{1,60}$")
scalar CadAppUnfoldDfmCode extends string;

/** The flat pattern's bounding box in its own plane, in mm: flatmat's `FlatPattern.size`. */
model CadAppUnfoldFlatSize {
  @minValueExclusive(0)
  x: float64;

  @minValueExclusive(0)
  y: float64;
}

/** One row of the bend table, from flatmat's bend table. */
model CadAppUnfoldBend {
  /** flatmat's id of the bend, which `check` and the bend plan name it by. */
  @minValue(0)
  id?: int32;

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
 * the rules the schema can't, because they join `coverage` with `output`, the input and the artifacts: a `pass`
 * has an `output`, a `pass` has no warnings, a `pass` lists a verified artifact at the input's `dxf` with role
 * `dxf`, and at its `flatStep`, when given, with role `flat-step`, a `readback` agrees exactly when it has no
 * problems, a `pass` has no `readback` that disagrees, and an `output` has the `check` its input asked for. A
 * `pass` without a `readback`, an older provider's, is handed over as `unknown`: its DXF is unchecked. A part
 * flatmat refuses, such as one that isn't sheet metal, is a `fail` with no `output`.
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

  /** The K model the bends were developed with, as flatmat names it: `K=0.44`, `DIN 6935` or the table's name. */
  kModel?: string;

  /** What the provider read back from its own DXF. Without it the DXF is unchecked, and no check may rest on it. */
  readback?: CadAppUnfoldReadback;

  /** Present when the input had a `check`. */
  check?: CadAppUnfoldCheckOutput;
}

/** One way the DXF, read back with ezdxf, disagrees with the flat pattern. */
model CadAppUnfoldReadbackProblem {
  @pattern("^[a-z][a-z0-9-]{0,63}$")
  code: string;

  message: string;
}

/**
 * The provider's readback of the DXF it wrote, against the flat pattern: the units, the layers and the entity types
 * on them, the drawing plane, one curve per segment of each loop, no two curves of a cut layer along each other (a
 * length cut twice), the closed outline and holes, the outline's box and the net area against `flatSize` and
 * `flatArea`, and the bend lines and their labels. A DXF over the provider's read cap, or its entity, point or pair
 * budget, disagrees with one problem, and is not published.
 */
model CadAppUnfoldReadback {
  /** True only when `problems` is empty. */
  agrees: boolean;

  problems: CadAppUnfoldReadbackProblem[];
}

/** A finding of flatmat's `check`. */
model CadAppUnfoldFinding {
  code: CadAppUnfoldDfmCode;
  severity: "info" | "warning" | "error";
  message: string;

  /** The bend the finding is about. */
  @minValue(0)
  bend?: int32;

  /** Where in the flat pattern, in mm. */
  @minItems(2)
  @maxItems(2)
  at?: float64[];
}

/** What `check` measured on one bend. */
model CadAppUnfoldBendCheck {
  @minValue(0)
  id: int32;

  /** The die's V in mm. */
  @minValueExclusive(0)
  dieV: float64;

  /** The inner radius air bending in that V gives, in mm. */
  @minValue(0)
  airRadius: float64;

  /** The bending force in kN. */
  @minValue(0)
  forceKn: float64;

  /** The shortest flange the rules ask for, in mm. */
  @minValue(0)
  minFlange: float64;

  /** The flange on each side of the bend as measured, to the outer mould line, in mm. */
  @minItems(2)
  @maxItems(2)
  flanges: float64[];
}

/** One collision that blocks a bend in the press brake. */
model CadAppUnfoldCollision {
  @minValue(0)
  bend: int32;

  tool: "punch" | "clamp" | "die" | "beam";

  /** How far the bend had got, in degrees. */
  angleDeg: float64;

  @minItems(2)
  @maxItems(2)
  at: float64[];

  /** The bends made before it. */
  done: int32[];
}

/** One step of a bend order. */
model CadAppUnfoldBendStep {
  @minValue(0)
  bend: int32;

  /** The part is turned over before this bend. */
  flip: boolean;

  /** The part lies the other way round. */
  turned: boolean;
}

/** flatmat's bend plan: an order, or the collisions that block the bends it couldn't place. */
model CadAppUnfoldBendPlan {
  /** True when every bend of `steps` can be made in that order, and `steps` holds every bend the search placed. */
  feasible: boolean;

  order: int32[];
  steps: CadAppUnfoldBendStep[];
  collisions: CadAppUnfoldCollision[];

  /** Hems, joggles and lances, which have their own tools, and the bends not placed. */
  unchecked: int32[];

  /** The search's nodes; at flatmat's limit (2000) the search was cut short, so no order found is not "no order exists". */
  @minValue(0)
  nodes: int32;
}

/** A rule that didn't run, and the input it lacked. */
model CadAppUnfoldRuleNotRun {
  code: CadAppUnfoldDfmCode;

  /** The input field that was missing, such as `check.maxForceKn`. */
  needs: string;
}

/** What `check` returns. A finding list without `notRun` entries is not "no findings" for those rules. */
model CadAppUnfoldCheckOutput {
  /** The material's name. */
  material: string;

  /** The die's V in mm. */
  @minValueExclusive(0)
  dieV: float64;

  findings: CadAppUnfoldFinding[];
  bends: CadAppUnfoldBendCheck[];
  sequence?: CadAppUnfoldBendPlan;
  notRun: CadAppUnfoldRuleNotRun[];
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
    id: 1,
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
        id: 1,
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
    kModel: "K=0.44",
    readback: #{ agrees: true, problems: #[] },
    check: #{
      material: "steel",
      dieV: 12.0,
      findings: #[],
      bends: #[
        #{
          id: 1,
          dieV: 12.0,
          airRadius: 1.92,
          forceKn: 38.4,
          minFlange: 8.4,
          flanges: #[31.0, 31.0],
        }
      ],
      sequence: #{
        feasible: true,
        order: #[1],
        steps: #[#{ bend: 1, flip: false, turned: false }],
        collisions: #[],
        unchecked: #[],
        nodes: 1,
      },
      notRun: #[#{ code: "DFM_TONNAGE", needs: "check.maxForceKn" }],
    },
  }
);

@@example(
  CadAppUnfoldInput,
  #{
    step: "/work/lamp/out/LMP-0007.step",
    kTable: #[#{ rOverT: 0.5, k: 0.33 }, #{ rOverT: 2.0, k: 0.41 }],
    dxf: "/work/lamp/out/LMP-0007.dxf",
    check: #{
      material: #{
        name: "steel",
        rmMpa: 400.0,
        airRadiusPct: 0.16,
        minROverT: 0.5,
        minROverTAlongGrain: 1.0,
        hemAllowed: true,
        hemMaxT: 1.9,
      },
      tooling: #{ punch: "straight_88", die: "V12" },
      maxForceKn: 100.0,
      sequence: true,
    },
  }
);

@@example(CadAppUnfoldKRow, #{ rOverT: 0.5, k: 0.33 });

@@example(CadAppUnfoldTooling, #{ punch: "straight_88", die: "V12" });

@@example(
  CadAppUnfoldReadbackProblem,
  #{
    code: "insunits",
    message: "the DXF's $INSUNITS is 1 (inches), not 4 (millimetres)",
  }
);

@@example(CadAppUnfoldReadback, #{ agrees: true, problems: #[] });

@@example(
  CadAppUnfoldFinding,
  #{
    code: "DFM_FLANGE_TOO_SHORT",
    severity: "warning",
    message: "bend 1: flange 6.00 mm < 8.40 mm (V=12)",
    bend: 1,
    at: #[0.0, 10.0],
  }
);

@@example(
  CadAppUnfoldBendCheck,
  #{
    id: 1,
    dieV: 12.0,
    airRadius: 1.92,
    forceKn: 38.4,
    minFlange: 8.4,
    flanges: #[31.0, 31.0],
  }
);

@@example(
  CadAppUnfoldCollision,
  #{ bend: 2, tool: "punch", angleDeg: 90.0, at: #[12.5, 3.0], done: #[1] }
);

@@example(CadAppUnfoldBendStep, #{ bend: 1, flip: false, turned: false });

@@example(
  CadAppUnfoldBendPlan,
  #{
    feasible: false,
    order: #[1],
    steps: #[#{ bend: 1, flip: false, turned: false }],
    collisions: #[
      #{ bend: 2, tool: "punch", angleDeg: 90.0, at: #[12.5, 3.0], done: #[1] }
    ],
    unchecked: #[],
    nodes: 2,
  }
);

@@example(
  CadAppUnfoldRuleNotRun,
  #{ code: "DFM_TONNAGE", needs: "check.maxForceKn" }
);

@@example(
  CadAppUnfoldMaterial,
  #{
    name: "steel",
    rmMpa: 400.0,
    airRadiusPct: 0.16,
    minROverT: 0.5,
    minROverTAlongGrain: 1.0,
    hemAllowed: true,
    hemMaxT: 1.9,
  }
);

@@example(
  CadAppUnfoldCheckInput,
  #{
    material: #{
      name: "steel",
      rmMpa: 400.0,
      airRadiusPct: 0.16,
      minROverT: 0.5,
      minROverTAlongGrain: 1.0,
      hemAllowed: false,
    },
    maxForceKn: 100.0,
  }
);

@@example(
  CadAppUnfoldCheckOutput,
  #{
    material: "steel",
    dieV: 12.0,
    findings: #[],
    bends: #[
      #{
        id: 1,
        dieV: 12.0,
        airRadius: 1.92,
        forceKn: 38.4,
        minFlange: 8.4,
        flanges: #[31.0, 31.0],
      }
    ],
    notRun: #[#{ code: "DFM_TOOL_COLLISION", needs: "check.tooling" }],
  }
);
