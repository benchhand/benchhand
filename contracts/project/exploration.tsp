// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// explorations/EX-nnn-<slug>/exploration.toml: one design question explored over rounds, at the project root beside
// decisions/ (proposal "Exploration history on the Design page", 2026-12-24, §1; bead bhn-bn3w.9.27, M6.10a). Its
// rounds are round-NN.toml in the same folder (project/exploration-round). A score is a judgment from 0 to scale;
// the weighted total is never stored, the reader derives it, and a concept that lacks a criterion's score has none.

import "@typespec/json-schema";
import "./decision.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/exploration/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `project/exploration.schema.json` (version `0.1.0`) is provisional and new. Its root, `ExplorationFile`, is `explorations/EX-nnn-<slug>/exploration.toml`, one design question explored over rounds (bead `bhn-bn3w.9.27`, M6.10a). `id` (`EX-` and three digits) and `title` (one nonblank line of at most 120 characters) are required; `question` (prose of at most 1000 characters) and `scale` (the top of every round's score scale, 2 to 10, 5 when omitted) are optional. The object is closed. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Exploration;

/** Provisional: explorations/EX-nnn-<slug>/exploration.toml, one design question explored over rounds. The object is closed */
@summary("ExplorationFile")
@id("https://benchhand.dev/contracts/project/exploration.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model ExplorationFile {
  /** The exploration's id, which its folder name starts with */
  id: ProjectExplorationId;

  /** One line, the title the slug comes from, at most 120 characters */
  @extension("not", #{ pattern: "[\\n\\r]" })
  @maxLength(120)
  title: Project.Decision.ProjectNonblankText;

  /** The question the rounds explore, in prose, at most 1000 characters */
  @maxLength(1000)
  question?: Project.Decision.ProjectNonblankText;

  /** The top of every round's score scale, 2 to 10; omitted, 5 */
  @minValue(2)
  @maxValue(10)
  scale?: int32 = 5;
}

/** An exploration id, EX- and three digits */
@pattern("^EX-[0-9]{3}$")
scalar ProjectExplorationId extends string;

@@example(
  ExplorationFile,
  #{
    id: "EX-001",
    title: "Harness anchor",
    question: "How the harness anchors to the mount",
    scale: 5,
  }
);
