// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A build's receipt, receipt.json in its job directory and later in its build tree (design-v8.7 §3 Build tree; M3.1,
// bead bhn-ni4ib.1). M3.1 writes the recipe's version commit and inputs, the sha256 of each [build.inputs] file as
// the job staged it; the runtime, options, expected set, outputs and part rows come with M3.7 and M3.9.

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/receipt/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/receipt.schema.json` (version `0.1.0`) is provisional and new. Its root, `BuildReceipt`, is a build's `receipt.json` (design-v8.7 §3 Build tree; M3.1, bead `bhn-ni4ib.1`). It holds `recipe`, a `BuildRecipe` of `version_commit`, the commit the job materialised, and `inputs`, the sha256 of each `[build.inputs]` file by its name, hashed from the bytes the job staged, so they equal the version manifest's `inputs`. The recipe's `runtime` and `options`, and the receipt's `expected`, `outputs` and `parts`, are added by the beads that produce them (M3.7, M3.9). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Receipt;

/** Provisional: what a build was made from. The object is closed (design-v8.7 §3 Build tree) */
@summary("BuildReceipt")
@id("https://benchhand.dev/contracts/store/receipt.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model BuildReceipt {
  recipe: BuildRecipe;
}

/** The version a build read and the input files it staged. The object is closed */
model BuildRecipe {
  /** The version commit V the job materialised its source from */
  version_commit: Store.Manifest.CommitId;

  /** The sha256 of each [build.inputs] file as the job staged it, by the input's name */
  @maxProperties(1000)
  inputs: Record<Provider.Protocol.Sha256>;
}

@@example(
  BuildReceipt,
  #{
    recipe: #{
      version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      inputs: #{
        font: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
      },
    },
  }
);
