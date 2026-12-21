// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/seal-intent/")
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
