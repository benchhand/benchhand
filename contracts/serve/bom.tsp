// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/bom (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the BOM roll-up of a version's kept build,
// the rows of its report/bom.csv. A row is report/report's, never a copy.

import "@typespec/json-schema";
import "../report/report.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/bom/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/bom.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeBom`, is the body of `GET /api/bom`: `version`, `build_commit`, the kept build whose `report/bom.csv` was read, and `rows`, one `report/report` `ReportBomRow` per part number that ships, at most 10,000. A version with no kept build is `serve/error`'s 404. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Bom;

/** Provisional: the body of GET /api/bom, from the report/bom.csv of the version's kept build (design-v8.8-m6 §M6.1; design-v8.7 §10, C-30). One row per part number that ships, by part number. A version with no kept build is serve/error's 404 with serve.not_built. The object is closed */
@summary("ServeBom")
@id("https://benchhand.dev/contracts/serve/bom.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/bom")
model ServeBom {
  version: Store.Manifest.ManifestSemver;

  /** The kept build whose report/bom.csv was read */
  build_commit: Store.Manifest.CommitId;

  /** One row per part number that ships, ordered by part number, at most 10,000 */
  @maxItems(10000)
  rows: Report.Build.ReportBomRow[];
}

@@example(
  ServeBom,
  #{
    version: "0.2.0",
    build_commit: "5555555555555555555555555555555555555555",
    rows: #[
      #{
        pn: "LMP-0004",
        revision: "B",
        title: "Lamp head housing",
        quantity: 1,
        supply: "make",
        sourcing: "made",
      },
      #{
        pn: "LMP-0009",
        revision: "A",
        title: "M3 x 8 screw",
        quantity: 4,
        supply: "buy",
        designation: "ISO 4762 M3 x 8",
        order_identity: "ISO 4762 M3 x 8",
        sourcing: "orderable",
      }
    ],
  }
);
