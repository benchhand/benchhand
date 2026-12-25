// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model.export tool (spec 016, FR-030 to FR-033, FR-065; data-model.md, model/*), and the version selector
// that model.export and the inspect tools share. Its descriptor carries the flag kernel-tools (research R12).

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "../provider/protocol.tsp";
import "../record/common.tsp";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/model/export/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `model/export.schema.json` moves from 0.2.0 to 0.3.0 (design-v8.7 §14 M3.1, C-27; bead `bhn-ni4ib.35`). `VersionSelector` gains a third member, a saved version's name such as `0.1.0`, a `ManifestSemver`, beside the sealed label `v1` and `{staged: <job id>}`. On a v8 project the tool reads the version from the job directory of its build, `.benchhand/tmp/job-<ulid>/`: the STEP each part's receipt row lists, the part's process and material from the version commit's `part.toml`, and a density from its `materials.toml`; a saved version with no build is `kernel.geometry_missing`, and `{staged}` names the build job `model.build` returned. The descriptor is `v8_layout`, so the server that binds a v8 project lists it. A project on the old layout reads sealed labels and staged builds as before, and refuses a name that isn't a sealed label with `kernel.version_unknown`. Migration note: none for a caller of the old layout; a v8 caller names `0.1.0` or a build job.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `model/export.schema.json` (version `0.2.0`) is provisional. Its root, `ExportInput`, is the arguments of `model.export` (spec 016, FR-030 to FR-033, FR-065): `version`, a `VersionSelector`, the optional `parts` and `formats`, `stl`, `3mf` or both. `VersionSelector` is a `oneOf` of a sealed version label and a `StagedBuildRef`, `{staged: <job id>}`, and `model/inspect` reuses it. It carries the `model.export` descriptor: a write tool, `sync-or-job`, behind the flag `kernel-tools`. Its payload, `ExportPayload`, holds `files`, each with `pn`, `format`, a `path` under `.benchhand/exports/<version>/`, `sha256` and `bytes`, and `checks`, each with `closed`, `outward` and an optional `crack`. Spec 016 owns it. Migration note: none, because no message of this shape existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `model/export.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Models.Export;

const ModelExportTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.export",
  title: "Export meshes",
  description: "Exports each part of a sealed version, a saved version of a v8 project such as 0.1.0 (read from the job directory of its build), or of a staged build by its job id, as STL, 3MF or both, with the part's colour and material from that version's record. Writes the checked files under `.benchhand/exports/<version>/`, never into the record, staging or `.benchhand/sealed/`. Each file is named with its sha256, beside its mesh check: closed, wound outward and free of cracks. Refuses a version that doesn't exist and a part it doesn't hold.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  phase: 4,
  flag: "kernel-tools",
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of model.export (spec 016, FR-030 to FR-033, FR-065). The root carries the ModelExportTool descriptor, and the payload is ExportPayload. version names a sealed version or a staged build, which the host resolves once per call; parts limits the export to those parts; formats names stl, 3mf or both */
@summary("model.export arguments, provisional")
@id("https://benchhand.dev/contracts/model/export.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", ModelExportTool)
@extension("x-tool-payload", ExportPayload)
model ExportInput {
  version: VersionSelector;

  /** The parts to export, at least one and at most 5,000, each once; absent exports every part of the version */
  @minItems(1)
  @maxItems(5000)
  @uniqueItems
  parts?: Records.Common.pn[];

  /** stl, 3mf or both, each once */
  @minItems(1)
  @maxItems(2)
  @uniqueItems
  formats: Provider.Protocol.KernelExportFormat[];
}

/** The version a kernel tool reads: a sealed version by its label, a v8 project's saved version by its name, or a staged build by its job id (FR-065, C-27). The host resolves it once per call and sends the provider that version's verified geometry; no provider resolves a label */
@oneOf
union VersionSelector {
  Records.Common.version,
  Store.Manifest.ManifestSemver,
  StagedBuildRef,
}

/** A staged build, by the job id that names its folder under .benchhand/staging/ */
model StagedBuildRef {
  staged: Jobs.Job.JobId;
}

/** The exported files and their mesh checks (FR-030, FR-033, FR-065). Each path lies under .benchhand/exports/<version>/, where <version> is the label or the staged build's job id; that path rule is a tool rule, not a schema rule */
model ExportPayload {
  /** One per part and format, at most 10,000 */
  @maxItems(10000)
  files: ExportFile[];

  /** One per part and format, at most 10,000 */
  @maxItems(10000)
  checks: ExportCheck[];
}

/** One exported file */
model ExportFile {
  pn: Records.Common.pn;
  format: Provider.Protocol.KernelExportFormat;

  /** The file, project-relative, under .benchhand/exports/ */
  @maxLength(4096)
  @pattern("^\\.benchhand/exports/[^/\\\\\\u0000]+/[^/\\\\\\u0000]+$")
  @extension("not", #{ pattern: "/\\.{1,2}(/|$)" })
  path: string;

  sha256: Records.Common.sha256;

  @minValue(0)
  bytes: integer;
}

/** One mesh's check: closed, wound outward, and the crack it has, when it has one (FR-033) */
model ExportCheck {
  pn: Records.Common.pn;
  format: Provider.Protocol.KernelExportFormat;
  closed: boolean;
  outward: boolean;

  /** The crack found, when the mesh has one */
  @minLength(1)
  @maxLength(500)
  crack?: string;
}

@@example(ExportInput, #{ version: "v4", formats: #["stl", "3mf"] });
@@example(
  ExportInput,
  #{
    version: #{ staged: "build-01JDQ4" },
    parts: #["LMP-0003"],
    formats: #["3mf"],
  }
);
@@example(
  ExportPayload,
  #{
    files: #[
      #{
        pn: "LMP-0003",
        format: "stl",
        path: ".benchhand/exports/v4/LMP-0003.stl",
        sha256: "3b7d1c9e5f0a2b4c6d8e0f1a3b5c7d9e1f2a4b6c8d0e2f4a6b8c0d2e4f6a8b0c",
        bytes: 184084,
      },
      #{
        pn: "LMP-0003",
        format: "3mf",
        path: ".benchhand/exports/v4/LMP-0003.3mf",
        sha256: "9a8b7c6d5e4f30211a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7081",
        bytes: 61230,
      }
    ],
    checks: #[
      #{ pn: "LMP-0003", format: "stl", closed: true, outward: true },
      #{ pn: "LMP-0003", format: "3mf", closed: true, outward: true }
    ],
  }
);
