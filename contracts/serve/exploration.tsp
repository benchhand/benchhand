// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/explorations/<EX> (proposal "Exploration history on the Design page", 2026-12-24; bead
// bhn-bn3w.9.29, M6.10c): one exploration of a saved version's tree and each of its rounds, as serve/explorations
// shows them, never a copy.

import "@typespec/json-schema";
import "./explorations.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/exploration/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `serve/exploration.schema.json` moves from 0.1.0 to 0.2.0, an additive change (review of bead `bhn-9wl3n`). The `ServeExplorationEntry` and `ServeRound` it holds, from `serve/explorations` 0.2.0, give a `first_version` that is `ManifestSemver | null`: null when the history walk could not see every older version. Migration note: nothing stored changes; a client that validates the body takes 0.2.0's schema and treats a null `first_version` as unknown.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `serve/exploration.schema.json` (version `0.1.0`) is provisional and new (bead `bhn-bn3w.9.29`, M6.10c). Its root, `ServeExploration`, is the body of `GET /api/explorations/<EX>`: one exploration of a saved version's tree, as `serve/explorations` gives its entry, and each of its rounds by number, as `serve/explorations`' `ServeRound`. Migration note: none, the contract is new.
        """,
    }
  ]
)
namespace Serve.Exploration;

/** Provisional: the body of GET /api/explorations/<EX>, one exploration of a saved version's tree and each of its rounds, by number. An id the version holds no exploration of is serve/error's 404. The object is closed */
@summary("ServeExploration")
@id("https://benchhand.dev/contracts/serve/exploration.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/explorations/<EX>")
model ServeExploration {
  /** The saved version whose tree the exploration was read from */
  version: Store.Manifest.ManifestSemver;

  exploration: Serve.Explorations.ServeExplorationEntry;

  /** Each round, by number, at most 99 */
  @maxItems(99)
  rounds: Serve.Explorations.ServeRound[];
}

@@example(
  ServeExploration,
  #{
    version: "0.2.0",
    exploration: #{
      id: "EX-001",
      path: "explorations/EX-001-harness-anchor",
      file: #{ id: "EX-001", title: "Harness anchor", scale: 5 },
      rounds: 1,
      first_version: "0.1.0",
    },
    rounds: #[
      #{
        path: "explorations/EX-001-harness-anchor/round-01.toml",
        round: #{
          round: 1,
          title: "First ideas",
          date: "2026-12-24",
          decision: "DR-001",
          criteria: #[#{ id: "stiffness", label: "Stiffness", weight: 2 }],
          concepts: #[
            #{
              id: "clamp",
              label: "Clamp",
              scores: #{ stiffness: 4 },
              status: "chosen",
              reason: "Stiffest",
            }
          ],
        },
        decision_status: "proposed",
        fate_shown: false,
        concepts: #[
          #{
            id: "clamp",
            fate: null,
            total: #{ percent: 80.0, scored: 1, of: 1 },
            incomplete: false,
            sketch: null,
          }
        ],
        first_version: "0.2.0",
      }
    ],
  }
);
