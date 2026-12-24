// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/decisions (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the decision records of a saved
// version's tree, each its front matter and its Markdown body. The front matter is project/decision's, never a
// copy.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../project/decision.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/decisions/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/decisions.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeDecisions`, is the body of `GET /api/decisions`: `version`, the saved version whose tree was read, and `decisions`, one `ServeDecision` per file under `decisions/` by id, at most 10,000, each its `path`, its front matter as `project/decision`'s `DecisionFile`, with its status and approval, and `body`, the Markdown below the front matter. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Decisions;

/** Provisional: the body of GET /api/decisions, from decisions/DR-nnn-<slug>.md of a saved version's tree (design-v8.8-m6 §M6.1). Each decision is its front matter, with the status and approval as the file states them, and its body. An approval in the file is the record's claim: whether it is valid is the record's checks', and this body doesn't decide it. The object is closed */
@summary("ServeDecisions")
@id("https://benchhand.dev/contracts/serve/decisions.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/decisions")
model ServeDecisions {
  /** The saved version whose tree the decisions were read from */
  version: Store.Manifest.ManifestSemver;

  /** One entry per decision file, ordered by id, at most 10,000 */
  @maxItems(10000)
  decisions: ServeDecision[];
}

/** One decision record: its file, its front matter and its Markdown body */
model ServeDecision {
  /** The file, relative to the project folder, such as decisions/DR-001-hinge.md */
  path: Common.Finding.ProjectPath;

  decision: global.Project.Decision.DecisionFile;

  /** The Markdown below the front matter, at most 1 MiB of text */
  @maxLength(1048576)
  body: string;
}

@@example(
  ServeDecisions,
  #{
    version: "0.2.0",
    decisions: #[
      #{
        path: "decisions/DR-001-hinge.md",
        decision: #{
          id: "DR-001",
          title: "A printed living hinge for the head",
          status: "proposed",
          date: "2026-12-22",
          affects: #["LMP-0004"],
        },
        body: "## Options\n\n- A printed living hinge\n- A bought pin hinge\n",
      }
    ],
  }
);
@@example(ServeDecisions, #{ version: "0.1.0", decisions: #[] });
