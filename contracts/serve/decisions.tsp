// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/decisions (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the decision records of a saved
// version's tree, each its front matter, its Markdown body, and the status it reads as, which the server decides
// (O18). The front matter is project/decision's, never a copy.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../project/decision.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}serve/decisions/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `serve/decisions.schema.json` 0.3.0 follows `project/decision` 0.5.0: a `ServeDecision`'s `decision`, that contract's closed `DecisionFile`, may now hold `review`, the table of a reviewer's verdict: the saved `version` it reviewed, the `version_commit` that version's tag named, and the `reviewer`, `mechanical` or `manufacturing` (bead `bhn-khv8h`). Every body that validated before still validates, but a strict reader of 0.2.0 refuses a body whose decision holds `review`, so on this 0.x contract the minor version goes up. Migration note: a consumer that validates the body against 0.2.0's closed `DecisionFile` takes 0.3.0's schema, or ignores `review`, before it reads a project whose critique recorded a verdict.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `serve/decisions.schema.json` 0.2.0 adds two required fields to each `ServeDecision`: `status`, the status the decision reads as, which is the file's `accepted` or `rejected` only while its `[approval]` names the file's digest and status, and otherwise `proposed` (O18; design-v8.7 §5 Decisions; bead `bhn-bn3w.9.7`), and `approval`, `ServeApprovalState`: `valid`, `missing`, `stale`, or `none` for a file that states `proposed`. The schema refuses an `accepted` or `rejected` `status` without a `valid` approval. The companion shows these, never the file's own `status`, so a hand edit or a stale approval never reads as accepted. A body without them is refused, so on this 0.x contract the minor version goes up. Migration note: none, because the route derives both from the file it reads.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `serve/decisions.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeDecisions`, is the body of `GET /api/decisions`: `version`, the saved version whose tree was read, and `decisions`, one `ServeDecision` per file under `decisions/` by id, at most 10,000, each its `path`, its front matter as `project/decision`'s `DecisionFile`, with its status and approval, and `body`, the Markdown below the front matter. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Decisions;

/** Provisional: the body of GET /api/decisions, from decisions/DR-nnn-<slug>.md of a saved version's tree (design-v8.8-m6 §M6.1). Each decision is its front matter, with the status and approval as the file states them, its body, and the status it reads as with whether its approval holds, as the record's reader decides them (O18). The object is closed */
@summary("ServeDecisions")
@id("${ID_PREFIX}serve/decisions.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/decisions")
model ServeDecisions {
  /** The saved version whose tree the decisions were read from */
  version: Store.Manifest.ManifestSemver;

  /** One entry per decision file, ordered by id, at most 10,000 */
  @maxItems(10000)
  decisions: ServeDecision[];
}

/** One decision record: its file, its front matter, its Markdown body, and the status it reads as. accepted or rejected only with a valid approval */
@extension("if", #{ properties: #{ approval: #{ `const`: "valid" } } })
@extension(
  "then",
  #{ properties: #{ status: #{ `enum`: #["accepted", "rejected"] } } }
)
@extension("else", #{ properties: #{ status: #{ `const`: "proposed" } } })
model ServeDecision {
  /** The file, relative to the project folder, such as decisions/DR-001-hinge.md */
  path: Common.Finding.ProjectPath;

  decision: global.Project.Decision.DecisionFile;

  /** The Markdown below the front matter, at most 1 MiB of text */
  @maxLength(1048576)
  body: string;

  /** The status the decision reads as (O18): the file's accepted or rejected only while its approval names the file's digest and status, otherwise proposed. A file's own status never gives it */
  status: global.Project.Decision.ProjectDecisionStatus;

  approval: ServeApprovalState;
}

/** Whether a decision's approval holds: valid, it names the file's digest and status; missing, the file states accepted or rejected with no approval its contract accepts (decision.approval_missing); stale, the approval names another digest or status (decision.approval_stale); none, the file states proposed, so no approval is read */
union ServeApprovalState {
  "valid",
  "missing",
  "stale",
  "none",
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
        status: "proposed",
        approval: "none",
      },
      #{
        path: "decisions/DR-002-base.md",
        decision: #{
          id: "DR-002",
          title: "A weighted round base",
          status: "accepted",
          date: "2026-12-20",
          approval: #{
            by: "owner",
            channel: "chat",
            quote: "Yes, the round base",
            at: "2026-12-20T10:00:00Z",
            status: "accepted",
            decision_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          },
        },
        body: "The base is round and weighted.\n",
        status: "proposed",
        approval: "stale",
      }
    ],
  }
);
@@example(ServeDecisions, #{ version: "0.1.0", decisions: #[] });
