// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A build's receipt, receipt.json in its job directory and later in its build tree (design-v8.7 §3 Build tree; M3.1,
// bead bhn-ni4ib.1). M3.1 writes the recipe's version commit and inputs, the sha256 of each [build.inputs] file as
// the job staged it. M3.7 (bead bhn-ni4ib.8) adds the expected set and the outputs, and M3.9 (bead bhn-ni4ib.10)
// the part rows; the runtime and options come later.

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "../process/check-result.tsp";
import "../project/shared.tsp";
import "../provider/protocol.tsp";
import "./manifest.tsp";
import "./part-key.tsp";
import "./result-key.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/receipt/")
@extension(
  "x-history",
  #[
    #{
      version: "0.6.0",
      note: """
        `store/receipt.schema.json` moves from 0.5.0 to 0.6.0 (result cache design §8, slice 4; bead `bhn-cxy7r`). The `key_document` of `ReceiptBuiltPart` and `ReceiptReusedPart` is the new `KeptPartKeyDocument` (`store/part-key` 0.4.0): a `benchhand.part-key/2` document, which a build writes from now on, or the `benchhand.part-key/1` document a build made before wrote. The change is additive: the schema refuses nothing 0.5.0 accepted. Migration note: none: a 0.5.0 receipt still validates, and its part rows still bind to the version's source.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `store/receipt.schema.json` moves from 0.4.0 to 0.5.0 (bead `bhn-2nzqh`; result cache design, beads `bhn-kagsv` and `bhn-f01qs`). `BuildReceipt` gains the optional `reused_results`, one `ReceiptReusedResult` for each sweep side, interference pair and load case whose output came from the result cache: its `kind`, `key` and whole `key_document` (`store/result-key`), the `entry` it came from, `result-cache/<kind>/<key>`, the `payload_sha256` the lookup verified and `reused_from`, the version, commit and job that ran it, so the key recomputes from the version's source after the entry is evicted. A release refuses a build whose receipt lists one. `ReceiptOutput`'s `producer` may name a load case's entry, `result-cache/fea/<key>`, for the picture it gave, and its most length grows from 75 to 81; a receipt with such an output requires `reused_results`, holding at least one load case, so a receipt that dropped its list can't read as fresh. No build writes either yet. Migration note: none: a 0.4.0 receipt still validates, and it reused no result.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `store/receipt.schema.json` moves from 0.3.1 to 0.4.0, announced by the minor version while the contract is 0.x (design-v8.7 §9 Part cache, Binding; bead `bhn-lykus`). `ReceiptReusedPart` gains the optional `process_sha256`: the sha256 of the `process.json` (`store/part-cache-process`) the lookup verified in the part's entry, the measurements its process plugin's checks ran again over, so the receipt names the process bytes the build consumed after the entry is evicted or replaced. Migration note: none: a 0.3.1 receipt still validates, and its reused parts name no process bytes.
        """,
    },
    #{
      version: "0.3.1",
      note: """
        `store/receipt.schema.json` moves from 0.3.0 to 0.3.1, a patch: the shape is unchanged, and only the description of `outputs` changes (design-v8.7 §6 Topology optimisation; M3.21, bead `bhn-ni4ib.22`). After the STEP of each built part that isn't made, the outputs list the features document of each built part at its path in its kernel's folder, such as `kernel/cadquery/parts/LMP-0001/features.json`: no release output, but what a reader of the part's features, such as a topology run, holds them to. A reused part's features document was already an output, the entry's. Migration note: a 0.3.0 receipt lists no features document for a built part, so a topology run refuses its build until it is built again.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `store/receipt.schema.json` moves from 0.2.0 to 0.3.0, a breaking change, announced by the minor version while the contract is 0.x (design-v8.7 §3 Build tree, §9 Part cache; M3.9, bead `bhn-ni4ib.10`). `BuildReceipt` gains the required `parts`, one `ReceiptPart` for each part the build built or reused, in part-number order. A `ReceiptPart` is one of two closed objects, told apart by `source`. A `ReceiptBuiltPart`, `source: built`, is a part its kernel built in this build: its `pn`, the `measurements_sha256` of its build record and, for a part with a key, its `key` and its whole `key_document` (`store/part-key`), so the key recomputes from the version's source and the row with no provider installed; a part whose staged source changed while its kernel built it names no key. A `ReceiptReusedPart`, `source: reused`, is a part whose outputs came from a part-cache entry, and requires its `pn`, `key`, `key_document`, `entry`, `part-cache/<key>`, and the `measurements_sha256` of the build record the entry gave. A `ReceiptOutput`'s `producer` may name that entry, `part-cache/<key>`: every file a reused part's entry gave is an output, its STEP, GLB, features document, manufacturing STEP and build record, the files other than a made part's published STEP in its kernel's folder, listed after the other built parts' STEPs. Migration note: a reader of a 0.2.0 receipt finds no `parts`; no build wrote one outside its job directory, so none is kept.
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

/** Provisional: what a build was made from. An output whose producer is a result-cache entry needs reused_results with a load case in it, so a receipt that lost its list can't read as fresh. The object is closed (design-v8.7 §3 Build tree) */
@summary("BuildReceipt")
@id("${ID_PREFIX}store/receipt.schema.json")
@extension("x-version", "0.6.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{
          outputs: #{
            contains: #{
              properties: #{ producer: #{ pattern: "^result-cache/" } },
            },
          },
        },
      },
      then: #{
        required: #["reused_results"],
        properties: #{
          reused_results: #{
            minItems: 1,
            contains: #{ properties: #{ kind: #{ `const`: "fea" } } },
          },
        },
      },
    }
  ]
)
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

  /** Each planned output that holds bytes, in the plan's order, then the STEP of each other built part, a part not made, in its kernel's folder, then the features document of each built part in its kernel's folder, then each other file a reused part's entry gave, in its kernel's folder, then the assembly's scene STEP and GLB in the assemble stage's folder, at most 100,000 */
  @maxItems(100000)
  outputs: ReceiptOutput[];

  /** One row for each part the build built or reused, in part-number order, at most 5,000 */
  @maxItems(5000)
  parts: ReceiptPart[];

  /** One row for each sweep side, interference pair and load case whose output came from the result cache, in the order the build looked them up, at most 100,000; absent when the build reused none, and required, with a load case, when an output's producer is a result-cache entry. A release refuses a build that lists one */
  @maxItems(100000)
  reused_results?: ReceiptReusedResult[];
}

/** One result whose output came from a result-cache entry: its kind, key and whole key document, the entry, the payload the lookup verified and the build that ran it, so the key recomputes from the version's source after the entry is evicted. Its entry is in the folder of its kind, and its key document is of that kind. The object is closed */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "sweep" } } },
      then: #{
        properties: #{
          entry: #{ pattern: "^result-cache/sweep/" },
          key_document: #{ properties: #{ kind: #{ `const`: "sweep" } } },
        },
      },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "pair" } } },
      then: #{
        properties: #{
          entry: #{ pattern: "^result-cache/pair/" },
          key_document: #{ properties: #{ kind: #{ `const`: "pair" } } },
        },
      },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "fea" } } },
      then: #{
        properties: #{
          entry: #{ pattern: "^result-cache/fea/" },
          key_document: #{ properties: #{ kind: #{ `const`: "fea" } } },
        },
      },
    }
  ]
)
model ReceiptReusedResult {
  kind: ReceiptReusedKind;

  /** The sha256 of the RFC 8785 bytes of the key document's typed form, a sweep side's near left out */
  key: Provider.Protocol.Sha256;

  key_document: Store.ResultKey.ResultKeyDocument;

  /** The entry it came from, result-cache/<kind>/<key> */
  @pattern("^result-cache/(sweep|pair|fea)/[0-9a-f]{64}$")
  @maxLength(83)
  entry: string;

  /** The sha256 of the entry's payload, which the lookup verified */
  payload_sha256: Provider.Protocol.Sha256;

  reused_from: Process.CheckResult.CheckResultReusedFrom;
}

/** What a reused result is: one side of a joint's sweep, one interference pair or one load case */
union ReceiptReusedKind {
  "sweep",
  "pair",
  "fea",
}

/** One part a build built or reused: a ReceiptBuiltPart or a ReceiptReusedPart, told apart by its source (design-v8.7 §9 Part cache, Binding) */
@oneOf
union ReceiptPart {
  ReceiptBuiltPart,
  ReceiptReusedPart,
}

/** A part its kernel built in this build. For a part with a key, its key and its whole key document, so the key recomputes from the version's source and this row with no provider installed; a part with no key, or whose staged source changed while its kernel built it, names neither. The object is closed */
model ReceiptBuiltPart {
  pn: Project.Shared.ProjectPartNumber;

  /** built: its kernel built it in this build */
  source: "built";

  /** The part's key, the sha256 of the RFC 8785 bytes of its key document's typed form; absent for a part with no key */
  key?: Provider.Protocol.Sha256;

  /** The part's whole key document, present exactly when key is */
  key_document?: KeptPartKeyDocument;

  /** The sha256 of the part's build record, the measurements the build consumed */
  measurements_sha256?: Provider.Protocol.Sha256;
}

/** A part whose outputs came from a part-cache entry: its key, its whole key document, the entry and the sha256 of the build record the entry gave, so the key recomputes from the version's source and this row after the entry is evicted and with no provider installed. Each file the entry gave is an output whose producer is the entry. The object is closed */
model ReceiptReusedPart {
  pn: Project.Shared.ProjectPartNumber;

  /** reused: its outputs came from the part-cache entry this row names */
  source: "reused";

  /** The part's key, the sha256 of the RFC 8785 bytes of its key document's typed form */
  key: Provider.Protocol.Sha256;

  /** The part's whole key document */
  key_document: KeptPartKeyDocument;

  /** The part-cache entry the part's outputs came from, part-cache/<key> */
  @pattern("^part-cache/[0-9a-f]{64}$")
  entry: string;

  /** The sha256 of the part's build record, the entry's measurements, which the receipt lists among the outputs */
  measurements_sha256: Provider.Protocol.Sha256;

  /** The sha256 of the entry's process.json (store/part-cache-process), which the lookup verified: the measurements the part's process plugin's checks ran again over. Absent for a part no plugin serves, and from an entry that holds none */
  process_sha256?: Provider.Protocol.Sha256;
}

/** A part row's key document in a kept build's receipt: a benchhand.part-key/2 document, or the benchhand.part-key/1 document of a build made before store/part-key 0.4.0, told apart by schema. A receipt keeps either, so a kept build stays readable and its rows bind to the version's source; a part-cache entry holds only the /2 schema, so no lookup matches a /1 key */
@oneOf
union KeptPartKeyDocument {
  Store.PartKey.PartKeyDocument,
  Store.PartKey.PartKeyDocumentV1,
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

  /** The provider that wrote the file, such as kernel-build123d, benchhand for the core, part-cache/<key> for an output a reused part's part-cache entry gave, or result-cache/fea/<key> for the picture a reused load case's entry gave */
  @pattern("^([a-z][a-z0-9-]{0,63}|part-cache/[0-9a-f]{64}|result-cache/fea/[0-9a-f]{64})$")
  @maxLength(81)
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
    parts: #[#{ pn: "LMP-0001", source: "built" }],
  }
);

@@example(
  ReceiptBuiltPart,
  #{
    pn: "LMP-0003",
    source: "built",
    measurements_sha256: "2b4d6f8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c",
  }
);

@@example(
  ReceiptReusedPart,
  #{
    pn: "LMP-0004",
    source: "reused",
    key: "8e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f",
    key_document: #{
      schema: "benchhand.part-key/2",
      pn: "LMP-0004",
      request: #{
        pn: "LMP-0004",
        kernel: "cadquery",
        expectedSolids: 1,
        parameters: #{ cap_wall: 3.0 },
        outputs: #{ step: "part.step", glb: "part.glb", record: "build.json" },
      },
      files: #{
        `parts/LMP-0004/model.py`: "5b9f3c1d7e2a4b6c8d0e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c",
      },
      part: #{ material: "petg", process: "fdm", `model`: "model.py" },
      inputs: #{},
      outputs: #["glb", "step"],
      runtime_key: "00000000000000000000000000000000000000000000000000000000000000b2",
      processes: #{},
      benchhand_version: "0.9.0",
    },
    entry: "part-cache/8e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f",
    measurements_sha256: "3c5e7a9c1e3a5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e9a1c3e5a7c9e1a3c5e",
  }
);

@@example(
  ReceiptReusedResult,
  #{
    kind: "fea",
    key: "5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e",
    key_document: #{
      schema: "benchhand.fea-case-key/1",
      kind: "fea",
      pn: "SCL-0003",
      load_case: #{
        id: "tilt_left",
        fixed: #["pivot_bore"],
        forces: #[#{ feature: "head_mount", n: #[-5.0, 0.0, -10.0] }],
      },
      step_sha256: "4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a",
      features_sha256: "8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e2a4c6e8a0c2e4a6c8e0a2c4e6a8c0e",
      diagonal_mm: 212.5,
      mechanical: #{ e_mpa: 2000, nu: 0.35, strength_mpa: 40 },
      provider: #{
        name: "solver-calculix",
        runtime_key: "00000000000000000000000000000000000000000000000000000000000000d2",
        launch: "00000000000000000000000000000000000000000000000000000000000000e2",
      },
      tools_key: "00000000000000000000000000000000000000000000000000000000000000f2",
      images: false,
      benchhand_version: "0.10.0",
    },
    entry: "result-cache/fea/5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e9a1c3e5a7c9e1a3c5e7a9c1e3a5c7e",
    payload_sha256: "f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f3a5",
    reused_from: #{
      version: "0.9.1",
      version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      job: "01JFZ8Q4K3V7X2M9N5P6R8S0TA",
    },
  }
);
