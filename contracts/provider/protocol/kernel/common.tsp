// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The kernel hooks' params and result, and the definitions every kernel hook body shares. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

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
