// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A part-cache entry, <C>/part-cache/<key>/entry.json (design-v8.7 §9 Part cache; M3.9a, bead bhn-ni4ib.39): the
// kernel results of one made part, stored once its outputs were verified in a job directory. A later build reuses
// them only when the entry's key document equals the one it computes and every output and measurements.json in the
// entry's folder still hashes to its recorded sha256 and size. It holds kernel results, never check results.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../jobs/job.tsp";
import "../project/shared.tsp";
import "../provider/protocol.tsp";
import "./manifest.tsp";
import "./part-key.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/part-cache-entry/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `store/part-cache-entry.schema.json` moves from 0.3.0 to 0.4.0, a breaking change, announced by the minor version while the contract is 0.x (result cache design §2 and §8, slice 4; bead `bhn-cxy7r`). It drops `analyses`, and its `key_document` is a `benchhand.part-key/2` document (`store/part-key` 0.4.0): a part's solves are cached per load case in the result cache (`store/result-cache-entry`), never in its part-cache entry. Migration note: an entry stored before this, with a `benchhand.part-key/1` key document, is damaged to a lookup and evicted; its part builds again once.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `store/part-cache-entry.schema.json` 0.3.0 adds `process_sha256` (design-v8.7 §9 Part cache, Binding; bead `bhn-lykus`): the sha256 of the entry's `process.json` (`store/part-cache-process`), the measurements the build that stored it ran for the part's process plugin. A lookup verifies the file with the entry's other files, and a build that reuses the part runs the plugin's checks again over them. Migration note: none: an entry that 0.2.0 accepted still validates, and it has no process measurements, so a reused part's checks that need one read unknown.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/part-cache-entry.schema.json` 0.2.0 adds `analyses` (design-v8.7 §6 Cache, §9 Part cache; M3.17, bead `bhn-ni4ib.18`): the solver report (`solver/analysis`) of each load case of a part whose key document holds the solver's environment key, in the part's load-case order, stored with its kernel results once every case has run. A reused part takes its solves from them and starts no solver. Migration note: none: an entry that 0.1.0 accepted still validates, and it has no analyses, so a part with load cases misses on it.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/part-cache-entry.schema.json` (version `0.1.0`) is provisional and new. Its root, `PartCacheEntry`, is `entry.json` of a part-cache entry, `<C>/part-cache/<key>/` (design-v8.7 §9 Part cache; M3.9a, bead `bhn-ni4ib.39`). It holds `format` (`benchhand.part-cache-entry/1`), the `key` and its whole `key_document` (`store/part-key`), the part number, each output as a `PartCacheOutput` (`role`, a `store/part-key` `OutputRole` such as `step` or `print/LMP-0004.3mf`, its `path`, a flat file name below the entry's `outputs/`, `sha256` and `size`), the `measurements_sha256` of the entry's `measurements.json`, `reusable`, the kernel's `readback` (`valid`, `solids_match`), the kernel's `findings`, `made_by` (the version commit and the job that stored it) and `at`, when it was stored. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.PartCacheEntry;

/** Provisional: one part-cache entry. Its outputs and measurements.json are files of the entry's folder, each with the sha256 and size it had when it was stored; key is the sha256 of the RFC 8785 bytes of key_document's typed form (store/part-key), and the outputs are exactly the roles key_document.outputs lists, each once. A reader goes by format first. The object is closed (design-v8.7 §9 Part cache) */
@summary("PartCacheEntry")
@id("${ID_PREFIX}store/part-cache-entry.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
model PartCacheEntry {
  format: "benchhand.part-cache-entry/1";
  key: Provider.Protocol.Sha256;
  key_document: Store.PartKey.PartKeyDocument;
  pn: Project.Shared.ProjectPartNumber;

  /** Each kernel output of the part, in the order it was stored */
  @minItems(1)
  @maxItems(32)
  outputs: PartCacheOutput[];

  /** The sha256 of the entry's measurements.json: the part's measurements and features */
  measurements_sha256: Provider.Protocol.Sha256;

  /** False once two stores of this key disagreed: a build then builds the part */
  reusable: boolean;

  readback: PartCacheReadback;

  /** The kernel's findings on the part when it was built */
  @maxItems(256)
  findings: Common.Finding.Finding[];

  made_by: PartCacheMadeBy;

  /** When the entry was stored */
  at: Jobs.Job.UtcTimestamp;

  /** The sha256 of the entry's process.json (store/part-cache-process): the measurements the build that stored it ran for the part's process plugin over its outputs. Absent for a part no plugin served, and from an entry stored before 0.3.0 */
  process_sha256?: Provider.Protocol.Sha256;
}

/** One output of an entry: the role the kernel listed it under, its file name in the entry's folder, and the sha256 and size of its bytes. The object is closed */
model PartCacheOutput {
  /** The role its key document lists it under: a kernel role or a path in the build tree, such as print/LMP-0004.3mf */
  role: Store.PartKey.OutputRole;

  /** A file name below outputs/ in the entry's folder: no separator, never . or .. */
  @pattern("^outputs/[A-Za-z0-9][A-Za-z0-9._-]*$")
  @maxLength(136)
  path: string;

  sha256: Provider.Protocol.Sha256;

  /** The file's size in bytes, 1 or more: the kernel's outputs are never empty */
  @minValue(1)
  @maxValue(9007199254740991)
  size: integer;
}

/** The kernel's read-back of the part: whether its STEP read back valid, and with the solids its request declared. The object is closed */
model PartCacheReadback {
  valid: boolean;
  solids_match: boolean;
}

/** The build that stored the entry: the version commit its job materialised and the job's id. The object is closed */
model PartCacheMadeBy {
  version_commit: Store.Manifest.CommitId;
  job: Jobs.Job.JobId;
}

@@example(
  PartCacheEntry,
  #{
    format: "benchhand.part-cache-entry/1",
    key: "00000000000000000000000000000000000000000000000000000000000000a1",
    key_document: #{
      schema: "benchhand.part-key/2",
      pn: "LMP-0004",
      request: #{ pn: "LMP-0004", kernel: "cadquery", expectedSolids: 1 },
      files: #{
        `parts/LMP-0004/model.py`: "5b9f3c1d7e2a4b6c8d0e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c",
      },
      part: #{ material: "petg", process: "fdm", `model`: "model.py" },
      inputs: #{},
      outputs: #["glb", "step"],
      runtime_key: "00000000000000000000000000000000000000000000000000000000000000b2",
      processes: #{ fdm: "0.1.0" },
      benchhand_version: "0.9.0",
    },
    pn: "LMP-0004",
    outputs: #[
      #{
        role: "step",
        path: "outputs/part.step",
        sha256: "1a3c5e7f9b2d4f6a8c0e1b3d5f7a9c2e4f6b8d0a1c3e5f7b9d2a4c6e8f0b1d3e",
        size: 48211,
      },
      #{
        role: "glb",
        path: "outputs/part.glb",
        sha256: "5d7f9b1e3a5c7e9f1b3d5a7c9e1f3b5d7a9c1e3f5b7d9a1c3e5f7b9d1a3c5e7f",
        size: 20480,
      }
    ],
    measurements_sha256: "3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f3a5b7c9d1e3f5a7b9c1d3e5f",
    reusable: true,
    readback: #{ valid: true, solids_match: true },
    findings: #[],
    made_by: #{
      version_commit: "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
      job: "01JFZ8Q4K3V7X2M9N5P6R8S0TA",
    },
    at: "2026-12-24T10:00:00Z",
  }
);
