// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A part-cache entry's process.json (design-v8.7 §9 Part cache, Binding; bead bhn-lykus): the measurements the build
// that stored the entry ran for the part's process plugin, over the part's verified outputs. They are kernel results,
// never check results: a build that reuses the part runs the plugin's checks again over them. The entry records the
// file's sha256 as process_sha256, and a lookup verifies it with the entry's other files.

import "@typespec/json-schema";
import "../project/shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/part-cache-process/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/part-cache-process.schema.json` (version `0.1.0`) is provisional and new. Its root, `PartCacheProcess`, is `process.json` of a part-cache entry, `<C>/part-cache/<key>/` (design-v8.7 §9 Part cache, Binding; bead `bhn-lykus`): the measurements the build that stored the entry ran for the part's process plugin. It holds `format` (`benchhand.part-cache-process/1`), the part number, the plugin's id and at most 16 `PartCacheMeasurement`s: each the plugin's measurement `key`, the `request` the build sent for it with no path, and its `value`, the part's one entry of the kernel's passing reply. A build that reuses the part runs the plugin's checks over them. The entry's `process_sha256` names the file's sha256. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.PartCacheProcess;

/** Provisional: process.json of a part-cache entry, the measurements the build that stored it ran for the part's process plugin over its verified outputs. A build that reuses the part runs the plugin's checks again over them, and credits one only for the request it asks now. The object is closed */
@summary("PartCacheProcess")
@id("https://benchhand.dev/contracts/store/part-cache-process.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model PartCacheProcess {
  format: "benchhand.part-cache-process/1";
  pn: Project.Shared.ProjectPartNumber;

  /** The id of the process plugin that asked for the measurements */
  @minLength(1)
  @maxLength(64)
  plugin: string;

  /** Each measurement the kernel gave the plugin, in the order the plugin asked for them */
  @maxItems(16)
  measurements: PartCacheMeasurement[];
}

/** One measurement: the plugin's key for it, the request the build sent for it with no path, and the part's one entry of the kernel's passing reply, or, for the print pair, its readback with the sha256 of each file kept. The object is closed */
model PartCacheMeasurement {
  @minLength(1)
  @maxLength(64)
  key: string;

  /** The request as the build sent it, with no path: its operation and arguments, and the part's density for mass_props */
  @maxProperties(8)
  request: Record<unknown>;

  /** What the kernel measured of the part */
  @maxProperties(64)
  value: Record<unknown>;
}

@@example(
  PartCacheProcess,
  #{
    format: "benchhand.part-cache-process/1",
    pn: "LMP-0004",
    plugin: "fdm",
    measurements: #[
      #{
        key: "bounds",
        request: #{ operation: "inspect", arguments: #{} },
        value: #{
          pn: "LMP-0004",
          valid: true,
          solids: 1,
          faces: 6,
          bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[40.0, 30.0, 20.0] },
        },
      }
    ],
  }
);
