// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/flow (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the project's stages and transitions, its
// current stage, and each condition out of it as flow.guide evaluates it (M3.8). The stages and transitions are
// project/flow's and the conditions flow/guide's, never a copy.

import "@typespec/json-schema";
import "../flow/guide.tsp";
import "../project/flow.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/flow/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `serve/flow.schema.json` 0.2.0 takes `project/flow` 0.2.0's stages, so each stage of `stages` carries its required `phase`, the `FlowStagePhase` the companion's band shows it under (design-v8.8-m6 §M6.2, O31 (b); bead `bhn-bn3w.9.7`). A body whose stage has no phase is refused, so on this 0.x contract the minor version goes up. Migration note: none, because the route fills `phase` from the flow in force.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `serve/flow.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeFlow`, is the body of `GET /api/flow`: `current`, the project's current stage, `stages` and `transitions`, the flow's as `project/flow` types them (the project's `flow.toml`, or the shipped flow where it has no `[[stages]]`), and `conditions`, each condition of each transition out of the current stage as `flow.guide` evaluated it, `flow/guide`'s `GuideCondition`, with its message, its `next` and its result. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Flow;

/** Provisional: the body of GET /api/flow (design-v8.8-m6 §M6.1). stages and transitions are the flow in force, the project's flow.toml or the shipped flow where it has no [[stages]], in flow order; current is the project's current stage; conditions are the conditions out of current as flow.guide evaluated them in this read. A condition whose result is fail or unknown is unmet, and unknown is never shown as met. The object is closed */
@summary("ServeFlow")
@id("https://benchhand.dev/contracts/serve/flow.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/flow")
model ServeFlow {
  /** The project's current stage, one of stages */
  current: global.Project.Flow.FlowName;

  /** The stages in flow order, at most 256 */
  @minItems(1)
  @maxItems(256)
  stages: global.Project.Flow.FlowFileStage[];

  /** The transitions between stages, at most 1,024 */
  @maxItems(1024)
  transitions: global.Project.Flow.FlowFileTransition[];

  /** Each condition of each transition out of current, as flow.guide evaluated it, at most 1,024 */
  @maxItems(1024)
  conditions: global.Flow.Guide.GuideCondition[];
}

@@example(
  ServeFlow,
  #{
    current: "concept",
    stages: #[
      #{
        id: "concept",
        title: "Concept",
        phase: global.Project.Flow.FlowStagePhase.design,
        guides: #{ lead: "guides/concept.md" },
        outputs: #[],
      },
      #{
        id: "develop",
        title: "Develop and verify",
        phase: global.Project.Flow.FlowStagePhase.develop,
        guides: #{ lead: "guides/develop.md" },
        outputs: #["parts/*/part.toml"],
      }
    ],
    transitions: #[
      #{
        from: "concept",
        to: "develop",
        when: #[
          #{
            cel: "record.decisions.exists(d, d.status == 'accepted')",
            message: "No design decision is accepted yet",
            next: "Accept a decision with decision.approve",
          }
        ],
      }
    ],
    conditions: #[
      #{
        to: "develop",
        pointer: "/transitions/0/when/0",
        cel: "record.decisions.exists(d, d.status == 'accepted')",
        message: "No design decision is accepted yet",
        next: "Accept a decision with decision.approve",
        result: "fail",
      }
    ],
  }
);
