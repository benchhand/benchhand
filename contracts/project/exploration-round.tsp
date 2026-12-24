// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// explorations/EX-nnn-<slug>/round-NN.toml: one round of an exploration, a pass of brainstorming (proposal
// "Exploration history on the Design page", 2026-12-24, §1; bead bhn-bn3w.9.27, M6.10a). What the round names in
// other files, its numbering, its date order, a score above the exploration's scale and its sketches' bytes are the
// save checks' (schema and references), not this contract's: it can't see another file.

import "@typespec/json-schema";
import "./shared.tsp";
import "./decision.tsp";
import "./requirements.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/exploration-round/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `project/exploration-round.schema.json` (version `0.1.0`) is provisional and new. Its root, `RoundFile`, is `explorations/EX-nnn-<slug>/round-NN.toml`, one round of an exploration (bead `bhn-bn3w.9.27`, M6.10a). `round` (1 to 99), `title`, `date` (`YYYY-MM-DD`) and `concepts` (1 to 12) are required; `stage`, `decision`, `summary` and `criteria` (at most 12, each an `id`, `label`, `weight` from 1 to 100 and an optional `requirement`) are optional. A concept has a stable `id`, a `label`, an optional `summary`, `sketch` (`sketches/<name>.png`, `.jpg`, `.jpeg` or `.webp`), `from` and `scores` (criterion id to an integer from 0 to 10), a `status` (`open`, `carried`, `dropped`, `merged` or `chosen`), a `reason`, which `dropped` and `merged` require, and `into`, which `merged` requires and every other status refuses. Every object is closed. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.ExplorationRound;

/** Provisional: explorations/EX-nnn-<slug>/round-NN.toml, one pass of brainstorming: the concepts on the table, optionally scored against named criteria, each ending the round with a fate. The object is closed */
@summary("RoundFile")
@id("https://benchhand.dev/contracts/project/exploration-round.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model RoundFile {
  /** The round's number, which equals the NN of the file name */
  @minValue(1)
  @maxValue(99)
  round: int32;

  /** One line, at most 120 characters */
  @extension("not", #{ pattern: "[\\n\\r]" })
  @maxLength(120)
  title: Project.Decision.ProjectNonblankText;

  /** The day the round was held, YYYY-MM-DD; never before the previous round's */
  @pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
  date: string;

  /** The flow stage it ran in, such as concept */
  stage?: Project.Shared.ProjectEntityId;

  /** The decision this round fed */
  decision?: Project.Decision.ProjectDecisionId;

  /** What the round set out to do and what it found, in prose, at most 2000 characters */
  @maxLength(2000)
  summary?: Project.Decision.ProjectNonblankText;

  /** The criteria the round scores against, at most 12 */
  @maxItems(12)
  criteria?: ProjectRoundCriterion[];

  /** The concepts on the table, in the order they were proposed, 1 to 12 */
  @minItems(1)
  @maxItems(12)
  concepts: ProjectRoundConcept[];
}

/** A named criterion the round scores against, with its weight */
model ProjectRoundCriterion {
  id: Project.Shared.ProjectEntityId;

  /** At most 120 characters */
  @maxLength(120)
  label: Project.Decision.ProjectNonblankText;

  /** 1 to 100 */
  @minValue(1)
  @maxValue(100)
  weight: int32;

  /** The requirement the criterion stands for, if any */
  requirement?: Project.Requirements.ProjectRequirementId;
}

/** One concept as this round left it. dropped needs a reason, merged needs into and a reason, and no other status takes into */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "dropped" } } },
      then: #{ required: #["reason"] },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "merged" } } },
      then: #{ required: #["into", "reason"] },
    },
    #{
      `if`: #{ not: #{ properties: #{ status: #{ `const`: "merged" } } } },
      then: #{ not: #{ required: #["into"] } },
    }
  ]
)
model ProjectRoundConcept {
  /** Stable for the whole exploration: the same id in a later round is the same concept */
  id: Project.Shared.ProjectEntityId;

  /** At most 60 characters */
  @maxLength(60)
  label: Project.Decision.ProjectNonblankText;

  /** At most 1000 characters */
  @maxLength(1000)
  summary?: Project.Decision.ProjectNonblankText;

  /** Relative to the exploration folder, under sketches/: a PNG, JPEG or WebP image */
  @pattern("^sketches/[a-z0-9][a-z0-9_-]*\\.(png|jpg|jpeg|webp)$")
  sketch?: string;

  /** Earlier concepts this one grows out of, from this or an earlier round, at most 12 */
  @uniqueItems
  @maxItems(12)
  from?: Project.Shared.ProjectEntityId[];

  /** Criterion id to a score from 0 to the exploration's scale: a judgment, never a measurement */
  @extension("propertyNames", Project.Shared.ProjectEntityId)
  @extension("maxProperties", 12)
  scores?: Record<ProjectRoundScore>;

  status: ProjectConceptStatus;

  /** Why it was dropped, merged, carried or chosen, at most 500 characters */
  @maxLength(500)
  reason?: Project.Decision.ProjectNonblankText;

  /** merged: the concept it went into, in this round or the next */
  into?: Project.Shared.ProjectEntityId;
}

/** A score, an integer from 0 to 10; the exploration's scale may set a lower top */
@minValue(0)
@maxValue(10)
scalar ProjectRoundScore extends int32;

/** How the round left a concept: open, carried to the next round, dropped, merged into another, or chosen by the round's decision */
union ProjectConceptStatus {
  "open",
  "carried",
  "dropped",
  "merged",
  "chosen",
}

@@example(
  RoundFile,
  #{
    round: 1,
    title: "First sketches",
    date: "2026-12-20",
    stage: "concept",
    criteria: #[#{ id: "stiffness", label: "Stiffness", weight: 3 }],
    concepts: #[
      #{
        id: "shaft-root",
        label: "Shaft-root anchor",
        scores: #{ stiffness: 4 },
        status: "carried",
      },
      #{
        id: "clamp-collar",
        label: "Bought clamp collar",
        scores: #{ stiffness: 2 },
        status: "dropped",
        reason: "Slips under the cable's pull",
      }
    ],
  }
);
