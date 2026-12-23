// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/runtime.tsp";
import "../model/diff.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/provider/protocol/")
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
@id("https://benchhand.dev/contracts/provider/protocol.schema.json")
@oneOf
@extension("x-version", "2.1.0")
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

// ---- The kernel hook bodies (spec 016, FR-001 to FR-005, FR-034, FR-039, FR-058; research R2, R17) --------
// KernelBuildParams, KernelBuildResult, KernelExportParams, KernelExportResult, KernelInspectParams and
// KernelInspectResult stay the hook-base unions, and KernelBuildPart and KernelBuildPartResult keep their
// fields: protocol 1.2.1 is in a release tag, and closing them would be a major change during the rc series
// (the lead's ruling for cad-app/unfold, 2026-12-16). The definitions below are what each request carries in
// `input` and each result in `output`, so the change is additive.
//
// Every string, array and map below has a maximum. A shared scalar such as AbsPath keeps its released
// definition, and a bounded variant of it (KernelAbsPath) is new. The counts follow spec 006 FR-055's record
// budget: at most 5,000 occurrences and 1,000 subassemblies, and a nesting ceiling of 256. The whole message
// stays inside the protocol's maxMessageBytes, at most 16 MiB.
//
// Destinations (FR-066, FR-069): the host makes every output path before dispatch, under a fresh request root,
// `outDir`, and refuses one outside it or one two outputs share. It names them by this rule, keyed by part or
// model and by role: a part's files are `outDir/parts/<pn>/part.step`, `part.glb`, `manufacture.step` and
// `build.json`, and its scratch folder, the worker's working directory, is `outDir/scratch/<pn>/`; a model's
// are `outDir/models/<model>/product.step`, `scene.step`, `product.glb` and `scene.glb`; an export's are
// `outDir/exports/<pn>.stl` and `<pn>.3mf`; a section's drawing is `outDir/section.svg`. The server moves an
// export's verified files to `.benchhand/exports/<version>/` after spec 010's artifact check, never into the
// record, staging or `.benchhand/sealed/` (FR-065).

/** A part number, as `KernelBuildPart` has it */
@pattern("^[A-Z0-9][A-Z0-9-]{1,31}$")
scalar KernelPartNumber extends string;

/** The kernel a part's model.py declares in its inline header (FR-008) */
union KernelName {
  "cadquery",
  "build123d",
}

/** An absolute POSIX path of at most 4,096 characters: AbsPath, bounded */
@maxLength(4096)
scalar KernelAbsPath extends AbsPath;

// A path relative to the request's `outDir`, with / separators and no .. segment
@extension("x-inline", true)
@minLength(1)
@maxLength(4096)
@pattern("^[^/\\\\][^\\\\]*$")
@extension("not", #{ pattern: "(^|/)\\.\\.(/|$)" })
scalar KernelOutDirPath extends string;

/** A message or a warning: 1 to 4,000 characters, as a $/log message */
@minLength(1)
@maxLength(4000)
scalar KernelText extends string;

/** A label or a name written into a file: 1 to 200 characters, encoded as data (FR-029) */
@minLength(1)
@maxLength(200)
scalar KernelLabel extends string;

/** A tree key, an occurrence id or a manufacturing state: lower case, at most 64 characters */
@maxLength(64)
@pattern("^[a-z][a-z0-9_-]*$")
scalar KernelSlug extends string;

/** A finding or error code, such as kernel.glb_disagrees */
@maxLength(128)
@pattern("^[a-z][a-z0-9]*(\\.[a-z0-9_]+)+$")
scalar KernelCode extends string;

/** A file with the sha256 the provider checks: it reads the file once, at most 1 GiB, hashes those bytes and uses only them (FR-070) */
model KernelFileRef {
  path: KernelAbsPath;
  sha256: Sha256;
}

/** The kernel a provider ran, as it reports it: the kernel's name and version, and nothing more (FR-005). The pinned distributions never come from a provider's reply: the host takes them from the selected environment's resolved inputs, which spec 010's accessor gives, and the provenance stamp is checked against those (FR-072). A reply that names pins is refused, because the model is closed */
model KernelIdentity {
  name: KernelName;

  @minLength(1)
  @maxLength(64)
  version: string;
}

/** What a `kernel/build` request carries in `input`: a `parts` stage, one per kernel provider with parts to build, then one `assemble` stage (FR-057, FR-058) */
@oneOf
union KernelBuildInput {
  KernelBuildPartsInput,
  KernelBuildAssembleInput,
}

/** The `parts` stage: the parts this provider builds, at most 5,000. The parts are unique by `pn`, every part names this provider's kernel, and the result follows their order (FR-002) */
model KernelBuildPartsInput {
  stage: "parts";

  @minItems(1)
  @maxItems(5000)
  parts: KernelPartRequest[];

  /** The workers the host granted at dispatch: kernel.build_workers, capped by the parts and by the server-wide bound (FR-018, FR-067) */
  @minValue(1)
  @maxValue(64)
  workers: integer;

  /** The pinned font, required when a part has text; no system font is used. An unusable font is kernel.font_unusable (FR-027, FR-070) */
  font?: KernelFileRef;
}

/** One part to build (FR-002, FR-008, FR-025, FR-026) */
model KernelPartRequest {
  pn: KernelPartNumber;

  /** Written as the STEP product name, encoded as data (FR-022, FR-029) */
  name?: KernelLabel;

  /** The part's model.py */
  `model`: KernelAbsPath;

  /** From the part record's model_frame */
  modelFrame?: "assembly_zero" | "part_local";

  /** From the model.py inline header; a different value fails the part (FR-008) */
  kernel: KernelName;

  /** Where the part's files go, each made by the host under `outDir/parts/<pn>/` before dispatch (FR-069). The part's scratch folder, `outDir/scratch/<pn>/`, is its working directory, and the provider removes it before it replies (FR-066) */
  outputs: {
    step: KernelAbsPath;
    glb: KernelAbsPath;
    manufactureStep?: KernelAbsPath;

    /** The part's PartBuildRecord */
    record: KernelAbsPath;

    /** The part's features document (store/features FeaturesDocument), holding this part alone. When it is given, the worker calls the model's drawing_features(params, shape) on the built shape, writes the document, with no feature when the model defines no such hook, and lists it under the role features. A result that breaks store/features' DrawingFeaturesResult fails the part with kernel.features_invalid (design-v8.7 §2 Features) */
    features?: KernelAbsPath;
  };

  /** The part record's different manufacturing state and its volume tolerance (FR-026) */
  manufacture?: {
    @maxLength(64)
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

  /** The solid count the record declares, for the read-back (FR-025): an integer of 1 or more */
  @minValue(1)
  expectedSolids: integer;
}

/** The `assemble` stage: the product and scene files of each exported model, from the trees and the verified geometry of every part a leaf names, whichever kernel built it or whether it was reused (FR-021, FR-058). `geometry` holds exactly one entry for each part a leaf of any tree names, and no other. A leafless request is prohibited: the trees together reference at least one part, so `geometry` holds at least one entry */
model KernelBuildAssembleInput {
  stage: "assemble";

  /** One per exported model, an assembly or a single part */
  @minItems(1)
  @maxItems(8000)
  trees: ExportTree[];

  @minItems(1)
  @maxItems(5000)
  geometry: PartGeometry[];

  /** One per tree, each path made by the host under `outDir/models/<model>/` before dispatch (FR-069) */
  @minItems(1)
  @maxItems(8000)
  outputs: {
    `model`: KernelModelName;
    productStep: KernelAbsPath;
    sceneStep: KernelAbsPath;
    productGlb: KernelAbsPath;
    sceneGlb: KernelAbsPath;
  }[];
}

/** An exported model: an assembly or subassembly id, or a part number. A definition of its own, so that kernel/build-jobs references it */
@maxLength(64)
@pattern("^([a-z][a-z0-9_-]*|[A-Z0-9][A-Z0-9-]{1,31})$")
scalar KernelModelName extends string;

/** A part's verified geometry: a host verified copy (spec 010 FR-015), a stored output that passed the reuse check (FR-020), or a version's snapshot output (FR-065). The provider reads each file once, hashes those bytes, uses only them, and fails the request with kernel.geometry_mismatch on a difference (FR-070). source is for the log and the payload only */
model PartGeometry {
  pn: KernelPartNumber;
  step: KernelFileRef;
  glb: KernelFileRef;
  source: "built" | "reused";
}

/** One exported model's product and scene trees, from spec 006's resolver (research R14). The trees carry occurrences and the groups that hold them, nothing else: no joint marker, pose, envelope, finding, construction item or saved view, so the assemble stage writes none of them (FR-021) */
model ExportTree {
  `model`: KernelModelName;
  product: ExportTreeNode;
  scene: ExportTreeNode;
}

/** A tree node: a subassembly or a reserved group, with its key, label, hidden flag and children in order, each another node or a leaf (data-model.md, TreeNode). A tree has two bounds, counted from its root, which is at depth 0: its children nest at most 288 deep, spec 006's nesting ceiling of 256 plus the reserved groups (x-max-depth), and it holds at most 20,000 nodes and leaves, the root included (x-max-nodes). JSON Schema can't count either across a recursive tree, so the schema holds only each node's children to 20,000 and the receiver enforces both bounds, before it validates the tree against this schema, with benchhand_contracts.kernel_tree_bounds: the host refuses a tree past either bound before dispatch, and the provider refuses a request that holds one with invalid-params */
@extension("x-max-depth", 288)
@extension("x-max-nodes", 20000)
model ExportTreeNode {
  /** A subassembly id or a reserved group name */
  key: KernelSlug;

  label: KernelLabel;
  hidden: boolean;

  /** The node's children in order, at most 20,000 */
  @maxItems(20000)
  children: ExportTreeChild[];
}

/** A child of a tree node: another node, or a leaf */
@oneOf
union ExportTreeChild {
  ExportTreeNode,
  ExportTreeLeaf,
}

/** The instance path of an occurrence: the ids of the occurrences that place its subassemblies, from the top, then its own id, joined with /, each id at most 64 characters as a KernelSlug is (design-v8 §2, instance paths). A subassembly placed twice gives each of its occurrences two paths, such as arm-l/ring and arm-r/ring. An occurrence at the top has its id alone, which is a KernelSlug. Spec 006 FR-055's nesting ceiling of 256 allows at most 256 placing ids and the occurrence's own, so the bound is 257 ids of 64 characters and 256 separators */
@maxLength(16704)
@pattern("^[a-z][a-z0-9_-]{0,63}(/[a-z][a-z0-9_-]{0,63})*$")
scalar KernelInstancePath extends string;

/** One occurrence of a part. Its pn resolves to the part's PartGeometry, so it carries no path */
model ExportTreeLeaf {
  /** The occurrence's instance path; an occurrence at the top of a model has its id alone */
  occurrence: KernelInstancePath;

  pn: KernelPartNumber;

  /** A 4×4 row-major matrix, in mm */
  @minItems(16)
  @maxItems(16)
  placement: float64[];
}

/** What a `kernel/build` result carries in `output`: the request's stage, and the kernel it ran */
@oneOf
union KernelBuildOutput {
  KernelBuildPartsOutput,
  KernelBuildAssembleOutput,
}

model KernelBuildPartsOutput {
  stage: "parts";
  kernel: KernelIdentity;

  /** One per requested part, in request order (FR-002) */
  @minItems(1)
  @maxItems(5000)
  parts: KernelPartResult[];
}

/** A part's build: pass or fail */
union KernelPartStatus {
  "pass",
  "fail",
}

/** What one part's build says of itself, apart from the file it wrote: its part number, its status, the time it took, a failure and its location, and the kernel's warnings. A provider's KernelPartResult adds the record's path to it, and a build child job's result (kernel/build-jobs) states it without any path (FR-003, FR-060) */
model KernelPartDiagnostics {
  pn: KernelPartNumber;
  status: KernelPartStatus;

  @minValue(0)
  seconds?: float64;

  /** The failure and its location, so the envelope's first finding names the part number, the file and the line (FR-003). code names the rule, such as kernel.glb_disagrees or kernel.worker_died, and is never kernel.agreement_unknown. A part whose model, kernel or STEP write raised fails with kernel.model_failed, and a part whose STEP file reads back as an invalid shape, or with another number of solids than expectedSolids, with kernel.step_invalid */
  error?: {
    @extension("not", #{ `const`: "kernel.agreement_unknown" })
    code: KernelCode;

    message: KernelText;

    /** The file, relative to the project root */
    @minLength(1)
    @maxLength(4096)
    @pattern("^[^/\\\\][^\\\\]*$")
    @extension("not", #{ pattern: "(^|/)\\.\\.(/|$)" })
    file?: string;

    @minValue(1)
    line?: integer;
  };

  /** Kernel warnings, for diagnosis only (FR-046) */
  @maxItems(64)
  warnings: KernelText[];
}

/** One part's build. A fail carries its error and no record, and a pass its record and no error (FR-003). A GLB that disagrees is a fail with kernel.glb_disagrees, and a dead worker a fail with kernel.worker_died (FR-068). An agreement that abstained is a pass, with its record, and never an error: the record's readback.agreement says unknown, the host derives the kernel.agreement_unknown finding from it, and no consumer credits it (FR-024) */
@extension("if", #{ properties: #{ status: #{ `const`: "fail" } } })
@extension("then", #{ required: #["error"], not: #{ required: #["record"] } })
@extension("else", #{ required: #["record"], not: #{ required: #["error"] } })
model KernelPartResult {
  ...KernelPartDiagnostics;

  /** The part's PartBuildRecord, the request's outputs.record relative to `outDir` */
  record?: KernelOutDirPath;
}

model KernelBuildAssembleOutput {
  stage: "assemble";
  kernel: KernelIdentity;

  /** One per tree, in request order; each file is the request's destination and is also listed as an artifact */
  @minItems(1)
  @maxItems(8000)
  models: {
    `model`: KernelModelName;

    @minItems(1)
    @maxItems(4)
    files: KernelFileRef[];
  }[];
}

/** An export format */
union KernelExportFormat {
  "stl",
  "3mf",
}

/** What a `kernel/export` request carries in `input` (FR-030 to FR-033, FR-065): the geometry of the version the host resolved, a sealed version from spec 003's snapshot or a staged build by its job id, each part's colour and material from that version's record, the formats, and one destination per part and format. The request names no version: the provider never resolves one, and the version selector stays on the host-facing model.export call. `geometry` holds exactly one entry per part of `parts`, and `outputs` exactly one per part and format */
model KernelExportInput {
  @minItems(1)
  @maxItems(5000)
  geometry: PartGeometry[];

  @minItems(1)
  @maxItems(5000)
  parts: {
    pn: KernelPartNumber;

    /** sRGB #RRGGBB */
    @pattern("^#[0-9A-F]{6}$")
    colour?: string;

    @minLength(1)
    @maxLength(128)
    material?: string;
  }[];

  @minItems(1)
  @maxItems(2)
  @uniqueItems
  formats: KernelExportFormat[];

  /** Where each file goes, made by the host under `outDir/exports/` before dispatch (FR-069) */
  @minItems(1)
  @maxItems(10000)
  outputs: {
    pn: KernelPartNumber;
    format: KernelExportFormat;
    path: KernelAbsPath;
  }[];
}

/** What a `kernel/export` result carries in `output`: each file at its destination, also listed as an artifact, and each mesh check (FR-033) */
model KernelExportOutput {
  kernel: KernelIdentity;

  @maxItems(10000)
  files: {
    pn: KernelPartNumber;
    format: KernelExportFormat;
    path: KernelAbsPath;
    sha256: Sha256;

    @minValue(0)
    bytes: integer;
  }[];

  @maxItems(10000)
  checks: {
    pn: KernelPartNumber;
    format: KernelExportFormat;
    closed: boolean;
    outward: boolean;

    /** The crack found, when the mesh has one */
    @minLength(1)
    @maxLength(500)
    crack?: string;
  }[];
}

/** What a `kernel/inspect` request carries in `input`: one operation. Each takes the geometry of the version the host resolved, and never a version selector; step_query takes one STEP file and its sha256 instead, and diff each undecided part's two geometries and the budget in force (FR-034 to FR-040, FR-065) */
@oneOf
union KernelInspectInput {
  KernelMeasureInput,
  KernelSectionInput,
  KernelMassPropsInput,
  KernelInterferenceInput,
  KernelInspectPartsInput,
  KernelWallThicknessInput,
  KernelJointSweepInput,
  KernelStepQueryInput,
  KernelDiffInput,
}

/** The geometry of the version the host resolved (FR-037, FR-065). No inspection names a version: the provider never resolves one */
alias KernelVersionGeometry = {
  @minItems(1)
  @maxItems(5000)
  geometry: PartGeometry[];
};

/** At most 5,000 part numbers */
@extension("x-inline", true)
@maxItems(5000)
model KernelPartNumbers is KernelPartNumber[];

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

/** A point, in mm */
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
  parts?: KernelPartNumbers;

  /** Where the provider writes the section drawing, made by the host under `outDir` before dispatch (FR-069). Without it, no drawing is made */
  svg?: KernelAbsPath;
}

model KernelMassPropsInput {
  operation: "mass_props";
  ...KernelVersionGeometry;
  parts?: KernelPartNumbers;

  /** Each part's density from its record's material; a part without one gets no mass */
  @maxItems(5000)
  densities?: {
    pn: KernelPartNumber;

    @minValueExclusive(0)
    gPerCm3: float64;
  }[];
}

/** One placed occurrence to check for interference: an ExportTreeLeaf, whose occurrence is an instance path, as the pairs of the request and of its result name it. A subassembly placed twice gives each of its occurrences its own path, so no two occurrences of a request share a name (design-v8 §2, instance paths) */
model KernelInterferenceOccurrence {
  occurrence: KernelInstancePath;
  pn: KernelPartNumber;

  /** A 4×4 row-major matrix, in mm */
  @minItems(16)
  @maxItems(16)
  placement: float64[];
}

model KernelInterferenceInput {
  operation: "interference";
  ...KernelVersionGeometry;

  /** The placed occurrences to check */
  @minItems(2)
  @maxItems(5000)
  occurrences: KernelInterferenceOccurrence[];

  /** The pairs to check, by occurrence; absent checks every pair */
  @maxItems(10000)
  pairs?: {
    a: KernelInstancePath;
    b: KernelInstancePath;
  }[];
}

model KernelInspectPartsInput {
  operation: "inspect";
  ...KernelVersionGeometry;
  parts?: KernelPartNumbers;
}

/** The sampled wall thickness of each part, measured over its STEP: points sampled on each face, a ray cast inward along the normal, and the distance to the first opposite face. The sampling is fixed, so the same STEP gives the same values; a request carries no sampling parameters */
model KernelWallThicknessInput {
  operation: "wall_thickness";
  ...KernelVersionGeometry;
  parts?: KernelPartNumbers;
}

/** The motion sweep of a scene's joints (design-v8.7 §6 Motion sweeps, §14 M3.11): each revolute or prismatic joint moves through its `range` on its own, one side of `nominal` at a time, with every other joint at `nominal`. The kernel poses the scene from the joint table, runs the exact interference of the moving occurrences against the rest at a pose every 1° or 1 mm, and bounds the poses between two samples by the exact distance and how far the moving occurrences can travel, halving a step it can't certify down to 1/64 of it. It gives one result per side of each joint, and one `not_applicable` for each fixed joint. The provider reads no project file: the joints and interfaces are the host's, from the version's snapshot (FR-037) */
model KernelJointSweepInput {
  operation: "joint_sweep";
  ...KernelVersionGeometry;

  /** The scene's occurrences at every joint's `nominal`, placed in the world frame as an interference request has them */
  @minItems(2)
  @maxItems(5000)
  occurrences: KernelInterferenceOccurrence[];

  /** The joint table, by joint id: every joint of the scene, a fixed one included, because a fixed joint's child rides on its parent */
  @minItems(1)
  @maxItems(5000)
  joints: KernelSweepJoint[];

  /** The fit and contact interfaces of the scene, each as the pair of occurrences it names: one entry for each pair of instance paths an interface stands for. An interface's region is a box in the frame of its end's occurrence */
  @maxItems(10000)
  fits?: KernelSweepFit[];
}

/** One joint of the scene, as the record has it (design-v8.7 §2): its `parent` and `child` are instance paths of occurrences, its `axis` and `origin` are in the parent's frame, `nominal` is the pose the scene is built in and `range` the travel, [min, max], with `nominal` inside it. A revolute joint's values are degrees and a prismatic one's mm */
model KernelSweepJoint {
  joint: KernelSlug;
  type: KernelSweepJointType;
  parent: KernelInstancePath;
  child: KernelInstancePath;

  @minItems(3)
  @maxItems(3)
  axis: float64[];

  @minItems(3)
  @maxItems(3)
  origin: float64[];

  nominal: float64;

  @minItems(2)
  @maxItems(2)
  range: float64[];
}

/** A joint's kind: revolute, prismatic or fixed */
union KernelSweepJointType {
  "revolute",
  "prismatic",
  "fixed",
}

/** A `fit` or `contact` interface between the occurrences `a` and `b`. Where its regions all contain a joint's `origin`, the pair touches at every pose by design, as a pin does in its bushing, and only those regions are left out of that joint's clearance bound. A region is a box in the frame of its end's occurrence, in mm; an interface without one leaves nothing out */
model KernelSweepFit {
  /** The interface's id, as the record has it */
  id: KernelLabel;

  kind: KernelSweepFitKind;
  a: KernelInstancePath;
  b: KernelInstancePath;
  a_region?: KernelBounds;
  b_region?: KernelBounds;
}

/** An interface's kind that can touch by design: fit or contact */
union KernelSweepFitKind {
  "fit",
  "contact",
}

/** A read-only query of a STEP file outside the record (FR-035). Its path passed spec 011's allowed-root and regular-file checks (011 FR-065), and the provider reads it once and checks its sha256 (FR-070). A query the provider can't answer, such as a face index the file doesn't hold, gives one kernel.query_invalid */
model KernelStepQueryInput {
  operation: "step_query";
  step: KernelFileRef;
  select: KernelStepSelect;
}

/** What a STEP query asks for: the file's faces, its bounds, or the distance between two endpoints */
@oneOf
union KernelStepSelect {
  KernelStepFaces,
  KernelStepBounds,
  KernelStepDistance,
}

model KernelStepFaces {
  kind: "faces";
}

model KernelStepBounds {
  kind: "bounds";
}

model KernelStepDistance {
  kind: "distance";
  from: KernelStepEndpoint;
  to: KernelStepEndpoint;
}

/** A distance's endpoint: a B-rep face of the file by its index, or a point */
@oneOf
union KernelStepEndpoint {
  KernelStepFace,
  KernelPointRef,
}

model KernelStepFace {
  @minValue(0)
  face: integer;
}

/** The diff operation: the parts the host's fast path couldn't decide, each with its geometry in either version, and the budget in force, above 0 (FR-039, FR-040, FR-065; research R13). It names no version and has no top-level geometry: each pair carries its resolved geometry, and the host keeps the version labels */
model KernelDiffInput {
  operation: "diff";

  @minValueExclusive(0)
  @maxValue(480)
  budget_s: float64;

  @minItems(1)
  @maxItems(10000)
  pairs: KernelDiffPair[];
}

/** One part's two geometries, as the host resolved them: a in version a, b in version b, each absent where that version lacks the part, and at least one present (FR-065) */
@extension("anyOf", #[#{ required: #["a"] }, #{ required: #["b"] }])
model KernelDiffPair {
  pn: KernelPartNumber;
  a?: PartGeometry;
  b?: PartGeometry;
}

/** OCCT's strict Boolean argument check: pass, fail, or not_run when the part has no Boolean to check */
union KernelStrictBooleanStatus {
  "pass",
  "fail",
  "not_run",
}

/** What a `kernel/inspect` result carries in `output`: the operation's measured values, each with its unit in its name, or the diff, or one refusal finding. No output holds a verdict over the record (FR-034, FR-035) */
@oneOf
union KernelInspectOutput {
  KernelMeasureOutput,
  KernelSectionOutput,
  KernelMassPropsOutput,
  KernelInterferenceOutput,
  KernelInspectPartsOutput,
  KernelWallThicknessOutput,
  KernelJointSweepOutput,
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
  kernel: KernelIdentity;
  values: {
    @minValue(0)
    distance_mm: float64;

    method: "exact";
  };
}

model KernelSectionOutput {
  operation: "section";
  kernel: KernelIdentity;
  values: {
    @minValue(0)
    area_mm2: float64;

    @minValue(0)
    perimeter_mm: float64;

    /** The section drawing at the request's svg, also listed as an artifact */
    svg?: KernelAbsPath;
  };
}

model KernelMassPropsOutput {
  operation: "mass_props";
  kernel: KernelIdentity;
  values: {
    @maxItems(5000)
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
  kernel: KernelIdentity;
  values: {
    /** Each requested pair, or each overlapping pair when the request named none; at most 10,000 */
    @maxItems(10000)
    pairs: {
      a: KernelInstancePath;
      b: KernelInstancePath;

      /** The volume of every component together */
      @minValue(0)
      overlap_mm3: float64;

      /** The pair's overlap, one entry for each disjoint solid of the common part, largest volume first, empty when the pair doesn't overlap; at most 256. A bbox is the component's axis-aligned bounds in world coordinates, in mm (design-v8 §14, M3.3b) */
      @maxItems(256)
      components: {
        @minValue(0)
        volume_mm3: float64;

        bbox: KernelBounds;
      }[];
    }[];
  };
}

model KernelInspectPartsOutput {
  operation: "inspect";
  kernel: KernelIdentity;
  values: {
    @maxItems(5000)
    parts: {
      pn: KernelPartNumber;
      valid: boolean;

      @minValue(0)
      solids: integer;

      /** OCCT's strict Boolean argument check, a report and never a gate (FR-036) */
      strict_boolean: {
        status: KernelStrictBooleanStatus;

        @maxItems(64)
        failures: KernelText[];
      };

      @minValue(0)
      faces: integer;

      bounds_mm: KernelBounds;
    }[];
  };
}

/** Whether a part's sampled thickness is a measurement: sampled when every face of the part belongs to a valid closed solid and has a sample point, and at least 95 % of the rays hit an opposite face; indeterminate otherwise. Neither is exact, and a region between samples can be thinner than any sample (design v8.7, section 14) */
union KernelWallThicknessStatus {
  "sampled",
  "indeterminate",
}

/** One part's sampled wall thickness. `sampled_min_mm` is the shortest distance any ray travelled to an opposite face, and `at` the sample point on the face it started from: both are present when a ray hit, and a thin wall they show is real in either status. `samples` rays were cast, each from inside a valid closed solid of the part against that solid's own boundary, and `coverage` is the fraction of them that hit an opposite face, from 0 to 1; a face outside every such solid casts none. A sampled part has cast at least one ray and has a coverage of at least 0.95. A sample is a lower-bound witness only: it bounds nothing from below, so no consumer may pass a wall on it */
@extension(
  "if",
  #{ properties: #{ status: #{ `enum`: #["sampled"] } }, required: #["status"] }
)
@extension(
  "then",
  #{
    required: #["sampled_min_mm", "at"],
    properties: #{ samples: #{ minimum: 1 }, coverage: #{ minimum: 0.95 } },
  }
)
@extension(
  "dependentRequired",
  #{ at: #["sampled_min_mm"], sampled_min_mm: #["at"] }
)
model KernelWallThicknessPart {
  pn: KernelPartNumber;
  status: KernelWallThicknessStatus;

  @minValue(0)
  sampled_min_mm?: float64;

  @minItems(3)
  @maxItems(3)
  at?: float64[];

  @minValue(0)
  samples: integer;

  @minValue(0)
  @maxValue(1)
  coverage: float64;
}

model KernelWallThicknessOutput {
  operation: "wall_thickness";
  kernel: KernelIdentity;
  values: {
    @maxItems(5000)
    parts: KernelWallThicknessPart[];
  };
}

/** What a `joint_sweep` result carries in `values`: one subject for each side of each revolute or prismatic joint, `low` before `high`, and one for each fixed joint, in the request's joint order. A subject is a measurement of the joint's travel and never a verdict over the record: the host reads it (design-v8.7 §6 Motion sweeps) */
model KernelJointSweepOutput {
  operation: "joint_sweep";
  kernel: KernelIdentity;
  values: {
    @maxItems(10000)
    subjects: KernelSweepSubject[];
  };
}

/** One side of a joint, or a fixed joint: `pass` when every interval from `nominal` to the range's end is certified clear, `fail` with `sweep.collision` at a pose with an unintended overlap, `unknown` with `sweep.fit_boundary` when, with no collision, an overlap at a sample reaches a fit region's face, `unknown` with `sweep.clearance_unbounded` when the halving reached its floor with neither a collision nor a clear bound, and `not_applicable` with `fixed_joint` for a fixed joint */
@oneOf
union KernelSweepSubject {
  KernelSweepPass,
  KernelSweepFail,
  KernelSweepBoundary,
  KernelSweepUnknown,
  KernelSweepFixed,
}

/** What every swept side records: the joint and side, the unit of its travel, the linear deflection δ in mm of the collision meshes that ordered its pairs, the poses the kernel took, and each fit region left out of its clearance bound, as the request gave it. The collision mesh orders pairs and never clears one: every overlap and distance is the kernel's exact one */
model KernelSweepRun {
  joint: KernelSlug;
  side: KernelSweepSide;
  unit: KernelSweepUnit;

  @minValueExclusive(0)
  deflection_mm: float64;

  /** The poses whose interference the kernel took, the halved ones included */
  @minValue(1)
  samples: integer;

  @maxItems(10000)
  left_out: KernelSweepFit[];
}

/** The side of `nominal` a sweep covers: `low` toward the range's minimum, `high` toward its maximum */
union KernelSweepSide {
  "low",
  "high",
}

/** The unit of a travel: degrees for a revolute joint, mm for a prismatic one */
union KernelSweepUnit {
  "deg",
  "mm",
}

model KernelSweepPass {
  ...KernelSweepRun;
  status: "pass";

  /** The authored travel, |end of the range - nominal| */
  @minValue(0)
  measured: float64;
}

model KernelSweepFail {
  ...KernelSweepRun;
  status: "fail";
  reason: "sweep.collision";

  /** The travel of the last first-step sample up to which every interval is certified clear */
  @minValue(0)
  measured: float64;

  collision: {
    /** The travel, from `nominal`, of the pose with an unintended overlap */
    @minValue(0)
    pose: float64;

    /** The pair of occurrences that overlap, the moving one first */
    a: KernelInstancePath;

    b: KernelInstancePath;

    /** The volume of the pair's unintended components together */
    @minValue(0)
    overlap_mm3: float64;
  };
}

model KernelSweepUnknown {
  ...KernelSweepRun;
  status: "unknown";
  reason: "sweep.clearance_unbounded";

  /** The pairs and travel intervals that no clearance bound covers, nearest `nominal` first, at most 64; no `measured` is set */
  @minItems(1)
  @maxItems(64)
  unbounded: {
    a: KernelInstancePath;
    b: KernelInstancePath;

    /** The interval's travel from `nominal` */
    @minValue(0)
    from: float64;

    @minValue(0)
    to: float64;
  }[];
}

/** A side with no collision where an overlap at a sample reaches the face of a fit region, or comes within 1e-6 mm of it, the rounding of the kernel's bounds: it can't be told inside the region, so it is neither intended nor a collision, as `no_interference` reads it (design-v8.7 §2, `interference.fit_boundary`). No `measured` is set */
model KernelSweepBoundary {
  ...KernelSweepRun;
  status: "unknown";
  reason: "sweep.fit_boundary";

  /** The samples with an overlap on a fit region's boundary, nearest `nominal` first, at most 64: each sample's first pair, the pairs nearest first, and the first interface whose region the overlap is on the boundary of */
  @minItems(1)
  @maxItems(64)
  boundary: {
    /** The travel, from `nominal`, of the sample */
    @minValue(0)
    pose: float64;

    /** The pair of occurrences that overlap, the moving one first */
    a: KernelInstancePath;

    b: KernelInstancePath;
    `interface`: KernelLabel;
  }[];

  /** Any intervals that no clearance bound covers as well, as `sweep.clearance_unbounded` lists them */
  @maxItems(64)
  unbounded?: {
    a: KernelInstancePath;
    b: KernelInstancePath;

    /** The interval's travel from `nominal` */
    @minValue(0)
    from: float64;

    @minValue(0)
    to: float64;
  }[];
}

model KernelSweepFixed {
  joint: KernelSlug;
  status: "not_applicable";
  reason: "fixed_joint";
}

model KernelStepQueryOutput {
  operation: "step_query";
  kernel: KernelIdentity;
  values: KernelStepQueryValues;
}

/** The answer to the query's select: the face count, the bounds, or the distance */
@oneOf
union KernelStepQueryValues {
  KernelStepFacesValue,
  KernelStepBoundsValue,
  KernelStepDistanceValue,
}

model KernelStepFacesValue {
  @minValue(0)
  faces: integer;
}

model KernelStepBoundsValue {
  bounds_mm: KernelBounds;
}

model KernelStepDistanceValue {
  @minValue(0)
  distance_mm: float64;
}

/** The diff's rows, one per pair the host sent, and nothing else. The host builds model.diff's VersionDiffResult: it merges these rows with its fast-path rows in part-number order, and adds the version labels a and b, the budget in force and complete (FR-039 to FR-041) */
model KernelDiffOutput {
  operation: "diff";
  kernel: KernelIdentity;

  @minItems(1)
  @maxItems(10000)
  rows: Models.Diff.DiffRow[];
}

/** The code of an inspection the provider refused */
union KernelRefusalCode {
  "kernel.query_invalid",
  "kernel.input_missing",
  "kernel.input_unreadable",
  "kernel.input_too_large",
  "kernel.geometry_mismatch",
}

/** An inspection the provider refused: one finding, and no value. kernel.query_invalid for a malformed query (FR-035), and kernel.input_missing, kernel.input_unreadable, kernel.input_too_large or kernel.geometry_mismatch for an input file it couldn't use (FR-070) */
model KernelQueryInvalidOutput {
  operation:
    | "measure"
    | "section"
    | "mass_props"
    | "interference"
    | "inspect"
    | "wall_thickness"
    | "joint_sweep"
    | "step_query"
    | "diff";
  kernel: KernelIdentity;
  invalid: {
    code: KernelRefusalCode;
    message: KernelText;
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

union CadAppDocumentExportParams {
  HookParamsBase,
}

union CadAppDocumentExportResult {
  HookResultBase,
}

// ---- cad-app/document-export (design-v8.7 §22, O26, C-63) ---------------------------------------------------
// The FreeCAD document of a build. The params and result stay the hook-base unions, as every hook's do, and the
// definitions below are what a request carries in `input` and a result in `output`. The provider writes the
// document at `outDir/cad/<project>.FCStd`, a destination by rule as the kernel's are, and a second FreeCAD job
// reads the saved file back into `output`. Every string and array has a maximum, with the kernel's counts: at most
// 5,000 parts, 5,000 occurrences, 1,000 subassemblies and 5,000 joints.

/** The project's name: the basename of the project path that the version's manifest recorded at save, used verbatim. It is the document's Label and the stem of its file name, `cad/<project>.FCStd`, so it is one path segment, as `store/location`'s project path is made of: no `/`, no control character (U+0000 to U+001F, U+007F), and not `.` or `..`. Any other character, such as `:` in `lamp:rev-b`, is kept */
@minLength(1)
@maxLength(128)
@pattern("^[^/\\u0000-\\u001f\\u007f]+$")
@extension("not", #{ pattern: "^\\.{1,2}$" })
scalar CadAppProjectName extends string;

/** A version name, such as 0.1.0 or 2.0.0-quiet.1 */
@minLength(1)
@maxLength(64)
@pattern("^[0-9A-Za-z][0-9A-Za-z.+-]*$")
scalar CadAppVersionName extends string;

/** A full git commit id: 40 lowercase hex digits, or 64 in a SHA-256 repository */
@pattern("^[0-9a-f]{40}([0-9a-f]{24})?$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar CadAppCommitId extends string;

/** The id of a subassembly, an occurrence or a joint: a lower-case project entity id of at most 64 characters */
@maxLength(64)
@pattern("^[a-z][a-z0-9_-]*$")
scalar CadAppEntityId extends string;

/** An instance path: the occurrence ids from the top joined with / */
@minLength(1)
@maxLength(4096)
@pattern("^[a-z][a-z0-9_-]*(/[a-z][a-z0-9_-]*)*$")
scalar CadAppInstancePath extends string;

/** An object's Label in the document, such as `LMP-0001 Base plate and pivot boss`: a part number, a space and a title fit */
@minLength(1)
@maxLength(256)
scalar CadAppObjectLabel extends string;

/** A FreeCAD type id, such as App::Part */
@maxLength(128)
@pattern("^[A-Za-z][A-Za-z0-9_]*::[A-Za-z][A-Za-z0-9_]*$")
scalar CadAppTypeId extends string;

/** A point or direction [x, y, z], in mm */
@minItems(3)
@maxItems(3)
model CadAppVec3 is float64[];

/** A rotation by deg degrees about axis */
model CadAppRotation {
  axis: CadAppVec3;
  deg: float64;
}

/** The version the document is built from */
model CadAppDocumentVersion {
  name: CadAppVersionName;
  commit: CadAppCommitId;
}

/** A part's material: its name and its density in g/cm3 */
model CadAppDocumentMaterial {
  name: KernelLabel;

  @minValueExclusive(0)
  density_g_cm3: float64;
}

/** One part of the scene, by part number: its title, how it is sourced, its material and its STEP */
model CadAppDocumentPart {
  pn: KernelPartNumber;
  title: KernelLabel;
  supply: "make" | "buy" | "existing";

  /** Omitted when the record gives the part none */
  material?: CadAppDocumentMaterial;

  /** The part's STEP, built or reused, which the provider reads and never writes */
  step: KernelAbsPath;
}

/** One subassembly: its id, its title and the subassembly it nests in, omitted at the top */
model CadAppDocumentSubassembly {
  id: CadAppEntityId;
  title: KernelLabel;
  parent?: CadAppEntityId;
}

/** One placed instance of a part (pn) or of a subassembly (sub), never both, at its nominal pose in its parent's frame */
@extension("oneOf", #[#{ required: #["pn"] }, #{ required: #["sub"] }])
@extension("x-keyword-order", #["oneOf", "properties"])
model CadAppDocumentOccurrence {
  id: CadAppEntityId;
  pn?: KernelPartNumber;
  `sub`?: CadAppEntityId;

  /** The subassembly it sits in; omitted at the top */
  parent?: CadAppEntityId;

  at: CadAppVec3;
  rot: CadAppRotation;
  role: "product" | "kit" | "context" | "tooling";
}

/** One joint between two instance paths, as the record has it */
model CadAppDocumentJoint {
  id: CadAppEntityId;
  type: "revolute" | "prismatic" | "fixed";
  parent: CadAppInstancePath;
  child: CadAppInstancePath;
  axis: CadAppVec3;
  origin: CadAppVec3;

  /** The pose the scene is built in: degrees for a revolute joint, mm for a prismatic one */
  nominal: float64;

  /** The travel, [min, max] */
  @minItems(2)
  @maxItems(2)
  range: float64[];
}

/**
 * What a `cad-app/document-export` request carries in `input`: the scene of one version, from which the provider
 * writes the FreeCAD document at `outDir/cad/<project>.FCStd` (design-v8.7 §22). The host checks `input` against
 * this definition before it sends the request. That every reference names an entity of the input is a host rule,
 * not a schema rule.
 */
model CadAppDocumentExportInput {
  project: CadAppProjectName;
  version: CadAppDocumentVersion;

  /** The parts of the scene, unique by pn */
  @minItems(1)
  @maxItems(5000)
  parts: CadAppDocumentPart[];

  @maxItems(1000)
  subassemblies: CadAppDocumentSubassembly[];

  @maxItems(5000)
  occurrences: CadAppDocumentOccurrence[];

  @maxItems(5000)
  joints: CadAppDocumentJoint[];
}

/** The properties of a read-back object that the readback reports */
model CadAppDocumentProperties {
  /** Whether the object is shown */
  Visibility: boolean;
}

/** One object of the read-back document: its Label, its type, the Label of the object it sits in, null at the document's root, and its reported properties */
model CadAppDocumentObject {
  label: CadAppObjectLabel;
  typeId: CadAppTypeId;
  parent: CadAppObjectLabel | null;
  properties: CadAppDocumentProperties;
}

/**
 * What a `cad-app/document-export` result carries in `output`: the document's object tree, as a second FreeCAD job
 * read it back from the saved file. FreeCAD's own origin features of an App::Part, which it makes with the part,
 * are left out, and the objects are sorted by Label. A `pass` lists the document as an artifact with role
 * `document` and sets `nondeterministic`, because FreeCAD stamps each save with a fresh Uid and time. An input the
 * provider can't export, such as a part whose STEP isn't a readable file, is `unknown` with no `output`.
 */
model CadAppDocumentExportOutput {
  /** The document's Label */
  label: CadAppProjectName;

  @maxItems(100000)
  objects: CadAppDocumentObject[];
}

union SolverSolveParams {
  HookParamsBase,
}

union SolverSolveResult {
  HookResultBase,
}

union SolverMeshParams {
  HookParamsBase,
}

union SolverMeshResult {
  HookResultBase,
}

union SolverDensityParams {
  HookParamsBase,
}

union SolverDensityResult {
  HookResultBase,
}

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
 * that isn't a plain path beneath the request's `outDir`. A feature that resolves to no face is a `fail` with no
 * `output`, as `fea.feature_unknown`.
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

  /** The groups to mark, one per feature and role. At least one */
  @minItems(1)
  @maxItems(64)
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
  @maxItems(64)
  groups: SolverGroupCount[];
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
  @maxItems(64)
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
  "cad-app/document-export",
  "solver/solve",
  "solver/mesh",
  "solver/density",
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
  KernelFileRef,
  #{
    path: "/work/lamp/out/parts/LMP-0003/part.step",
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  }
);

@@example(KernelIdentity, #{ name: "build123d", version: "0.9.1" });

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
          step: "/work/lamp/out/parts/LMP-0003/part.step",
          glb: "/work/lamp/out/parts/LMP-0003/part.glb",
          record: "/work/lamp/out/parts/LMP-0003/build.json",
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
        productStep: "/work/lamp/out/models/LMP-0003/product.step",
        sceneStep: "/work/lamp/out/models/LMP-0003/scene.step",
        productGlb: "/work/lamp/out/models/LMP-0003/product.glb",
        sceneGlb: "/work/lamp/out/models/LMP-0003/scene.glb",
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
          step: "/work/lamp/out/parts/LMP-0003/part.step",
          glb: "/work/lamp/out/parts/LMP-0003/part.glb",
          record: "/work/lamp/out/parts/LMP-0003/build.json",
        },
        expectedSolids: 1,
      },
      #{
        pn: "LMP-0007",
        `model`: "/work/lamp/design/parts/LMP-0007/model.py",
        kernel: "build123d",
        outputs: #{
          step: "/work/lamp/out/parts/LMP-0007/part.step",
          glb: "/work/lamp/out/parts/LMP-0007/part.glb",
          manufactureStep: "/work/lamp/out/parts/LMP-0007/manufacture.step",
          record: "/work/lamp/out/parts/LMP-0007/build.json",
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
      step: "/work/lamp/out/parts/LMP-0004/part.step",
      glb: "/work/lamp/out/parts/LMP-0004/part.glb",
      record: "/work/lamp/out/parts/LMP-0004/build.json",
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
        productStep: "/work/lamp/out/models/lamp/product.step",
        sceneStep: "/work/lamp/out/models/lamp/scene.step",
        productGlb: "/work/lamp/out/models/lamp/product.glb",
        sceneGlb: "/work/lamp/out/models/lamp/scene.glb",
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
);

@@example(
  ExportTreeNode,
  #{
    key: "scene",
    label: "Desk lamp",
    hidden: false,
    children: #[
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
          },
          #{
            key: "fasteners",
            label: "[Fasteners]",
            hidden: false,
            children: #[
              #{
                occurrence: "screw-1",
                pn: "LMP-0012",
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
  KernelInterferenceOccurrence,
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
    kernel: #{ name: "cadquery", version: "2.5.2" },
    parts: #[
      #{
        pn: "LMP-0004",
        status: "pass",
        seconds: 1.8,
        warnings: #[],
        record: "parts/LMP-0004/build.json",
      }
    ],
  }
);

@@example(
  KernelBuildPartsOutput,
  #{
    stage: "parts",
    kernel: #{ name: "build123d", version: "0.9.1" },
    parts: #[
      #{
        pn: "LMP-0003",
        status: "pass",
        seconds: 2.4,
        warnings: #["fillet radius clamped to 0.4 mm on a cosmetic edge"],
        record: "parts/LMP-0003/build.json",
      },
      #{
        pn: "LMP-0006",
        status: "pass",
        seconds: 1.1,
        warnings: #[],
        record: "parts/LMP-0006/build.json",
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
  KernelPartDiagnostics,
  #{
    pn: "LMP-0006",
    status: "pass",
    seconds: 1.8,
    warnings: #["a fillet was relaxed by 0.01 mm"],
  }
);

@@example(
  KernelPartDiagnostics,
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
    status: "pass",
    warnings: #[],
    record: "parts/LMP-0006/build.json",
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
    kernel: #{ name: "build123d", version: "0.9.1" },
    models: #[
      #{
        `model`: "lamp",
        files: #[
          #{
            path: "/work/lamp/out/models/lamp/product.step",
            sha256: "1111111111111111111111111111111111111111111111111111111111111111",
          },
          #{
            path: "/work/lamp/out/models/lamp/scene.step",
            sha256: "2222222222222222222222222222222222222222222222222222222222222222",
          }
        ],
      }
    ],
  }
);

@@example(
  KernelExportInput,
  #{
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
    outputs: #[
      #{
        pn: "LMP-0003",
        format: "stl",
        path: "/work/lamp/out/exports/LMP-0003.stl",
      },
      #{
        pn: "LMP-0003",
        format: "3mf",
        path: "/work/lamp/out/exports/LMP-0003.3mf",
      }
    ],
  }
);

@@example(
  KernelExportOutput,
  #{
    kernel: #{ name: "build123d", version: "0.9.1" },
    files: #[
      #{
        pn: "LMP-0003",
        format: "stl",
        path: "/work/lamp/out/exports/LMP-0003.stl",
        sha256: "6666666666666666666666666666666666666666666666666666666666666666",
        bytes: 68484,
      },
      #{
        pn: "LMP-0003",
        format: "3mf",
        path: "/work/lamp/out/exports/LMP-0003.3mf",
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
    step: #{
      path: "/work/study/bracket.step",
      sha256: "7777777777777777777777777777777777777777777777777777777777777777",
    },
    select: #{ kind: "bounds" },
  }
);

@@example(
  KernelInspectInput,
  #{
    operation: "diff",
    budget_s: 25.0,
    pairs: #[
      #{
        pn: "LMP-0003",
        a: #{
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
        },
        b: #{
          pn: "LMP-0003",
          step: #{
            path: "/work/lamp/.benchhand/objects/44/4444.step",
            sha256: "4444444444444444444444444444444444444444444444444444444444444444",
          },
          glb: #{
            path: "/work/lamp/.benchhand/objects/55/5555.glb",
            sha256: "5555555555555555555555555555555555555555555555555555555555555555",
          },
          source: "reused",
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
    svg: "/work/lamp/out/section.svg",
  }
);

@@example(
  KernelMassPropsInput,
  #{
    operation: "mass_props",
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
  KernelWallThicknessInput,
  #{
    operation: "wall_thickness",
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
    parts: #["LMP-0003"],
  }
);

@@example(
  KernelJointSweepInput,
  #{
    operation: "joint_sweep",
    geometry: #[
      #{
        pn: "HSW-0001",
        step: #{
          path: "/work/hinge/.benchhand/objects/3a/3a7b.step",
          sha256: "3a7bd3e2360a3d29eea436fcfd7e7c35b9d1b8a6c0f1b4a6f1e8b1a1e2f9c001",
        },
        glb: #{
          path: "/work/hinge/.benchhand/objects/c4/c4d2.glb",
          sha256: "c4d2b9a1f0e8d7c6b5a4938271605f4e3d2c1b0a99887766554433221100aabb",
        },
        source: "reused",
      },
      #{
        pn: "HSW-0002",
        step: #{
          path: "/work/hinge/.benchhand/objects/5e/5e91.step",
          sha256: "5e91c0ffee0123456789abcdef0123456789abcdef0123456789abcdef012345",
        },
        glb: #{
          path: "/work/hinge/.benchhand/objects/71/7140.glb",
          sha256: "7140aabbccddeeff00112233445566778899aabbccddeeff0011223344556677",
        },
        source: "built",
      }
    ],
    occurrences: #[
      #{
        occurrence: "fixed",
        pn: "HSW-0001",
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
        occurrence: "moving",
        pn: "HSW-0002",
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
    joints: #[
      #{
        joint: "j-001",
        type: "revolute",
        parent: "fixed",
        child: "moving",
        axis: #[1.0, 0.0, 0.0],
        origin: #[0.0, 0.0, 0.0],
        nominal: 0.0,
        range: #[-45.0, 90.0],
      }
    ],
    fits: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
  }
);

@@example(
  KernelStepQueryInput,
  #{
    operation: "step_query",
    step: #{
      path: "/work/study/bracket.step",
      sha256: "7777777777777777777777777777777777777777777777777777777777777777",
    },
    select: #{
      kind: "distance",
      from: #{ face: 3 },
      to: #{ point: #[0.0, 0.0, 12.5] },
    },
  }
);

@@example(
  KernelStepQueryInput,
  #{
    operation: "step_query",
    step: #{
      path: "/work/study/bracket.step",
      sha256: "7777777777777777777777777777777777777777777777777777777777777777",
    },
    select: #{ kind: "faces" },
  }
);

@@example(
  KernelStepDistance,
  #{ kind: "distance", from: #{ face: 3 }, to: #{ face: 8 } }
);

@@example(KernelStepFace, #{ face: 3 });
@@example(KernelStepFaces, #{ kind: "faces" });
@@example(KernelStepBounds, #{ kind: "bounds" });
@@example(KernelStepFacesValue, #{ faces: 18 });
@@example(
  KernelStepBoundsValue,
  #{ bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[40.0, 20.0, 3.0] } }
);
@@example(KernelStepDistanceValue, #{ distance_mm: 17.0 });

@@example(
  KernelDiffInput,
  #{
    operation: "diff",
    budget_s: 3.0,
    pairs: #[
      #{
        pn: "LMP-0003",
        a: #{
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
        },
        b: #{
          pn: "LMP-0003",
          step: #{
            path: "/work/lamp/.benchhand/objects/44/4444.step",
            sha256: "4444444444444444444444444444444444444444444444444444444444444444",
          },
          glb: #{
            path: "/work/lamp/.benchhand/objects/55/5555.glb",
            sha256: "5555555555555555555555555555555555555555555555555555555555555555",
          },
          source: "reused",
        },
      },
      #{
        pn: "LMP-0010",
        b: #{
          pn: "LMP-0010",
          step: #{
            path: "/work/lamp/out/verified/LMP-0010.step",
            sha256: "8888888888888888888888888888888888888888888888888888888888888888",
          },
          glb: #{
            path: "/work/lamp/out/verified/LMP-0010.glb",
            sha256: "9999999999999999999999999999999999999999999999999999999999999999",
          },
          source: "built",
        },
      }
    ],
  }
);

@@example(
  KernelDiffPair,
  #{
    pn: "LMP-0003",
    a: #{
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
    },
    b: #{
      pn: "LMP-0003",
      step: #{
        path: "/work/lamp/.benchhand/objects/44/4444.step",
        sha256: "4444444444444444444444444444444444444444444444444444444444444444",
      },
      glb: #{
        path: "/work/lamp/.benchhand/objects/55/5555.glb",
        sha256: "5555555555555555555555555555555555555555555555555555555555555555",
      },
      source: "reused",
    },
  }
);

@@example(
  KernelMeasureOutput,
  #{
    operation: "measure",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{ distance_mm: 12.5, method: "exact" },
  }
);

@@example(
  KernelSectionOutput,
  #{
    operation: "section",
    kernel: #{ name: "build123d", version: "0.9.1" },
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
    kernel: #{ name: "build123d", version: "0.9.1" },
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
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      pairs: #[
        #{
          a: "arm-lower",
          b: "arm-upper",
          overlap_mm3: 3.75,
          components: #[
            #{
              volume_mm3: 3.75,
              bbox: #{ min: #[9.0, -1.0, 118.0], max: #[11.0, 1.0, 120.0] },
            }
          ],
        }
      ],
    },
  }
);

@@example(
  KernelInspectPartsOutput,
  #{
    operation: "inspect",
    kernel: #{ name: "build123d", version: "0.9.1" },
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
  KernelWallThicknessPart,
  #{
    pn: "LMP-0003",
    status: "sampled",
    sampled_min_mm: 2.4,
    at: #[12.5, 0.0, 6.0],
    samples: 150,
    coverage: 1.0,
  }
);

@@example(
  KernelWallThicknessPart,
  #{ pn: "LMP-0004", status: "indeterminate", samples: 0, coverage: 0.0 }
);

@@example(
  KernelWallThicknessOutput,
  #{
    operation: "wall_thickness",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      parts: #[
        #{
          pn: "LMP-0003",
          status: "sampled",
          sampled_min_mm: 2.4,
          at: #[12.5, 0.0, 6.0],
          samples: 150,
          coverage: 1.0,
        },
        #{ pn: "LMP-0004", status: "indeterminate", samples: 0, coverage: 0.0 }
      ],
    },
  }
);

@@example(
  KernelSweepJoint,
  #{
    joint: "j-001",
    type: "revolute",
    parent: "fixed",
    child: "moving",
    axis: #[1.0, 0.0, 0.0],
    origin: #[0.0, 0.0, 0.0],
    nominal: 0.0,
    range: #[-45.0, 90.0],
  }
);

@@example(
  KernelSweepFit,
  #{
    id: "IF-001",
    kind: "fit",
    a: "moving",
    b: "fixed",
    a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
  }
);

@@example(
  KernelSweepRun,
  #{
    joint: "j-001",
    side: "low",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 46,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
  }
);

@@example(
  KernelSweepPass,
  #{
    joint: "j-001",
    side: "low",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 46,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
    status: "pass",
    measured: 45.0,
  }
);

@@example(
  KernelSweepFail,
  #{
    joint: "j-001",
    side: "high",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 62,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
    status: "fail",
    reason: "sweep.collision",
    measured: 59.0,
    collision: #{
      pose: 61.0,
      a: "moving",
      b: "stop-block",
      overlap_mm3: 2.873294,
    },
  }
);

@@example(
  KernelSweepUnknown,
  #{
    joint: "j-001",
    side: "high",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 130,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
    status: "unknown",
    reason: "sweep.clearance_unbounded",
    unbounded: #[#{ a: "moving", b: "stop-block", from: 59.984375, to: 60.0 }],
  }
);

@@example(
  KernelSweepBoundary,
  #{
    joint: "j-001",
    side: "low",
    unit: "mm",
    deflection_mm: 0.05,
    samples: 41,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "carriage",
        b: "rail",
        a_region: #{ min: #[-10.0, -5.5, -5.5], max: #[10.0, 5.5, 5.5] },
      }
    ],
    status: "unknown",
    reason: "sweep.fit_boundary",
    boundary: #[
      #{ pose: 0.0, a: "carriage", b: "rail", `interface`: "IF-001" },
      #{ pose: 0.5, a: "carriage", b: "rail", `interface`: "IF-001" },
      #{ pose: 1.0, a: "carriage", b: "rail", `interface`: "IF-001" }
    ],
  }
);

@@example(
  KernelSweepFixed,
  #{ joint: "j-002", status: "not_applicable", reason: "fixed_joint" }
);

@@example(
  KernelJointSweepOutput,
  #{
    operation: "joint_sweep",
    kernel: #{ name: "build123d", version: "0.14.0" },
    values: #{
      subjects: #[
        #{
          joint: "j-001",
          side: "low",
          unit: "deg",
          deflection_mm: 0.05,
          samples: 46,
          left_out: #[
            #{
              id: "IF-001",
              kind: "fit",
              a: "moving",
              b: "fixed",
              a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
            }
          ],
          status: "pass",
          measured: 45.0,
        },
        #{ joint: "j-002", status: "not_applicable", reason: "fixed_joint" }
      ],
    },
  }
);

@@example(
  KernelStepQueryOutput,
  #{
    operation: "step_query",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    values: #{ bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[40.0, 20.0, 3.0] } },
  }
);

@@example(
  KernelStepQueryOutput,
  #{
    operation: "step_query",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    values: #{ distance_mm: 17.0 },
  }
);

@@example(
  KernelDiffOutput,
  #{
    operation: "diff",
    kernel: #{ name: "build123d", version: "0.9.1" },
    rows: #[
      #{
        pn: "LMP-0003",
        state: "changed",
        method: "exact",
        shared_mm3: 41250.5,
        a_only_mm3: 0.0,
        b_only_mm3: 1820.25,
      },
      #{ pn: "LMP-0010", state: "unknown", method: "unknown", reason: "budget" }
    ],
  }
);

@@example(
  KernelQueryInvalidOutput,
  #{
    operation: "step_query",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    invalid: #{
      code: "kernel.query_invalid",
      message: "face 40 is not in the file, which has 18 faces",
    },
  }
);

@@example(
  KernelQueryInvalidOutput,
  #{
    operation: "diff",
    kernel: #{ name: "build123d", version: "0.9.1" },
    invalid: #{
      code: "kernel.geometry_mismatch",
      message: "the STEP of LMP-0003 on side A does not hash to its sha256",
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
  }
);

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

@@example(CadAppRotation, #{ axis: #[1, 0, 0], deg: 90 });

@@example(
  CadAppDocumentVersion,
  #{ name: "0.1.0", commit: "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2" }
);

@@example(CadAppDocumentMaterial, #{ name: "PETG", density_g_cm3: 1.27 });

@@example(
  CadAppDocumentPart,
  #{
    pn: "LMP-0004",
    title: "Lamp head",
    supply: "buy",
    step: "/work/lamp/out/parts/LMP-0004/part.step",
  }
);

@@example(
  CadAppDocumentSubassembly,
  #{ id: "arm_sub", title: "Arm", parent: "frame_sub" }
);

@@example(
  CadAppDocumentOccurrence,
  #{
    id: "arm",
    `sub`: "arm_sub",
    at: #[160, -11.005, 40],
    rot: #{ axis: #[1, 0, 0], deg: 90 },
    role: "product",
  }
);

@@example(
  CadAppDocumentJoint,
  #{
    id: "j-003",
    type: "revolute",
    parent: "arm/elbow",
    child: "head",
    axis: #[0, 1, 0],
    origin: #[160, 0, 40],
    nominal: 0,
    range: #[-45, 45],
  }
);

@@example(CadAppDocumentProperties, #{ Visibility: false });

@@example(
  CadAppDocumentObject,
  #{
    label: "LMP-0004 solid",
    typeId: "Part::Feature",
    parent: "LMP-0004 Lamp head",
    properties: #{ Visibility: true },
  }
);

@@example(
  CadAppDocumentExportInput,
  #{
    project: "lamp-fdm",
    version: #{
      name: "0.1.0",
      commit: "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2",
    },
    parts: #[
      #{
        pn: "LMP-0001",
        title: "Base plate and pivot boss",
        supply: "make",
        material: #{ name: "PETG", density_g_cm3: 1.27 },
        step: "/work/lamp/out/parts/LMP-0001/part.step",
      }
    ],
    subassemblies: #[],
    occurrences: #[
      #{
        id: "base",
        pn: "LMP-0001",
        at: #[0, 0, 0],
        rot: #{ axis: #[0, 0, 1], deg: 0 },
        role: "product",
      }
    ],
    joints: #[],
  }
);

@@example(
  CadAppDocumentExportOutput,
  #{
    label: "lamp-fdm",
    objects: #[
      #{
        label: "LMP-0001 Base plate and pivot boss",
        typeId: "App::Part",
        parent: null,
        properties: #{ Visibility: false },
      },
      #{
        label: "LMP-0001 solid",
        typeId: "Part::Feature",
        parent: "LMP-0001 Base plate and pivot boss",
        properties: #{ Visibility: true },
      }
    ],
  }
);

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
