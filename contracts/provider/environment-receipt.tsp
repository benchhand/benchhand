// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The receipt of a provider's last environment, in the environment store beside the environments (bead bhn-kv5q6;
// ADR-0034). The core's builder writes it and a plain doctor reads it, so neither holds a copy.

import "@typespec/json-schema";
import "./manifest.tsp";
import "./protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}provider/environment-receipt/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `provider/environment-receipt.schema.json` (version `0.1.0`) is provisional and new. Its root, `EnvironmentReceipt`, is `<cache>/env-records/<provider>.json`, which the environment builder writes each time it hands out a finished `uv` environment for a provider and a plain `benchhand doctor` reads back in another process (bead `bhn-kv5q6`; ADR-0034). It holds `provider`, a `provider/manifest` `ProviderName`; `key`, the complete key of the environment; `inputs`, the sha256 of the manifest inputs the key was resolved from; `files`, the name and sha256 of each pinned file the environment was built with, at most 64; and `at`, when it was written, UTC to the second. The object is closed, and a reader refuses a file that names a member twice, which a schema can't state. Migration note: none, because the contract is new; a receipt the builder wrote before it, which has no `files`, is refused and read as invalid until the next warm-up or launch rewrites it.
        """,
    }
  ]
)
namespace Provider.EnvironmentReceipt;

/** A UTC time to the second, YYYY-MM-DDTHH:MM:SSZ. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar ReceiptTime extends string;

/** A pinned file the environment was built with: its name in the environment's files folder and the sha256 of its bytes */
model PinnedFileRef {
  /** The file's name in the files folder */
  name: Provider.Manifest.PinnedFileName;

  /** The sha256 of the file's bytes */
  sha256: Provider.Protocol.Sha256;
}

/** Provisional: the receipt of a provider's last environment, env-records/<provider>.json in the environment store. key is the complete key of the environment, inputs the sha256 of the manifest inputs the key was resolved from, files the pinned files it was built with, and at when it was written. The file holds each member once */
@summary("benchhand provider environment receipt, provisional")
@id("${ID_PREFIX}provider/environment-receipt.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model EnvironmentReceipt {
  /** The provider the environment is for */
  provider: Provider.Manifest.ProviderName;

  /** The complete key of the environment, 64 lowercase hex digits */
  key: Provider.Protocol.Sha256;

  /** The sha256 of the manifest inputs the key was resolved from: its name and its environment table */
  inputs: Provider.Protocol.Sha256;

  /** The pinned files the environment was built with; empty when the manifest pins none */
  @maxItems(64)
  files: PinnedFileRef[];

  /** When the receipt was written, UTC to the second */
  at: ReceiptTime;
}

@@example(
  EnvironmentReceipt,
  #{
    provider: "solver-calculix",
    key: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    inputs: "3770188f2b2afb697c0c5238caca76ea9483d244170012cf614925b476f22a7d",
    files: #[
      #{
        name: "ccx_2.21.src.tar.bz2",
        sha256: "bb619198d37780b31d836255beb46f31e79296ed9974f12e174662cbad3f0bc7",
      }
    ],
    at: "2027-01-02T09:30:00Z",
  }
);
@@example(
  EnvironmentReceipt,
  #{
    provider: "kernel-build123d",
    key: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    inputs: "3770188f2b2afb697c0c5238caca76ea9483d244170012cf614925b476f22a7d",
    files: #[],
    at: "2027-01-02T09:30:00Z",
  }
);
