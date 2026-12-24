// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A build's receipt, receipt.json in its job directory and later in its build tree (design-v8.7 §3 Build tree; M3.1,
// bead bhn-ni4ib.1). M3.1 writes the recipe's version commit and inputs, the sha256 of each [build.inputs] file as
// the job staged it. M3.7 (bead bhn-ni4ib.8) adds the expected set and the outputs; the runtime, options and part
// rows come with M3.9.

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "../provider/protocol.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/receipt/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.1",
      note: """
        `store/receipt.schema.json` moves from 0.2.0 to 0.2.1, a patch: the shape is unchanged, and only the description of `outputs` changes (design-v8.7 §6 Topology optimisation; M3.21, bead `bhn-ni4ib.22`). After the STEP of each built part that isn't made, the outputs list the features document of each built part at its path in its kernel's folder, such as `kernel/cadquery/parts/LMP-0001/features.json`: no release output, but what a reader of the part's features, such as a topology run, holds them to. Migration note: a 0.2.0 receipt lists no features document, so a topology run refuses its build until it is built again.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/receipt.schema.json` moves from 0.1.0 to 0.2.0, a breaking change, announced by the minor version while the contract is 0.x (design-v8.7 §3 Build tree; M3.7, bead `bhn-ni4ib.8`). `BuildReceipt` gains the required `job_id`, the build job that wrote it, whose job directory is `job-<job_id>` and whose `BuildPayload` names the same id, the required `project_id`, the project the version is of, and the required `checks_sha256`, the sha256 of the `checks.json` bytes the build published just before it, so a reader credits a build only from a receipt of that job, that project and those checks. It gains the required `expected`, each pair of the build's expected set as a `ReceiptExpected` (`check`, `subject`), in the expected set's order, and the required `outputs`, each planned output that holds bytes as a `ReceiptOutput`: its `role`, the output's path in the build tree, its `subject`, the `sha256` and `size` of one read of the file, and its `producer`, the provider that wrote it or `benchhand` for the core. After them come the STEP of each other built part, a part not made, at its path in its kernel's folder, such as `kernel/cadquery/parts/LMP-0003/part.step`: no release output, but the evidence the part built. Then, for a build that assembled, the scene STEP and GLB at their paths in the assemble stage's folder, `assemble/models/assembly/scene.step` and `scene.glb`, the evidence of the stage. A planned role with no bytes has no row: `checks.json` names it with `output.missing`. Migration note: a reader of a 0.1.0 receipt finds no `expected` or `outputs`; no build wrote one outside its job directory, so none is kept.
        """,
    },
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
@extension("x-version", "0.2.1")
@extension("x-status", "provisional")
model BuildReceipt {
  /** The build job that wrote the receipt: its job directory is job-<job_id>, and its BuildPayload names the same id */
  job_id: Jobs.Job.JobId;

  /** The project the version is of, the ULID of benchhand.toml [project] id */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  project_id: string;

  /** The sha256 of the checks.json bytes the build published before this receipt */
  checks_sha256: Provider.Protocol.Sha256;

  recipe: BuildRecipe;

  /** Each pair of the build's expected set, in its order, at most 100,000 */
  @maxItems(100000)
  expected: ReceiptExpected[];

  /** Each planned output that holds bytes, in the plan's order, then the STEP of each other built part, a part not made, in its kernel's folder, then the features document of each built part in its kernel's folder, then the assembly's scene STEP and GLB in the assemble stage's folder, at most 100,000 */
  @maxItems(100000)
  outputs: ReceiptOutput[];
}

/** One (check, subject) pair the build expects exactly one result for. The object is closed */
model ReceiptExpected {
  /** The check id, as process/check-result's check */
  @pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)?$")
  check: string;

  /** What the check runs on, such as a part number, a load case or project */
  @minLength(1)
  @maxLength(512)
  subject: string;
}

/** One output a build wrote: its role, the path in the build tree, what it belongs to, the sha256 and size of one read of the file, and the producer that wrote it. The object is closed */
model ReceiptOutput {
  /** The output's path in the build tree, such as step/LMP-0001.step */
  role: Provider.Protocol.KernelOutDirPath;

  /** The part number or project the output belongs to */
  @minLength(1)
  @maxLength(512)
  subject: string;

  sha256: Provider.Protocol.Sha256;

  /** The file's size in bytes, 1 or more: a role with no bytes isn't an output */
  @minValue(1)
  @maxValue(9007199254740991)
  size: integer;

  /** The provider that wrote the file, such as kernel-build123d, or benchhand for the core */
  @pattern("^[a-z][a-z0-9-]*$")
  @maxLength(64)
  producer: string;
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
    job_id: "01JH0000000000000000000001",
    project_id: "01JH0000000000000000000000",
    checks_sha256: "4c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f3a5b7c9d1e3f5a7b9c1d",
    recipe: #{
      version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      inputs: #{
        font: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
      },
    },
    expected: #[
      #{ check: "readback", subject: "LMP-0001" },
      #{ check: "outputs_present", subject: "project" }
    ],
    outputs: #[
      #{
        role: "step/LMP-0001.step",
        subject: "LMP-0001",
        sha256: "9b1d3c5e7f2a4b6c8d0e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c",
        size: 48211,
        producer: "kernel-build123d",
      }
    ],
  }
);
