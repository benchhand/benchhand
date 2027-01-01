// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The stage record, .benchhand/flow-stage.json in the project folder (design-v8.7 §5 Flow graph; bead bhn-b6st8).
// flow.advance and flow.loop_back write it after each move. A benchhand.toml whose [flow] stage differs from it
// was edited by hand, and flow.guide and version.save say so with project.stage_edited.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/flow-stage/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/flow-stage.schema.json` (version `0.1.0`) is provisional and new (bead `bhn-b6st8`). Its root, `FlowStageRecord`, is `.benchhand/flow-stage.json` in the project folder: `format` is `benchhand.flow-stage/1`, and `stage` the stage `flow.advance` or `flow.loop_back` last moved `[flow] stage` to. The object is closed. A `benchhand.toml` whose stage differs from it was edited by hand, which skips the conditions of the stages between, and `flow.guide` and `version.save` warn with `project.stage_edited`. Migration note: none, because the contract is new; a project with no record gets one at its next flow move, and until then no stage is judged edited.
        """,
    }
  ]
)
namespace Store.FlowStage;

/** Provisional: the stage a flow move last set, in .benchhand/flow-stage.json. format is benchhand.flow-stage/1 and stage a stage id of the project's flow. The object is closed (bead bhn-b6st8) */
@summary("FlowStageRecord")
@id("${ID_PREFIX}store/flow-stage.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model FlowStageRecord {
  format: "benchhand.flow-stage/1";

  /** The stage id, as [flow] stage holds it: a stage name of project/flow, at most 1,024 characters */
  @pattern("^[a-z][a-z0-9_]*$")
  @maxLength(1024)
  stage: string;
}

@@example(
  FlowStageRecord,
  #{ format: "benchhand.flow-stage/1", stage: "specify" }
);
@@example(
  FlowStageRecord,
  #{ format: "benchhand.flow-stage/1", stage: "layout" }
);
