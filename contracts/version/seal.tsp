// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../jobs/job.tsp";
import "../record/common.tsp";
import "../record/bundle-manifest.tsp";
import "../record/seal-intent.tsp";
import "../tool/descriptor.tsp";
import "./parts.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/version/seal/")
namespace Version.Seal;

const VersionSealTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.seal",
  title: "Seal a version",
  description: "Seals the latest completed staged build and the authored record as the next version `vN` under `.benchhand/sealed/versions/`, with its binaries in the object store, and carries forward that build's staged check results. Needs a completed staged build whose recorded record inputs match the record, the project's main line, and no unresolved version-label collision.",
  access: "write",
  stage_gate_class: "seal",
  execution_mode: "sync-or-job",
  idempotency_key: "idempotency_key",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of version.seal, which seals the latest completed staged build and the authored record as the next version (spec 003, FR-050 and FR-054). The root carries the VersionSealTool descriptor, whose idempotency key field is idempotency_key, and the payload is VersionSealPayload. A refusal is the envelope's refused or error, never a payload */
@summary("version.seal arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/version/seal.schema.json")
@extension("x-version", "0.4.1")
@extension("x-status", "provisional")
@extension("x-tool", VersionSealTool)
@extension("x-tool-payload", VersionSealPayload)
model VersionSealInput {
  /** The caller's idempotency key for this seal, by spec 004's IdempotencyKey rules (its FR-026) */
  idempotency_key?: Jobs.Job.IdempotencyKey;
}

/** The version a seal published, with each staged check it carried and each it didn't, the managed files it restored and its staging cleanup (FR-057, FR-058, FR-030, FR-064, FR-060). That carried and not_carried are sorted by kind, then by subject, and name each kind and subject pair once between them, and that a sealed_path names its kind, the version and its subject, are tool rules, not schema rules */
model VersionSealPayload {
  /** The new version's label */
  version: Records.Common.version;

  /** The new version folder, project-relative */
  path: Version.Parts.version_folder;

  /** The version digest: the sha256 of the raw bytes of the version's manifest.json. It is never the build digest */
  manifest_sha256: Records.Common.sha256;

  /** The build digest of the staged build the seal sealed. It is never the version digest */
  build_digest: Records.Common.sha256;

  /** Each staged check the seal carried; empty when it carried none */
  @uniqueItems
  carried: carried_entry[];

  /** Each staged check the seal didn't carry, with its reason; empty when it carried them all */
  @uniqueItems
  not_carried: not_carried_entry[];

  /** Each managed file the seal restored to its managed content; empty when both were already managed */
  @uniqueItems
  managed_files_restored: managed_file[];

  /** The job ids of the staged builds the cleanup removed */
  @uniqueItems
  staging_removed: Jobs.Job.JobId[];

  /** The bytes of the build outputs that staging still holds after the cleanup, the sum of the output_bytes that each staged build left there records in its build.json; absent when a folder left in staging records no size or the cleanup stopped, since the seal never walks staging to count them (spec 003, FR-064). A reader takes an absent value as not known, never as 0 */
  @minValue(0)
  staging_retained_bytes?: integer;

  /** The interrupted seal this seal completed first; absent when there was none */
  recovered?: recovered_seal;
}

/** One staged check the seal carried, by its staged identity and its sealed path. A version is never a carried check, so the kind is never versions */
@extension(
  "if",
  #{ properties: #{ kind: #{ `const`: "versions" } }, required: #["kind"] }
)
@extension(
  "then",
  #{ properties: #{ kind: #{ not: #{ `const`: "versions" } } } }
)
model carried_entry {
  /** The check's bundle kind, never versions */
  kind: Records.BundleManifest.BundleKind;

  ...OmitProperties<Records.SealIntent.carried_check, "kind">;

  /** Where the seal sealed the check: .benchhand/sealed/<kind>/<V>/<S> */
  sealed_path: sealed_check_path;
}

/** One staged check the seal didn't carry, by its staged identity. A version is never a carried check, so the kind is never versions. changed_inputs is present exactly when the reason is changed_input */
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{ kind: #{ `const`: "versions" } },
        required: #["kind"],
      },
      then: #{ properties: #{ kind: #{ not: #{ `const`: "versions" } } } },
    }
  ]
)
@extension(
  "if",
  #{
    properties: #{ reason: #{ `const`: "changed_input" } },
    required: #["reason"],
  }
)
@extension("then", #{ required: #["changed_inputs"] })
@extension("else", #{ not: #{ required: #["changed_inputs"] } })
model not_carried_entry {
  /** The check's bundle kind, never versions */
  kind: Records.BundleManifest.BundleKind;

  ...OmitProperties<Records.SealIntent.carried_check, "kind">;
  reason: not_carried_reason;

  /** The project-relative path of each input the check recorded whose bytes differ from the seal's snapshot; none holds a NUL */
  @minItems(1)
  @uniqueItems
  @extension("not", #{ contains: #{ pattern: "\\u0000" } })
  changed_inputs?: Common.Finding.ProjectPath[];
}

/** Why a seal didn't carry a staged check (FR-057, FR-062): other_build, it ran against another build; changed_input, an input it recorded differs from the seal's snapshot; manifest_unverified, its staged manifest doesn't verify; writer_unverified, the seal can't confirm benchhand's writer published it */
union not_carried_reason {
  "other_build",
  "changed_input",
  "manifest_unverified",
  "writer_unverified",
}

/** The two files benchhand manages (FR-026) */
union managed_file {
  ".benchhand/.gitignore",
  ".benchhand/.gitattributes",
}

/** An interrupted seal that this seal completed before its own (FR-060). That completed lists the steps in the order of recovery_step is a tool rule, not a schema rule */
model recovered_seal {
  /** The interrupted seal's version label */
  version: Records.Common.version;

  /** Each recovery step this seal performed on the interrupted seal; a step the interrupted seal had already finished is not listed, so it is empty when recovery found every step done */
  @uniqueItems
  completed: recovery_step[];
}

/** A step of FR-060 that recovery performs on an interrupted seal: claim, it wrote the missing label claim; carried_checks, it landed at least one check the intent lists; managed_files, it restored at least one managed file; staging_cleanup, it completed the staging cleanup, which removes the intent (a cleanup that failed with a warning is not listed) */
union recovery_step {
  "claim",
  "carried_checks",
  "managed_files",
  "staging_cleanup",
}

/** A carried check's sealed folder: .benchhand/sealed/<kind>/<V>/<S>, with <S> one path segment, never . or .. */
@pattern("^\\.benchhand/sealed/[a-z]+/v[1-9][0-9]*/[^/\\\\\\u0000]+$")
@extension("not", #{ pattern: "/\\.{1,2}$" })
scalar sealed_check_path extends string;

@@example(VersionSealInput, #{});
@@example(VersionSealInput, #{ idempotency_key: "seal:2026-03-02:01" });
@@example(
  VersionSealPayload,
  #{
    version: "v4",
    path: ".benchhand/sealed/versions/v4",
    manifest_sha256: "9f2c4e1a7b3d5f6e8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7",
    build_digest: "6b1d0e2f3a4c5b6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d",
    carried: #[
      #{
        kind: "analysis",
        subject: "assembly",
        staged_manifest_sha256: "7777777777777777777777777777777777777777777777777777777777777777",
        sealed_path: ".benchhand/sealed/analysis/v4/assembly",
      }
    ],
    not_carried: #[
      #{
        kind: "checks",
        subject: "LMP-0001",
        staged_manifest_sha256: "8888888888888888888888888888888888888888888888888888888888888888",
        reason: "other_build",
      },
      #{
        kind: "checks",
        subject: "LMP-0002",
        staged_manifest_sha256: "9999999999999999999999999999999999999999999999999999999999999999",
        reason: "changed_input",
        changed_inputs: #["design/parts/LMP-0002/part.yaml"],
      },
      #{
        kind: "drawings",
        subject: "LMP-0001",
        staged_manifest_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        reason: "manifest_unverified",
      },
      #{
        kind: "renders",
        subject: "assembly",
        staged_manifest_sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        reason: "writer_unverified",
      }
    ],
    managed_files_restored: #[".benchhand/.gitignore"],
    staging_removed: #["build-01JDQ3", "build-01JDQ2"],
    staging_retained_bytes: 1048576,
    recovered: #{
      version: "v3",
      completed: #[
        "claim",
        "carried_checks",
        "managed_files",
        "staging_cleanup"
      ],
    },
  }
);
@@example(
  VersionSealPayload,
  #{
    version: "v1",
    path: ".benchhand/sealed/versions/v1",
    manifest_sha256: "0a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f9",
    build_digest: "f9e8d7c6b5a40312f9e8d7c6b5a40312f9e8d7c6b5a40312f9e8d7c6b5a40312",
    carried: #[],
    not_carried: #[],
    managed_files_restored: #[],
    staging_removed: #["build-01JDQ1"],
  }
);
