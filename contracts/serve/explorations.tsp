// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The bodies of GET /api/explorations and GET /api/explorations/<EX> (proposal "Exploration history on the Design
// page", 2026-12-24; bead bhn-bn3w.9.29, M6.10c): the explorations of a saved version's tree, read from its
// explorations/EX-nnn-<slug>/ folders. The files are project/exploration's and project/exploration-round's; what
// this contract adds is what serve derives from them: each concept's total, whether it is incomplete, whether a
// round's fates are shown, and the first saved version that holds each file.

import "@typespec/json-schema";
import "../project/decision.tsp";
import "../project/exploration.tsp";
import "../project/exploration-round.tsp";
import "../project/shared.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/explorations/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `serve/explorations.schema.json` moves from 0.1.0 to 0.2.0, an additive change (review of bead `bhn-9wl3n`). The `first_version` of an exploration entry and of a round is now `ManifestSemver | null`: null when the history walk stopped at its 512-version cap, or could not read an older version, so an earlier version might hold the file, and the oldest version it did read would only be a guess. Before, the walk gave that guess as the exact origin. Migration note: nothing stored changes; a client that validates the body takes 0.2.0's schema and treats a null `first_version` as unknown, never as the saved version itself.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `serve/explorations.schema.json` (version `0.1.0`) is provisional and new (bead `bhn-bn3w.9.29`, M6.10c). Its root, `ServeExplorations`, is the body of `GET /api/explorations`: each exploration of a saved version's tree, by id, with its round count and `first_version`, the oldest saved version whose tree holds its `exploration.toml`. It also holds what `serve/exploration`, the body of `GET /api/explorations/<EX>`, shows of each round. A round gives `decision_status`, the status its decision reads as, `proposed` unless the user's approval counts, and `fate_shown`, true exactly when that status is `accepted` or `rejected`: a concept's `fate` is its status in the round file when `fate_shown`, else null, so a fate the user hasn't approved is never shown, and `chosen` only when `decision_status` is `accepted`: under a rejected decision a chosen concept's `fate` is null, a recommendation the user turned down, while `round` keeps the round file's status. Each concept gives its `total`, derived from its scores, never stored, and `incomplete`, true when a criterion has no score, so the total is null and never counts the gap as 0. A sketch is its path in the tree and its URL on the bounded file route, `/api/files/<V>/<path>`, or null when the file route serves no such file, a link or a hidden name among them. Migration note: none, the contract is new.
        """,
    }
  ]
)
namespace Serve.Explorations;

/** Provisional: the body of GET /api/explorations, the explorations of a saved version's tree, by id. A folder whose name isn't EX-nnn or EX-nnn-<slug> is no exploration of it. The object is closed */
@summary("ServeExplorations")
@id("https://benchhand.dev/contracts/serve/explorations.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/explorations")
model ServeExplorations {
  /** The saved version whose tree the explorations were read from */
  version: Store.Manifest.ManifestSemver;

  /** Each exploration, by id, at most 1,000 */
  @maxItems(1000)
  explorations: ServeExplorationEntry[];
}

/** An exploration: its folder in the tree, its exploration.toml, its round count and the first saved version that holds it */
model ServeExplorationEntry {
  id: global.Project.Exploration.ProjectExplorationId;

  /** The folder in the version's tree, explorations/ and its name */
  @maxLength(300)
  @pattern("^explorations/EX-[0-9]{3}(-[a-z0-9][a-z0-9-]*)?$")
  path: string;

  file: global.Project.Exploration.ExplorationFile;

  /** The number of its round files */
  @minValue(0)
  @maxValue(99)
  rounds: int32;

  /** The oldest saved version, up to this one, whose tree holds the exploration.toml at path; null when the history walk could not see every older version, so the oldest is unknown */
  first_version: Store.Manifest.ManifestSemver | null;
}

/** One round: its round file, the status its decision reads as, whether its fates are shown, and each concept with what serve derives from it. No concept's fate is chosen unless decision_status is accepted */
@extension(
  "if",
  #{ properties: #{ decision_status: #{ `const`: "accepted" } } }
)
@extension(
  "else",
  #{
    properties: #{
      concepts: #{
        items: #{ properties: #{ fate: #{ not: #{ `const`: "chosen" } } } },
      },
    },
  }
)
model ServeRound {
  /** The round file's path in the version's tree */
  @maxLength(320)
  path: string;

  round: global.Project.ExplorationRound.RoundFile;

  /** The status the round's decision reads as in this version, proposed unless the user's approval of it counts; null when the round names no decision or the version holds none of that id */
  decision_status: global.Project.Decision.ProjectDecisionStatus | null;

  /** True exactly when decision_status is accepted or rejected: only then is a concept's fate shown */
  fate_shown: boolean;

  /** Each concept, in the round file's order */
  @maxItems(12)
  concepts: ServeConcept[];

  /** The oldest saved version, up to this one, whose tree holds the round file; null when the history walk could not see every older version, so the oldest is unknown */
  first_version: Store.Manifest.ManifestSemver | null;
}

/** One concept as serve shows it */
model ServeConcept {
  id: global.Project.Shared.ProjectEntityId;

  /** The concept's status in the round file when the round's fate_shown, else null; chosen only when the round's decision_status is accepted, and null for a chosen concept under any other, since a rejected choice is a recommendation, never a choice */
  fate: global.Project.ExplorationRound.ProjectConceptStatus | null;

  total: ServeConceptTotal;

  /** True when the round has criteria and one of them has no score of the concept, so total.percent is null */
  incomplete: boolean;

  /** The concept's sketch, or null when it names none or the file route serves no file at its path, such as a link */
  sketch: ServeSketch | null;
}

/** A concept's weighted total, as a percentage, or null when it is incomplete or the round has no criteria: scored of the round's of criteria have a score. Derived, never stored */
model ServeConceptTotal {
  @minValue(0)
  @maxValue(100)
  percent: float64 | null;

  @minValue(0)
  @maxValue(12)
  scored: int32;

  @minValue(0)
  @maxValue(12)
  of: int32;
}

/** A sketch: its path in the version's tree and its URL on the bounded file route */
model ServeSketch {
  /** The sketch's path in the version's tree */
  @maxLength(400)
  path: string;

  /** /api/files/<V>/<path>, each segment percent-encoded */
  @maxLength(1600)
  @pattern("^/api/files/")
  url: string;
}

@@example(
  ServeExplorations,
  #{
    version: "0.2.0",
    explorations: #[
      #{
        id: "EX-001",
        path: "explorations/EX-001-harness-anchor",
        file: #{ id: "EX-001", title: "Harness anchor", scale: 5 },
        rounds: 1,
        first_version: "0.1.0",
      }
    ],
  }
);
