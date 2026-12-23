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
@baseUri("https://benchhand.dev/contracts/version/seal/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `version/seal.schema.json` (version `0.5.0`) is provisional. Its root, `VersionSealInput`, is the arguments of `version.seal`: an optional `idempotency_key` and no other key (spec 003, FR-050). The key is spec 004's `IdempotencyKey` scalar from `jobs/job`, by `$ref` alone, so its pattern and length live in the jobs contract only (spec 004, FR-026). The root carries the `VersionSealTool` descriptor, whose key field is `idempotency_key`. Its `$defs` hold the payload, `VersionSealPayload` (spec 003, FR-030, FR-050, FR-057, FR-058, FR-060 and FR-064). It requires `version`, `path`, `manifest_sha256`, `build_digest`, `carried`, `not_carried`, `managed_files_restored` and `staging_removed`, with `staging_retained_bytes` and `recovered` optional, and `recovered` requires `version` and `completed`. Its `path` is only ever `.benchhand/sealed/versions/<V>`, the `version_folder` pattern, so a payload naming `hw/versions/<V>` is refused:
        
        - A `carried` entry is a seal intent's carried check, its `kind` from `record/bundle-manifest`'s `BundleKind`, with its `sealed_path` under `.benchhand/sealed/`. An object-level `if` refuses `kind` `versions`, so `kind` stays a plain `$ref`.
        - A `not_carried` entry is a carried check's three fields with a `reason`: `other_build`, `changed_input`, `manifest_unverified` or `writer_unverified`. An `if` in its `allOf` refuses `kind` `versions`, as in a `carried` entry. An `if` requires `changed_inputs` when the reason is `changed_input` and refuses it otherwise, and a `not` refuses a changed input that holds a NUL.
        - `managed_files_restored` lists `.benchhand/.gitignore` or `.benchhand/.gitattributes`, each at most once.
        - `staging_removed` lists job ids, and `staging_retained_bytes`, when present, is a non-negative integer.
        - `recovered` names the version label of the interrupted seal this seal completed, and `completed` lists each recovery step the seal performed on it: `claim`, `carried_checks`, `managed_files` or `staging_cleanup`, each at most once (spec 003, FR-060 and data-model.md, `version.seal`; bead bhn-8r96). A step the interrupted seal had already finished is not listed, so the list is empty when recovery found every step done. The stub of 0.1.0 is gone. The tool lists the steps in the order of FR-060, which the schema doesn't check.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `version/seal.schema.json` moves from 0.4.1 to 0.5.0.
        """,
    },
    #{
      version: "0.4.1",
      note: """
        `version/seal.schema.json` 0.4.1 states what `staging_retained_bytes` counts (bead bhn-edsas; spec 003, FR-064): the sum of the `output_bytes` that each staged build the cleanup left in staging records in its `build.json`, from `record/staged-build` 0.2.0. The field stays absent when anything else is left in staging, such as a folder without `build.json` or a `build.json` that records no size, or when the cleanup stopped, so it is never a partial sum. Only the description changed, so the patch version goes up. Migration note: none.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `version/seal.schema.json` 0.4.0 makes `staging_retained_bytes` optional (bead bhn-5tze; spec 003, FR-064). FR-064 lets the seal report the bytes staging still holds only from sizes it already knows and forbids walking staging to count them, and neither `build.json` nor the job record holds a size yet, so the seal leaves the field out. The change is breaking for a reader that relied on the field, and while the contract is at 0.x a breaking change needs a minor bump. Migration note: a reader treats an absent `staging_retained_bytes` as not known, never as 0. Nothing produced a 0.3.0 payload yet, because the seal tool's body isn't built.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `version/seal.schema.json` 0.3.0 adds the optional `idempotency_key` to `VersionSealInput` and the `VersionSealTool` descriptor on its root, as the `x-tool` extension, with `x-tool-payload` naming `VersionSealPayload` (spec 003, FR-050 and B10; plan-review C6; spec 011, research R2). Key and descriptor land in one change, as C6 requires. The values are data-model.md's: access `write`, stage-gate class `seal`, mode `sync-or-job`, key field `idempotency_key`, phase 3, no flag, and all four annotations false. A new optional input field and a new registry entry are additive, so the minor version goes up, and the breaking-change check finds no breaking change. As with `version.parts`, a placeholder body satisfies the registry's body check (spec 011, FR-070) but is never listed or dispatched: no surface offers `version.seal`, and a call to it is refused as an unknown tool until its body lands. Migration note: a caller that sent `{}` still validates; a caller may now send `idempotency_key`.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `version/seal.schema.json` 0.2.0 adds the required `recovered.completed` (bead bhn-8r96). A 0.1.0 `recovered` without it is now refused, which is a minor version for a 0.x contract. Nothing produced a 0.1.0 `recovered` yet, because the seal tool isn't built, so no message needs migrating.
        
        The generated Python models of both payloads drop the `if`, `then`, `else` and `not` rules: datamodel-code-generator translates none of them, and enforcing `kind` in the model would mean a narrowed copy of `BundleKind`. The published schema refuses what the models drop, and `tests/test_contracts.py` pins that refusal for the prototype `path`, for `kind` `versions` and for the `build_digest` rule. From `version/parts` 0.2.0 and `version/seal` 0.3.0 the validation step checks each `version.parts` and `version.seal` payload against its published schema at run time, because each tool's descriptor registers its payload. A payload the schema refuses, such as a `carried` or `not_carried` entry of `kind` `versions`, is withheld: the result is an error with a `chain.validation.result_invalid` finding. Each contract goes to `1.0.0` with its tool's public registration once the tool is implemented. Spec 003 owns them. Migration note: none, because no message of this shape existed before.
        """,
    }
  ]
)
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
@id("https://benchhand.dev/contracts/version/seal.schema.json")
@extension("x-version", "0.5.0")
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
