// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../model/diff.tsp";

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

// ---- The kernel hook bodies (spec 016, FR-001 to FR-005, FR-034, FR-039, FR-058; research R2, R17) --------
// KernelBuildParams, KernelBuildResult, KernelExportParams, KernelExportResult, KernelInspectParams and
// KernelInspectResult stay the hook-base unions, and KernelBuildPart and KernelBuildPartResult keep their
// fields: protocol 1.2.1 is in a release tag, and closing them would be a major change during the rc series
// (the lead's ruling for cad-app/unfold, 2026-12-16). The definitions below are what each request carries in
// `input` and each result in `output`, so the change is additive.

/** A part number, as `KernelBuildPart` has it */
@pattern("^[A-Z0-9][A-Z0-9-]{1,31}$")
scalar KernelPartNumber extends string;

/** The kernel a part's model.py declares in its inline header (FR-008) */
union KernelName {
  "cadquery",
  "build123d",
}

/** A sealed version's label */
@pattern("^v[1-9][0-9]*$")
scalar KernelVersionLabel extends string;

// A path relative to the request's `outDir`, with / separators and no .. segment
@extension("x-inline", true)
@minLength(1)
@pattern("^[^/\\\\][^\\\\]*$")
@extension("not", #{ pattern: "(^|/)\\.\\.(/|$)" })
scalar KernelOutDirPath extends string;

/** A file with the sha256 the provider checks before it reads it */
model KernelFileRef {
  path: AbsPath;
  sha256: Sha256;
}

/** The kernel a result ran with: its name, its version and every pinned distribution, from the host's resolved environment inputs (FR-005, FR-072). Spec 011's provenance stamp carries them */
model KernelRuntime {
  name: KernelName;

  @minLength(1)
  version: string;

  /** Every pinned distribution of the provider's environment, the kernel's included */
  @minItems(1)
  pins: {
    @minLength(1)
    name: string;

    @minLength(1)
    version: string;
  }[];
}

/** What a `kernel/build` request carries in `input`: a `parts` stage, one per kernel provider with parts to build, then one `assemble` stage (FR-057, FR-058) */
@oneOf
union KernelBuildInput {
  KernelBuildPartsInput,
  KernelBuildAssembleInput,
}

/** The `parts` stage: the parts this provider builds. The parts are unique by `pn`, every part names this provider's kernel, and the result follows their order (FR-002) */
model KernelBuildPartsInput {
  stage: "parts";

  @minItems(1)
  parts: KernelPartRequest[];

  /** The host's kernel.build_workers, already capped by the CPU count and the number of parts (FR-018) */
  @minValue(1)
  @maxValue(64)
  workers: integer;

  /** The pinned font, required when a part has text; no system font is used (FR-027) */
  font?: KernelFileRef;
}

/** One part to build (FR-002, FR-008, FR-025, FR-026) */
model KernelPartRequest {
  pn: KernelPartNumber;

  /** Written as the STEP product name, encoded as data (FR-022, FR-029) */
  @minLength(1)
  name?: string;

  /** The part's model.py */
  `model`: AbsPath;

  /** From the part record's model_frame */
  modelFrame?: "assembly_zero" | "part_local";

  /** From the model.py inline header; a different value fails the part (FR-008) */
  kernel: KernelName;

  /** Where the part's files go, each under `outDir` */
  outputs: {
    step: AbsPath;
    glb: AbsPath;
    manufactureStep?: AbsPath;
  };

  /** The part record's different manufacturing state and its volume tolerance (FR-026) */
  manufacture?: {
    @pattern("^[a-z][a-z0-9_]*$")
    state: string;

    @minProperties(1)
    tolerance: {
      /** allowed |V_manufactured - V_installed| / V_installed */
      @minValueExclusive(0)
      @maxValue(0.1)
      rel?: float64;

      /** the absolute floor of the allowed volume difference, in mm³ */
      @minValueExclusive(0)
      @maxValue(1000)
      absMm3?: float64;
    };
  };

  /** The solid count the record declares, for the read-back (FR-025) */
  @minValue(1)
  expectedSolids: integer;
}

/** The `assemble` stage: the product and scene files of each exported model, from the trees and the verified geometry of every part a leaf names, whichever kernel built it or whether it was reused (FR-021, FR-058). `geometry` holds exactly one entry for each part a leaf of any tree names, and no other */
model KernelBuildAssembleInput {
  stage: "assemble";

  /** One per exported model, an assembly or a single part */
  @minItems(1)
  trees: ExportTree[];

  @minItems(1)
  geometry: PartGeometry[];

  /** One per tree, each path under `outDir` */
  @minItems(1)
  outputs: {
    `model`: KernelModelName;
    productStep: AbsPath;
    sceneStep: AbsPath;
    productGlb: AbsPath;
    sceneGlb: AbsPath;
  }[];
}

/** An exported model: an assembly or subassembly id, or a part number */
@extension("x-inline", true)
@pattern("^([a-z][a-z0-9_-]*|[A-Z0-9][A-Z0-9-]{1,31})$")
scalar KernelModelName extends string;

/** A part's verified geometry: a host verified copy (spec 010 FR-015), or a stored output that passed the reuse check (FR-020). The provider hashes each file before it reads it, and fails the request with kernel.geometry_mismatch on a difference. source is for the log and the payload only */
model PartGeometry {
  pn: KernelPartNumber;
  step: KernelFileRef;
  glb: KernelFileRef;
  source: "built" | "reused";
}

/** One exported model's product and scene trees, from spec 006's resolver (research R14) */
model ExportTree {
  `model`: KernelModelName;
  product: ExportTreeNode;
  scene: ExportTreeNode;
}

/** A group of the tree: a subassembly or a reserved group */
model ExportTreeNode {
  /** A subassembly id or a reserved group name */
  @pattern("^[a-z][a-z0-9_-]*$")
  key: string;

  @minLength(1)
  label: string;

  hidden: boolean;
  children: ExportTreeChild[];
}

@oneOf
union ExportTreeChild {
  ExportTreeNode,
  ExportTreeLeaf,
}

/** One occurrence of a part. Its pn resolves to the part's PartGeometry, so it carries no path */
model ExportTreeLeaf {
  @pattern("^[a-z][a-z0-9_-]*$")
  occurrence: string;

  pn: KernelPartNumber;

  /** A 4×4 row-major matrix, in mm */
  @minItems(16)
  @maxItems(16)
  placement: float64[];
}

/** What a `kernel/build` result carries in `output`: the request's stage, and the kernel it ran with */
@oneOf
union KernelBuildOutput {
  KernelBuildPartsOutput,
  KernelBuildAssembleOutput,
}

model KernelBuildPartsOutput {
  stage: "parts";
  kernel: KernelRuntime;

  /** One per requested part, in request order (FR-002) */
  @minItems(1)
  parts: KernelPartResult[];
}

/** A part's build: pass or fail */
union KernelPartStatus {
  "pass",
  "fail",
}

/** One part's build. A fail carries its error and no record, and a pass its record and no error (FR-003) */
@extension("if", #{ properties: #{ status: #{ `const`: "fail" } } })
@extension("then", #{ required: #["error"], not: #{ required: #["record"] } })
@extension("else", #{ required: #["record"], not: #{ required: #["error"] } })
model KernelPartResult {
  pn: KernelPartNumber;
  status: KernelPartStatus;

  @minValue(0)
  seconds?: float64;

  /** The failure and its location, so the envelope's first finding names the part number, the file and the line (FR-003). code names the rule, such as kernel.glb_disagrees, kernel.agreement_unknown or kernel.worker_died */
  error?: {
    @pattern("^[a-z][a-z0-9]*(\\.[a-z0-9_]+)+$")
    code: string;

    @minLength(1)
    message: string;

    /** The file, relative to the project root */
    @minLength(1)
    @pattern("^[^/\\\\][^\\\\]*$")
    @extension("not", #{ pattern: "(^|/)\\.\\.(/|$)" })
    file?: string;

    @minValue(1)
    line?: integer;
  };

  /** Kernel warnings, for diagnosis only (FR-046) */
  warnings: string[];

  /** The part's PartBuildRecord, relative to `outDir`, with / separators and no .. segment */
  record?: KernelOutDirPath;
}

model KernelBuildAssembleOutput {
  stage: "assemble";
  kernel: KernelRuntime;

  /** One per tree, in request order; each file is also listed as an artifact */
  @minItems(1)
  models: {
    `model`: KernelModelName;

    @minItems(1)
    files: KernelFileRef[];
  }[];
}

/** A built version: a sealed label, or the staged build of a job */
@oneOf
union KernelVersionRef {
  KernelVersionLabel,
  KernelStagedVersion,
}

/** The staged build of a job, by its job id */
model KernelStagedVersion {
  @pattern("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
  staged: string;
}

/** What a `kernel/export` request carries in `input` (FR-030 to FR-033): the version's geometry, which the host resolved, and each part's colour and material from its record. `geometry` holds exactly one entry per part of `parts` */
model KernelExportInput {
  version: KernelVersionRef;

  @minItems(1)
  geometry: PartGeometry[];

  @minItems(1)
  parts: {
    pn: KernelPartNumber;

    /** sRGB #RRGGBB */
    @pattern("^#[0-9A-F]{6}$")
    colour?: string;

    @minLength(1)
    material?: string;
  }[];

  @minItems(1)
  @uniqueItems
  formats: ("stl" | "3mf")[];
}

/** What a `kernel/export` result carries in `output`: each file, also listed as an artifact, and each mesh check (FR-033) */
model KernelExportOutput {
  kernel: KernelRuntime;
  files: {
    pn: KernelPartNumber;
    format: "stl" | "3mf";
    path: AbsPath;
    sha256: Sha256;

    @minValue(0)
    bytes: integer;
  }[];
  checks: {
    pn: KernelPartNumber;
    format: "stl" | "3mf";
    closed: boolean;
    outward: boolean;

    /** The crack found, when the mesh has one */
    @minLength(1)
    crack?: string;
  }[];
}

/** What a `kernel/inspect` request carries in `input`: one operation. Each takes a version and its geometry, which the host resolved; step_query takes one STEP file instead, and diff the two versions' pairs and the budget in force (FR-034 to FR-040) */
@oneOf
union KernelInspectInput {
  KernelMeasureInput,
  KernelSectionInput,
  KernelMassPropsInput,
  KernelInterferenceInput,
  KernelInspectPartsInput,
  KernelStepQueryInput,
  KernelDiffInput,
}

alias KernelVersionGeometry = {
  version: KernelVersionRef;

  @minItems(1)
  geometry: PartGeometry[];
};

/** What a measure starts or ends at: a part, a face of a part by its B-rep index, or a point */
@oneOf
union KernelMeasureRef {
  KernelPartRef,
  KernelFaceRef,
  KernelPointRef,
}

model KernelPartRef {
  pn: KernelPartNumber;
}

model KernelFaceRef {
  pn: KernelPartNumber;

  @minValue(0)
  face: integer;
}

model KernelPointRef {
  @minItems(3)
  @maxItems(3)
  point: float64[];
}

model KernelMeasureInput {
  operation: "measure";
  ...KernelVersionGeometry;
  from: KernelMeasureRef;
  to: KernelMeasureRef;
}

model KernelSectionInput {
  operation: "section";
  ...KernelVersionGeometry;
  plane: {
    @minItems(3)
    @maxItems(3)
    origin: float64[];

    @minItems(3)
    @maxItems(3)
    normal: float64[];
  };
  parts?: KernelPartNumber[];
}

model KernelMassPropsInput {
  operation: "mass_props";
  ...KernelVersionGeometry;
  parts?: KernelPartNumber[];

  /** Each part's density from its record's material; a part without one gets no mass */
  densities?: {
    pn: KernelPartNumber;

    @minValueExclusive(0)
    gPerCm3: float64;
  }[];
}

model KernelInterferenceInput {
  operation: "interference";
  ...KernelVersionGeometry;

  /** The placed occurrences to check */
  @minItems(2)
  occurrences: ExportTreeLeaf[];

  /** The pairs to check, by occurrence; absent checks every pair */
  pairs?: {
    @pattern("^[a-z][a-z0-9_-]*$")
    a: string;

    @pattern("^[a-z][a-z0-9_-]*$")
    b: string;
  }[];
}

model KernelInspectPartsInput {
  operation: "inspect";
  ...KernelVersionGeometry;
  parts?: KernelPartNumber[];
}

/** A read-only query of a STEP file outside the record (FR-035). A query the provider can't answer, such as a face index the file doesn't hold, gives one kernel.query_invalid */
model KernelStepQueryInput {
  operation: "step_query";
  step: AbsPath;

  @minItems(1)
  @uniqueItems
  select: ("faces" | "bounds" | "solids" | "volume" | "distances")[];

  /** The distances to measure when select names distances, between B-rep faces by index */
  distances?: {
    @minValue(0)
    fromFace: integer;

    @minValue(0)
    toFace: integer;
  }[];
}

/** The diff operation: the parts the host's fast path couldn't decide, each with its STEP in both versions, and the budget in force, above 0 (FR-039, FR-040; research R13) */
model KernelDiffInput {
  operation: "diff";
  a: KernelVersionLabel;
  b: KernelVersionLabel;

  @minValueExclusive(0)
  budget_s: float64;

  @minItems(1)
  pairs: {
    pn: KernelPartNumber;
    a: KernelFileRef;
    b: KernelFileRef;
  }[];
}

/** OCCT's strict Boolean argument check: pass, fail, or not_run when the part has no Boolean to check */
union KernelStrictBooleanStatus {
  "pass",
  "fail",
  "not_run",
}

/** What a `kernel/inspect` result carries in `output`: the operation's measured values, each with its unit in its name, or the diff, or one kernel.query_invalid for a malformed query. No output holds a verdict over the record (FR-034, FR-035) */
@oneOf
union KernelInspectOutput {
  KernelMeasureOutput,
  KernelSectionOutput,
  KernelMassPropsOutput,
  KernelInterferenceOutput,
  KernelInspectPartsOutput,
  KernelStepQueryOutput,
  KernelDiffOutput,
  KernelQueryInvalidOutput,
}

/** Axis-aligned bounds, in mm */
@extension("x-inline", true)
model KernelBounds {
  @minItems(3)
  @maxItems(3)
  min: float64[];

  @minItems(3)
  @maxItems(3)
  max: float64[];
}

model KernelMeasureOutput {
  operation: "measure";
  kernel: KernelRuntime;
  values: {
    @minValue(0)
    distance_mm: float64;

    method: "exact";
  };
}

model KernelSectionOutput {
  operation: "section";
  kernel: KernelRuntime;
  values: {
    @minValue(0)
    area_mm2: float64;

    @minValue(0)
    perimeter_mm: float64;

    /** The section drawing, also listed as an artifact */
    svg?: AbsPath;
  };
}

model KernelMassPropsOutput {
  operation: "mass_props";
  kernel: KernelRuntime;
  values: {
    parts: {
      pn: KernelPartNumber;

      @minValue(0)
      volume_mm3: float64;

      /** Absent when the part has no density */
      @minValue(0)
      mass_g?: float64;

      @minItems(3)
      @maxItems(3)
      centre_mm: float64[];
    }[];
  };
}

model KernelInterferenceOutput {
  operation: "interference";
  kernel: KernelRuntime;
  values: {
    pairs: {
      @pattern("^[a-z][a-z0-9_-]*$")
      a: string;

      @pattern("^[a-z][a-z0-9_-]*$")
      b: string;

      @minValue(0)
      overlap_mm3: float64;
    }[];
  };
}

model KernelInspectPartsOutput {
  operation: "inspect";
  kernel: KernelRuntime;
  values: {
    parts: {
      pn: KernelPartNumber;
      valid: boolean;

      @minValue(0)
      solids: integer;

      /** OCCT's strict Boolean argument check, a report and never a gate (FR-036) */
      strict_boolean: {
        status: KernelStrictBooleanStatus;
        failures: string[];
      };

      @minValue(0)
      faces: integer;

      bounds_mm: KernelBounds;
    }[];
  };
}

model KernelStepQueryOutput {
  operation: "step_query";
  kernel: KernelRuntime;

  @minProperties(1)
  values: {
    @minValue(0)
    faces?: integer;

    bounds_mm?: KernelBounds;

    @minValue(0)
    solids?: integer;

    @minValue(0)
    volume_mm3?: float64;

    distances?: {
      @minValue(0)
      fromFace: integer;

      @minValue(0)
      toFace: integer;

      @minValue(0)
      distance_mm: float64;
    }[];
  };
}

/** The diff's rows for the pairs the host sent; the host merges them with its fast-path rows into model.diff's payload */
model KernelDiffOutput {
  operation: "diff";
  kernel: KernelRuntime;
  diff: Models.Diff.VersionDiffResult;
}

/** A malformed query: one finding, and no value (FR-035) */
model KernelQueryInvalidOutput {
  operation:
    | "measure"
    | "section"
    | "mass_props"
    | "interference"
    | "inspect"
    | "step_query"
    | "diff";
  kernel: KernelRuntime;
  invalid: {
    code: "kernel.query_invalid";

    @minLength(1)
    message: string;
  };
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
  KernelFileRef,
  #{
    path: "/work/lamp/out/LMP-0003.step",
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  }
);

@@example(
  KernelRuntime,
  #{
    name: "build123d",
    version: "0.9.1",
    pins: #[
      #{ name: "build123d", version: "0.9.1" },
      #{ name: "bd_warehouse", version: "0.4.0" },
      #{ name: "bd_materials", version: "0.2.6" }
    ],
  }
);

@@example(
  KernelBuildInput,
  #{
    stage: "parts",
    parts: #[
      #{
        pn: "LMP-0003",
        `model`: "/work/lamp/design/parts/LMP-0003/model.py",
        kernel: "build123d",
        outputs: #{
          step: "/work/lamp/out/LMP-0003.step",
          glb: "/work/lamp/out/LMP-0003.glb",
        },
        expectedSolids: 1,
      }
    ],
    workers: 1,
  }
);
@@example(
  KernelBuildInput,
  #{
    stage: "assemble",
    trees: #[
      #{
        `model`: "LMP-0003",
        product: #{
          key: "product",
          label: "LMP-0003",
          hidden: false,
          children: #[
            #{
              occurrence: "arm",
              pn: "LMP-0003",
              placement: #[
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
        scene: #{
          key: "scene",
          label: "LMP-0003",
          hidden: false,
          children: #[
            #{
              occurrence: "arm",
              pn: "LMP-0003",
              placement: #[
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
      }
    ],
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/out/verified/LMP-0003.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/out/verified/LMP-0003.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      }
    ],
    outputs: #[
      #{
        `model`: "LMP-0003",
        productStep: "/work/lamp/out/LMP-0003/product.step",
        sceneStep: "/work/lamp/out/LMP-0003/scene.step",
        productGlb: "/work/lamp/out/LMP-0003/product.glb",
        sceneGlb: "/work/lamp/out/LMP-0003/scene.glb",
      }
    ],
  }
);

@@example(
  KernelBuildPartsInput,
  #{
    stage: "parts",
    parts: #[
      #{
        pn: "LMP-0003",
        name: "arm link",
        `model`: "/work/lamp/design/parts/LMP-0003/model.py",
        modelFrame: "part_local",
        kernel: "build123d",
        outputs: #{
          step: "/work/lamp/out/LMP-0003.step",
          glb: "/work/lamp/out/LMP-0003.glb",
        },
        expectedSolids: 1,
      },
      #{
        pn: "LMP-0007",
        `model`: "/work/lamp/design/parts/LMP-0007/model.py",
        kernel: "build123d",
        outputs: #{
          step: "/work/lamp/out/LMP-0007.step",
          glb: "/work/lamp/out/LMP-0007.glb",
          manufactureStep: "/work/lamp/out/LMP-0007.manufacture.step",
        },
        manufacture: #{ state: "flat", tolerance: #{ rel: 0.005 } },
        expectedSolids: 1,
      }
    ],
    workers: 2,
    font: #{
      path: "/work/lamp/fonts/osifont.ttf",
      sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    },
  }
);

@@example(
  KernelPartRequest,
  #{
    pn: "LMP-0004",
    `model`: "/work/lamp/design/parts/LMP-0004/model.py",
    kernel: "cadquery",
    outputs: #{
      step: "/work/lamp/out/LMP-0004.step",
      glb: "/work/lamp/out/LMP-0004.glb",
    },
    expectedSolids: 2,
  }
);

@@example(
  KernelBuildAssembleInput,
  #{
    stage: "assemble",
    trees: #[
      #{
        `model`: "lamp",
        product: #{
          key: "product",
          label: "Desk lamp",
          hidden: false,
          children: #[
            #{
              key: "arm",
              label: "Arm",
              hidden: false,
              children: #[
                #{
                  occurrence: "arm-lower",
                  pn: "LMP-0003",
                  placement: #[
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
                    40.0,
                    0.0,
                    0.0,
                    0.0,
                    1.0
                  ],
                }
              ],
            }
          ],
        },
        scene: #{
          key: "scene",
          label: "Desk lamp",
          hidden: false,
          children: #[
            #{
              occurrence: "arm-lower",
              pn: "LMP-0003",
              placement: #[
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
                40.0,
                0.0,
                0.0,
                0.0,
                1.0
              ],
            },
            #{
              key: "context",
              label: "Context",
              hidden: true,
              children: #[
                #{
                  occurrence: "desk",
                  pn: "LMP-0009",
                  placement: #[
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
            }
          ],
        },
      }
    ],
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/out/verified/LMP-0003.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/out/verified/LMP-0003.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      },
      #{
        pn: "LMP-0009",
        step: #{
          path: "/work/lamp/.benchhand/objects/44/4444.step",
          sha256: "4444444444444444444444444444444444444444444444444444444444444444",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/55/5555.glb",
          sha256: "5555555555555555555555555555555555555555555555555555555555555555",
        },
        source: "reused",
      }
    ],
    outputs: #[
      #{
        `model`: "lamp",
        productStep: "/work/lamp/out/lamp/product.step",
        sceneStep: "/work/lamp/out/lamp/scene.step",
        productGlb: "/work/lamp/out/lamp/product.glb",
        sceneGlb: "/work/lamp/out/lamp/scene.glb",
      }
    ],
  }
);

@@example(
  PartGeometry,
  #{
    pn: "LMP-0009",
    step: #{
      path: "/work/lamp/.benchhand/objects/44/4444.step",
      sha256: "4444444444444444444444444444444444444444444444444444444444444444",
    },
    glb: #{
      path: "/work/lamp/.benchhand/objects/55/5555.glb",
      sha256: "5555555555555555555555555555555555555555555555555555555555555555",
    },
    source: "reused",
  }
);

@@example(
  ExportTree,
  #{
    `model`: "LMP-0003",
    product: #{
      key: "product",
      label: "LMP-0003",
      hidden: false,
      children: #[],
    },
    scene: #{ key: "scene", label: "LMP-0003", hidden: false, children: #[] },
  }
);

@@example(
  ExportTreeNode,
  #{
    key: "tooling",
    label: "Tooling",
    hidden: true,
    children: #[
      #{
        occurrence: "jig",
        pn: "LMP-0011",
        placement: #[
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
  }
);

@@example(
  ExportTreeLeaf,
  #{
    occurrence: "arm-upper",
    pn: "LMP-0003",
    placement: #[
      0.0,
      -1.0,
      0.0,
      10.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      120.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
  }
);

@@example(
  KernelBuildOutput,
  #{
    stage: "parts",
    kernel: #{
      name: "cadquery",
      version: "2.5.2",
      pins: #[#{ name: "cadquery", version: "2.5.2" }],
    },
    parts: #[
      #{
        pn: "LMP-0004",
        status: "pass",
        seconds: 1.8,
        warnings: #[],
        record: "LMP-0004.build.json",
      }
    ],
  }
);

@@example(
  KernelBuildPartsOutput,
  #{
    stage: "parts",
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[
        #{ name: "build123d", version: "0.9.1" },
        #{ name: "bd_warehouse", version: "0.4.0" }
      ],
    },
    parts: #[
      #{
        pn: "LMP-0003",
        status: "pass",
        seconds: 2.4,
        warnings: #["fillet radius clamped to 0.4 mm on a cosmetic edge"],
        record: "LMP-0003.build.json",
      },
      #{
        pn: "LMP-0007",
        status: "fail",
        seconds: 0.6,
        error: #{
          code: "kernel.glb_disagrees",
          message: "the GLB of LMP-0007 does not depict its STEP shape",
        },
        warnings: #[],
      }
    ],
  }
);

@@example(
  KernelPartResult,
  #{
    pn: "LMP-0005",
    status: "fail",
    error: #{
      code: "kernel.model_raised",
      message: "ValueError: fillet radius 3.0 mm is larger than the edge allows",
      file: "design/parts/LMP-0005/model.py",
      line: 42,
    },
    warnings: #[],
  }
);
@@example(
  KernelPartResult,
  #{
    pn: "LMP-0006",
    status: "fail",
    error: #{
      code: "kernel.agreement_unknown",
      message: "the GLB agreement of LMP-0006 abstained",
    },
    warnings: #[],
  }
);
@@example(
  KernelPartResult,
  #{
    pn: "LMP-0008",
    status: "fail",
    error: #{
      code: "kernel.worker_died",
      message: "the worker building LMP-0008 exited with signal 9",
    },
    warnings: #[],
  }
);

@@example(
  KernelBuildAssembleOutput,
  #{
    stage: "assemble",
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[#{ name: "build123d", version: "0.9.1" }],
    },
    models: #[
      #{
        `model`: "lamp",
        files: #[
          #{
            path: "/work/lamp/out/lamp/product.step",
            sha256: "1111111111111111111111111111111111111111111111111111111111111111",
          },
          #{
            path: "/work/lamp/out/lamp/scene.step",
            sha256: "2222222222222222222222222222222222222222222222222222222222222222",
          }
        ],
      }
    ],
  }
);

@@example(KernelStagedVersion, #{ staged: "build-01JDQ3" });

@@example(
  KernelExportInput,
  #{
    version: "v4",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    parts: #[#{ pn: "LMP-0003", colour: "#FF8000", material: "PETG" }],
    formats: #["stl", "3mf"],
  }
);

@@example(
  KernelExportOutput,
  #{
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[#{ name: "build123d", version: "0.9.1" }],
    },
    files: #[
      #{
        pn: "LMP-0003",
        format: "3mf",
        path: "/work/lamp/out/LMP-0003.3mf",
        sha256: "3333333333333333333333333333333333333333333333333333333333333333",
        bytes: 20480,
      }
    ],
    checks: #[
      #{ pn: "LMP-0003", format: "3mf", closed: true, outward: true },
      #{
        pn: "LMP-0003",
        format: "stl",
        closed: false,
        outward: true,
        crack: "edge (12, 13) has one triangle",
      }
    ],
  }
);

@@example(
  KernelInspectInput,
  #{
    operation: "step_query",
    step: "/work/study/bracket.step",
    select: #["faces", "bounds"],
  }
);
@@example(
  KernelInspectInput,
  #{
    operation: "diff",
    a: "v3",
    b: "v4",
    budget_s: 25.0,
    pairs: #[
      #{
        pn: "LMP-0003",
        a: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        b: #{
          path: "/work/lamp/.benchhand/objects/44/4444.step",
          sha256: "4444444444444444444444444444444444444444444444444444444444444444",
        },
      }
    ],
  }
);

@@example(KernelPartRef, #{ pn: "LMP-0003" });
@@example(KernelFaceRef, #{ pn: "LMP-0003", face: 12 });
@@example(KernelPointRef, #{ point: #[0.0, 0.0, 12.5] });

@@example(
  KernelMeasureInput,
  #{
    operation: "measure",
    version: "v4",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    from: #{ pn: "LMP-0003", face: 12 },
    to: #{ point: #[0.0, 0.0, 12.5] },
  }
);

@@example(
  KernelSectionInput,
  #{
    operation: "section",
    version: #{ staged: "build-01JDQ3" },
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/out/verified/LMP-0003.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/out/verified/LMP-0003.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      }
    ],
    plane: #{ origin: #[0.0, 0.0, 6.0], normal: #[0.0, 0.0, 1.0] },
    parts: #["LMP-0003"],
  }
);

@@example(
  KernelMassPropsInput,
  #{
    operation: "mass_props",
    version: "v4",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    densities: #[#{ pn: "LMP-0003", gPerCm3: 1.27 }],
  }
);

@@example(
  KernelInterferenceInput,
  #{
    operation: "interference",
    version: "v4",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    occurrences: #[
      #{
        occurrence: "arm-lower",
        pn: "LMP-0003",
        placement: #[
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
      },
      #{
        occurrence: "arm-upper",
        pn: "LMP-0003",
        placement: #[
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
          11.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      }
    ],
    pairs: #[#{ a: "arm-lower", b: "arm-upper" }],
  }
);

@@example(
  KernelInspectPartsInput,
  #{
    operation: "inspect",
    version: "v4",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
  }
);

@@example(
  KernelStepQueryInput,
  #{
    operation: "step_query",
    step: "/work/study/bracket.step",
    select: #["distances", "solids"],
    distances: #[#{ fromFace: 3, toFace: 8 }],
  }
);

@@example(
  KernelDiffInput,
  #{
    operation: "diff",
    a: "v4",
    b: "v5",
    budget_s: 3.0,
    pairs: #[
      #{
        pn: "LMP-0004",
        a: #{
          path: "/work/lamp/.benchhand/objects/44/4444.step",
          sha256: "4444444444444444444444444444444444444444444444444444444444444444",
        },
        b: #{
          path: "/work/lamp/.benchhand/objects/55/5555.step",
          sha256: "5555555555555555555555555555555555555555555555555555555555555555",
        },
      }
    ],
  }
);

@@example(
  KernelMeasureOutput,
  #{
    operation: "measure",
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[#{ name: "build123d", version: "0.9.1" }],
    },
    values: #{ distance_mm: 12.5, method: "exact" },
  }
);

@@example(
  KernelSectionOutput,
  #{
    operation: "section",
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[#{ name: "build123d", version: "0.9.1" }],
    },
    values: #{
      area_mm2: 480.0,
      perimeter_mm: 104.0,
      svg: "/work/lamp/out/section.svg",
    },
  }
);

@@example(
  KernelMassPropsOutput,
  #{
    operation: "mass_props",
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[#{ name: "build123d", version: "0.9.1" }],
    },
    values: #{
      parts: #[
        #{
          pn: "LMP-0003",
          volume_mm3: 43070.75,
          mass_g: 54.7,
          centre_mm: #[50.0, 0.0, 6.0],
        },
        #{ pn: "LMP-0004", volume_mm3: 1200.0, centre_mm: #[10.0, 5.0, 3.0] }
      ],
    },
  }
);

@@example(
  KernelInterferenceOutput,
  #{
    operation: "interference",
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[#{ name: "build123d", version: "0.9.1" }],
    },
    values: #{
      pairs: #[#{ a: "arm-lower", b: "arm-upper", overlap_mm3: 3.75 }],
    },
  }
);

@@example(
  KernelInspectPartsOutput,
  #{
    operation: "inspect",
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[#{ name: "build123d", version: "0.9.1" }],
    },
    values: #{
      parts: #[
        #{
          pn: "LMP-0003",
          valid: true,
          solids: 1,
          strict_boolean: #{
            status: "fail",
            failures: #["BOPAlgo_AlertSelfInterferingShape on the thread"],
          },
          faces: 42,
          bounds_mm: #{ min: #[-20.0, -6.0, 0.0], max: #[120.0, 6.0, 12.0] },
        }
      ],
    },
  }
);

@@example(
  KernelStepQueryOutput,
  #{
    operation: "step_query",
    kernel: #{
      name: "cadquery",
      version: "2.5.2",
      pins: #[#{ name: "cadquery", version: "2.5.2" }],
    },
    values: #{
      faces: 18,
      bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[40.0, 20.0, 3.0] },
      distances: #[#{ fromFace: 3, toFace: 8, distance_mm: 17.0 }],
    },
  }
);

@@example(
  KernelDiffOutput,
  #{
    operation: "diff",
    kernel: #{
      name: "build123d",
      version: "0.9.1",
      pins: #[#{ name: "build123d", version: "0.9.1" }],
    },
    diff: #{
      a: "v4",
      b: "v5",
      parts: #[
        #{
          pn: "LMP-0004",
          state: "unknown",
          method: "unknown",
          reason: "budget",
        }
      ],
      budget_s: 3.0,
      complete: false,
    },
  }
);

@@example(
  KernelQueryInvalidOutput,
  #{
    operation: "step_query",
    kernel: #{
      name: "cadquery",
      version: "2.5.2",
      pins: #[#{ name: "cadquery", version: "2.5.2" }],
    },
    invalid: #{
      code: "kernel.query_invalid",
      message: "face 40 is not in the file, which has 18 faces",
    },
  }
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
