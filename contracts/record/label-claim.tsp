// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/label-claim/")
namespace Records.LabelClaim;

/** Provisional: a label claim, .benchhand/sealed/versions/<V>.<first 12 hex digits of manifest_sha256>.claim.json, which a seal writes beside its version folder .benchhand/sealed/versions/<V>/. It names the version by its version digest, the sha256 of the raw bytes of that folder's manifest.json, and the staged build it sealed by its build digest, the sha256 of the build's build.json in RFC 8785 canonical JSON. The two digests are different values. Two seals of one label write two claims with different file names, so a git merge keeps both, and two claims that name one label are a label collision. The user resolves a collision by deleting the losing claim in git; the other seal stands. A claim is derived from its version folder, and a version folder without its claim gets it from the next seal */
@summary("benchhand label claim (<V>.<sha12>.claim.json), provisional")
@id("https://benchhand.dev/contracts/record/label-claim.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model LabelClaim {
  /** The version label the seal published */
  version: Common.version;

  /** The version digest: the sha256 of the raw bytes of .benchhand/sealed/versions/<V>/manifest.json. Its first 12 hex digits are in the claim's file name. It is never the build digest */
  manifest_sha256: Common.sha256;

  /** The build digest of the staged build the seal sealed: the sha256 of its build.json in RFC 8785 canonical JSON. It is never the version digest */
  build_digest: Common.sha256;
}

@@example(
  LabelClaim,
  #{
    version: "v4",
    manifest_sha256: "9f2c4e1a7b3d5f6e8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7",
    build_digest: "6b1d0e2f3a4c5b6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d",
  }
);
