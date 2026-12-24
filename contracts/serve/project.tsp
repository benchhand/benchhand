// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/project (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the project open's read-only read
// and the product identity of benchhand.toml [project]. The identity is report/report's, never a copy.

import "@typespec/json-schema";
import "../report/report.tsp";
import "../server/project-open.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/project/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/project.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeProject`, is the body of `GET /api/project`: `project_id`, the ULID of `benchhand.toml`, `root`, the project's folder, `units`, and `identity`, the product identity of `[project]` as `report/report`'s `ReportIdentity` holds it, with a blank or absent field left out. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Project;

/** Provisional: the body of GET /api/project, from a read-only open of the project that takes no lock (design-v8.8-m6 §M6.1). identity is the product identity of benchhand.toml [project]: a field it leaves out, or holds blank, is unknown and absent here, never a placeholder. The object is closed */
@summary("ServeProject")
@id("https://benchhand.dev/contracts/serve/project.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/project")
model ServeProject {
  /** The project id from benchhand.toml, a ULID */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  project_id: string;

  /** The project's folder, resolved */
  root: Server.ProjectOpen.project_folder;

  /** The length unit of parameters and placements; v1 takes mm only */
  units: "mm";

  identity: Report.Build.ReportIdentity;
}

@@example(
  ServeProject,
  #{
    project_id: "01KDFZ8Q3M6V0R5T2N7XWJ4C9B",
    root: "/home/dev/lamp-fdm",
    units: "mm",
    identity: #{ title: "Desk lamp", maker: "Sjors Robroek" },
  }
);
@@example(
  ServeProject,
  #{
    project_id: "01KDFZ8Q3M6V0R5T2N7XWJ4C9B",
    root: "/home/dev/lamp-fdm",
    units: "mm",
    identity: #{},
  }
);
