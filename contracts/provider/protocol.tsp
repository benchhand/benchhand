// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/runtime.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/provider/protocol/")
@extension(
  "x-keyword-order",
  #[
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "uniqueItems"
  ]
)
namespace Provider.Protocol;

/** Message shapes of the benchhand provider protocol. Prose rules: docs/contract/provider-protocol.md. */
@summary("benchhand provider protocol")
@id("https://benchhand.github.io/benchhand/contracts/provider/protocol.schema.json")
@oneOf
@extension("x-version", "1.4.0")
@extension("x-protocol-version", 1)
union Protocol {
  Request,
  Notification,
  SuccessResponse,
  ErrorResponse,
}

@minValue(1)
@maxValue(9007199254740991)
scalar RequestId extends integer;

@minValue(1)
scalar ProtocolVersion extends integer;

union HookKind {
  "kernel",
  "cad-app",
  "solver",
  "collision",
  "renderer",
  "viewer",
  "process-check",
  "store",
  "policy",
  "cli",
}

@pattern("^[a-z][a-z0-9-]{0,63}$")
scalar HookId extends string;

@pattern("^([a-z][a-z0-9-]*|x-[a-z0-9-]+)$")
scalar FeatureName extends string;

/** Absolute POSIX path. */
@pattern("^/")
@minLength(2)
@extension("x-keyword-order", #["pattern", "minLength"])
scalar AbsPath extends string;

/** A SHA-256 digest, 64 lowercase hex digits. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^[0-9a-f]{64}$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar Sha256 extends string;

/** A `cli` entry's name, which the manifest and `cli/run` share. */
@pattern("^[a-z][a-z0-9-]*$")
scalar CliCommandName extends string;

model HookDecl {
  kind: HookKind;
  id: HookId;
}

model ErrorObject {
  code: integer;
  message: string;
  data: {
    code:
      | "parse-error"
      | "invalid-request"
      | "method-not-found"
      | "invalid-params"
      | "internal-error"
      | "protocol-version-unsupported"
      | "required-feature-missing"
      | "not-initialized"
      | "message-too-large"
      | "request-cancelled"
      | "input-unsupported"
      | "external-missing";
    supported?: {
      min: ProtocolVersion;
      max: ProtocolVersion;
    };
    fix?: string;
    detail?: unknown;
  };
}

model Limits {
  @minValue(65536)
  @maxValue(16777216)
  maxMessageBytes?: integer;

  @minValue(1)
  @maxValue(16)
  maxInFlight?: integer;
}

model InitializeParams {
  protocolVersion: ProtocolVersion;
  minProtocolVersion?: ProtocolVersion;
  host: {
    name: "benchhand";
    version: string;
  };
  capabilities: {
    @uniqueItems
    hooks: HookKind[];

    @uniqueItems
    features: FeatureName[];
  };
  limits: Limits;
  projectRoot?: AbsPath;
}

model InitializeResult {
  protocolVersion: ProtocolVersion;
  provider: {
    name: string;
    version: string;

    /** The provider's code digest, computed once per process. The provider reports it and the host doesn't verify it. What it hashes: specs/010-provider-runtime/research.md, R14. */
    codeDigest?: Sha256;
  };

  @minItems(1)
  hooks: HookDecl[];

  features: {
    required: FeatureName[];
    optional: FeatureName[];
  };
  limits: Limits;
  needs: Needs;

  /** The runtime report of the provider's process, such as FreeCAD's version and each addon's commit, sent once per process. The provider reports it and the host doesn't verify it. The host keeps it for that process, and spec 011's provenance stamp carries it. Its one shape is common/runtime's RuntimeReport. */
  runtime?: Common.Runtime.RuntimeReport;
}

model Needs {
  freecad: boolean;
  chromium: boolean;
  network: boolean;
}

model CancelParams {
  id: RequestId;
}

model ProgressParams {
  id: RequestId;

  @minValue(0)
  @maxValue(1)
  fraction?: float64;

  @maxLength(500)
  message?: string;

  @maxLength(80)
  stage?: string;
}

model LogParams {
  level: "debug" | "info" | "warning" | "error";

  @maxLength(4000)
  message: string;

  data?: unknown;
}

model Artifact {
  path: AbsPath;
  mediaType: string;

  @pattern("^[a-z][a-z0-9-]*$")
  role: string;

  @minValue(0)
  bytes: integer;

  sha256: Sha256;
}

@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "unknown" } } },
      then: #{ required: #["reason"] },
    }
  ]
)
model Coverage {
  status: "pass" | "fail" | "unknown";
  reason?: string;
}

model HookParamsBase {
  projectRoot: AbsPath;
  outDir: AbsPath;
  input: {
    ...Record<unknown>;
  };
}

model HookResultBase {
  coverage: Coverage;
  artifacts: Artifact[];
  nondeterministic?: boolean;
  output?: {
    ...Record<unknown>;
  };
}

model KernelBuildPart {
  @pattern("^[A-Z0-9][A-Z0-9-]{1,31}$")
  pn: string;

  name?: string;
  `model`: AbsPath;
  modelFrame?: string;
  step: AbsPath;
  manufactureStep?: AbsPath;
}

union KernelBuildParams {
  HookParamsBase,
}

model KernelBuildPartResult {
  @pattern("^[A-Z0-9][A-Z0-9-]{1,31}$")
  pn: string;

  status: "pass" | "fail";
  error?: string;

  @minValue(0)
  seconds?: float64;
}

union KernelBuildResult {
  HookResultBase,
}

union KernelExportParams {
  HookParamsBase,
}

union KernelExportResult {
  HookResultBase,
}

union KernelInspectParams {
  HookParamsBase,
}

union KernelInspectResult {
  HookResultBase,
}

union CadAppDrawingParams {
  HookParamsBase,
}

union CadAppDrawingResult {
  HookResultBase,
}

union CadAppAssemblyParams {
  HookParamsBase,
}

union CadAppAssemblyResult {
  HookResultBase,
}

union CadAppFemParams {
  HookParamsBase,
}

union CadAppFemResult {
  HookResultBase,
}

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

union SolverSolveParams {
  HookParamsBase,
}

union SolverSolveResult {
  HookResultBase,
}

union CollisionCheckParams {
  HookParamsBase,
}

union CollisionCheckResult {
  HookResultBase,
}

union CollisionSweepParams {
  HookParamsBase,
}

union CollisionSweepResult {
  HookResultBase,
}

union RendererRenderParams {
  HookParamsBase,
}

union RendererRenderResult {
  HookResultBase,
}

union RendererSnapshotParams {
  HookParamsBase,
}

union RendererSnapshotResult {
  HookResultBase,
}

union ViewerShowParams {
  HookParamsBase,
}

union ViewerShowResult {
  HookResultBase,
}

union ViewerCompareParams {
  HookParamsBase,
}

union ViewerCompareResult {
  HookResultBase,
}

union ViewerCaptureParams {
  HookParamsBase,
}

union ViewerCaptureResult {
  HookResultBase,
}

union ProcessCheckCheckParams {
  HookParamsBase,
}

union ProcessCheckCheckResult {
  HookResultBase,
}

union StorePutParams {
  HookParamsBase,
}

union StorePutResult {
  HookResultBase,
}

union StoreGetParams {
  HookParamsBase,
}

union StoreGetResult {
  HookResultBase,
}

union StoreListParams {
  HookParamsBase,
}

union StoreListResult {
  HookResultBase,
}

union PolicyEvaluateParams {
  HookParamsBase,
}

union PolicyEvaluateResult {
  HookResultBase,
}

model CliRunInput {
  command: CliCommandName;

  /** The words after the entry's name, possibly none. */
  args: string[];
}

model CliRunParams {
  ...OmitProperties<HookParamsBase, "input">;
  input: CliRunInput;
}

union CliRunResult {
  HookResultBase,
}

union Method {
  "initialize",
  "initialized",
  "shutdown",
  "exit",
  "$/cancelRequest",
  "$/progress",
  "$/log",
  "kernel/build",
  "kernel/export",
  "kernel/inspect",
  "cad-app/drawing",
  "cad-app/assembly",
  "cad-app/fem",
  "cad-app/unfold",
  "solver/solve",
  "collision/check",
  "collision/sweep",
  "renderer/render",
  "renderer/snapshot",
  "viewer/show",
  "viewer/compare",
  "viewer/capture",
  "process-check/check",
  "store/put",
  "store/get",
  "store/list",
  "policy/evaluate",
  "cli/run",
}

model Request {
  jsonrpc: "2.0";
  id: RequestId;
  method: Method;
  params?: unknown;
}

model Notification {
  jsonrpc: "2.0";
  method: Method;
  params?: unknown;
}

model SuccessResponse {
  jsonrpc: "2.0";
  id: RequestId;
  result: unknown;
}

model ErrorResponse {
  jsonrpc: "2.0";

  @oneOf
  id: RequestId | null;

  error: ErrorObject;
}

/** Numeric code for each data.code. */
@extension(
  "const",
  #{
    `parse-error`: -32700,
    `invalid-request`: -32600,
    `method-not-found`: -32601,
    `invalid-params`: -32602,
    `internal-error`: -32603,
    `protocol-version-unsupported`: -32001,
    `required-feature-missing`: -32002,
    `not-initialized`: -32003,
    `message-too-large`: -32004,
    `request-cancelled`: -32005,
    `input-unsupported`: -32006,
    `external-missing`: -32007,
  }
)
union ErrorCodes {
  unknown,
}

@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: #{
      protocolVersion: 1,
      minProtocolVersion: 1,
      host: #{ name: "benchhand", version: "0.1.0" },
      capabilities: #{
        hooks: #["kernel"],
        features: #["progress", "artifacts", "cancel"],
      },
      limits: #{ maxMessageBytes: 16777216, maxInFlight: 16 },
      projectRoot: "/work/lamp",
    },
  }
);
@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    method: "$/progress",
    params: #{ id: 2, fraction: 0.5, message: "LMP-0003 built" },
  }
);
@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    id: 3,
    error: #{
      code: -32007,
      message: "FreeCAD 1.0.2 is not a supported version",
      data: #{
        code: "external-missing",
        fix: "Run `benchhand setup` to install FreeCAD 1.1.4.",
      },
    },
  }
);

@@example(HookDecl, #{ kind: "kernel", id: "build123d" });

@@example(
  ErrorObject,
  #{
    code: -32602,
    message: "params.input.parts is missing",
    data: #{ code: "invalid-params" },
  }
);

@@example(Limits, #{ maxMessageBytes: 16777216, maxInFlight: 4 });

@@example(
  InitializeParams,
  #{
    protocolVersion: 1,
    host: #{ name: "benchhand", version: "0.1.0" },
    capabilities: #{ hooks: #["kernel"], features: #["progress", "cancel"] },
    limits: #{ maxMessageBytes: 16777216, maxInFlight: 16 },
    projectRoot: "/work/lamp",
  }
);

@@example(
  InitializeResult,
  #{
    protocolVersion: 1,
    provider: #{ name: "benchhand-build123d", version: "0.1.0" },
    hooks: #[#{ kind: "kernel", id: "build123d" }],
    features: #{ required: #[], optional: #["progress"] },
    limits: #{ maxInFlight: 4 },
    needs: #{ freecad: false, chromium: false, network: false },
  }
);

@@example(
  InitializeResult,
  #{
    protocolVersion: 1,
    provider: #{
      name: "benchhand-build123d",
      version: "0.1.0",
      codeDigest: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    },
    hooks: #[#{ kind: "kernel", id: "build123d" }],
    features: #{ required: #[], optional: #["progress"] },
    limits: #{ maxInFlight: 4 },
    needs: #{ freecad: false, chromium: false, network: false },
  }
);

@@example(
  InitializeResult,
  #{
    protocolVersion: 1,
    provider: #{
      name: "benchhand-freecad",
      version: "0.1.0",
      codeDigest: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    },
    hooks: #[#{ kind: "cad-app", id: "freecad" }],
    features: #{ required: #[], optional: #["progress"] },
    limits: #{ maxInFlight: 4 },
    needs: #{ freecad: true, chromium: false, network: false },
    runtime: #{
      name: "freecad",
      version: "1.0.2",
      addons: #[
        #{
          url: "https://github.com/shaise/FreeCAD_FastenersWB",
          commit: "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
        }
      ],
    },
  }
);

@@example(Needs, #{ freecad: true, chromium: false, network: false });

@@example(CancelParams, #{ id: 7 });

@@example(
  ProgressParams,
  #{ id: 7, fraction: 0.25, message: "LMP-0003 built", stage: "build" }
);

@@example(
  LogParams,
  #{
    level: "warning",
    message: "fillet radius clamped to 0.4 mm",
    data: #{ pn: "LMP-0003" },
  }
);

@@example(
  Artifact,
  #{
    path: "/work/lamp/out/LMP-0003.step",
    mediaType: "model/step",
    role: "step",
    bytes: 48213,
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  }
);

@@example(Coverage, #{ status: "pass" });
@@example(Coverage, #{ status: "unknown", reason: "no mesh for LMP-0004" });

@@example(
  HookParamsBase,
  #{
    projectRoot: "/work/lamp",
    outDir: "/work/lamp/out",
    input: #{ parts: #["LMP-0003"] },
  }
);

@@example(
  HookResultBase,
  #{
    coverage: #{ status: "pass" },
    artifacts: #[
      #{
        path: "/work/lamp/out/LMP-0003.step",
        mediaType: "model/step",
        role: "step",
        bytes: 48213,
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      }
    ],
    output: #{},
  }
);

@@example(
  KernelBuildPart,
  #{
    pn: "LMP-0003",
    name: "arm link",
    `model`: "/work/lamp/design/parts/LMP-0003/model.py",
    step: "/work/lamp/out/LMP-0003.step",
  }
);

@@example(
  KernelBuildPartResult,
  #{ pn: "LMP-0003", status: "pass", seconds: 1.8 }
);
@@example(
  KernelBuildPartResult,
  #{ pn: "LMP-0004", status: "fail", error: "fillet failed" }
);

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

@@example(
  Request,
  #{
    jsonrpc: "2.0",
    id: 7,
    method: "kernel/build",
    params: #{
      projectRoot: "/work/lamp",
      outDir: "/work/lamp/out",
      input: #{},
    },
  }
);

@@example(CliRunInput, #{ command: "probe", args: #[] });

@@example(
  CliRunParams,
  #{
    projectRoot: "/work/lamp",
    outDir: "/work/lamp/out",
    input: #{ command: "probe", args: #["--verbose"] },
  }
);

@@example(
  Request,
  #{
    jsonrpc: "2.0",
    id: 8,
    method: "cli/run",
    params: #{
      projectRoot: "/work/lamp",
      outDir: "/work/lamp/out",
      input: #{ command: "probe", args: #[] },
    },
  }
);

@@example(
  Notification,
  #{ jsonrpc: "2.0", method: "$/cancelRequest", params: #{ id: 7 } }
);

@@example(
  SuccessResponse,
  #{
    jsonrpc: "2.0",
    id: 7,
    result: #{ coverage: #{ status: "pass" }, artifacts: #[] },
  }
);

@@example(
  ErrorResponse,
  #{
    jsonrpc: "2.0",
    id: null,
    error: #{
      code: -32700,
      message: "invalid JSON",
      data: #{ code: "parse-error" },
    },
  }
);
