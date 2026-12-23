// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/seal-intent/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `record/seal-intent.schema.json` (version `0.2.0`) is provisional. It is a seal intent, `.benchhand/staging/<job-id>/seal.json`, which a seal writes before its commit point (spec 003, FR-057, FR-059 and FR-060, analyze check C1). Recovery reads it to complete an interrupted seal without the database. The intent requires `version`, `manifest_sha256`, `build_digest` and `carried`, and refuses any other key. `carried` may be empty. Each carried check requires three fields:
        
        - `kind`, which refers to the whole `BundleKind` of `record/bundle-manifest`. A `not` refuses `versions`, because a version is never a carried check.
        - `subject`, one path segment with no NUL, never `.` or `..`.
        - `staged_manifest_sha256`, the sha256 of the staged result's `manifest.json`.
        
        The generated Python model drops the `not` rules and `uniqueItems`, so `benchhand_contracts.SealIntent` checks each intent it builds against the published schema. The seal writes `carried` in order of `kind`, then `subject`, with each pair once: a tool rule, not a schema rule. Spec 003 owns it. Migration note: none, because no file of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/seal-intent.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Records.SealIntent;

/** Provisional: a seal intent, .benchhand/staging/<job-id>/seal.json. A seal writes it under the staged build's exclusive fence, before its commit point: to a temporary file, synced, renamed into place, with the folder synced. It names the version the seal publishes by its label and its version digest, the sha256 of the raw bytes of the version's manifest.json, and the staged build it seals by its build digest, the sha256 of the build's build.json in RFC 8785 canonical JSON. The two digests are different values. It lists the staged checks the seal chose to carry, so recovery completes an interrupted seal from the intent alone. The seal's staging cleanup removes it before the build. It is never sealed and never cited. That carried is sorted by kind, then by subject, and names each kind and subject pair once, is a tool rule, not a schema rule */
@summary("benchhand seal intent (seal.json), provisional")
@id("https://benchhand.dev/contracts/record/seal-intent.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model SealIntent {
  /** The version label the seal publishes */
  version: Common.version;

  /** The version digest of the manifest the seal publishes: the sha256 of the raw bytes of .benchhand/sealed/versions/<V>/manifest.json. It is never the build digest */
  manifest_sha256: Common.sha256;

  /** The build digest of the staged build the seal seals: the sha256 of its build.json in RFC 8785 canonical JSON. It is never the version digest */
  build_digest: Common.sha256;

  /** Each staged check the seal chose to carry from .benchhand/staging/<job-id>/results/<kind>/<S>/ to .benchhand/sealed/<kind>/<V>/<S>/; empty when it carries none */
  @uniqueItems
  carried: carried_check[];
}

/** One staged check the seal chose to carry, by its staged identity */
model carried_check {
  /** The check's bundle kind. A version is never a carried check, so the kind is never versions */
  @extension("not", #{ `const`: "versions" })
  kind: BundleManifest.BundleKind;

  /** The check's subject, the <S> folder of its staged and sealed paths, such as LMP-0001 */
  subject: carried_subject;

  /** The sha256 of the raw bytes of the staged result's manifest.json */
  staged_manifest_sha256: Common.sha256;
}

/** One path segment: no /, \ or NUL, and never . or .. */
@minLength(1)
@pattern("^[^/\\\\\\u0000]+$")
@extension("not", #{ pattern: "^\\.{1,2}$" })
scalar carried_subject extends string;

@@example(
  SealIntent,
  #{
    version: "v4",
    manifest_sha256: "9f2c4e1a7b3d5f6e8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7",
    build_digest: "6b1d0e2f3a4c5b6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d",
    carried: #[
      #{
        kind: "analysis",
        subject: "assembly",
        staged_manifest_sha256: "7777777777777777777777777777777777777777777777777777777777777777",
      },
      #{
        kind: "checks",
        subject: "LMP-0001",
        staged_manifest_sha256: "8888888888888888888888888888888888888888888888888888888888888888",
      }
    ],
  }
);
@@example(
  SealIntent,
  #{
    version: "v1",
    manifest_sha256: "0a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f9",
    build_digest: "f9e8d7c6b5a40312f9e8d7c6b5a40312f9e8d7c6b5a40312f9e8d7c6b5a40312",
    carried: #[],
  }
);
