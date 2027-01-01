// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The stage record, .benchhand/flow-stage.json in the project folder (design-v8.7 §5 Flow graph; bead bhn-b6st8).
// flow.advance and flow.loop_back write moving_to before a move writes benchhand.toml and the stage after it. A
// benchhand.toml whose [flow] stage is neither was edited by hand, and flow.guide and version.save say so with
// project.stage_edited; one that holds moving_to is a move stopped before it recorded its end.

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
        `store/flow-stage.schema.json` (version `0.1.0`) is provisional and new (bead `bhn-b6st8`). Its root, `FlowStageRecord`, is `.benchhand/flow-stage.json` in the project folder: `format` is `benchhand.flow-stage/1`, `stage` the stage `flow.advance` or `flow.loop_back` last moved `[flow] stage` to, and the optional `moving_to` the stage a move began to set and hadn't recorded the end of: each move records it before it writes `benchhand.toml`, so a move stopped by a crash between the two isn't taken for an edit by hand. A replay of a finished move records nothing. The object is closed. A `benchhand.toml` whose stage is neither `stage` nor `moving_to` was edited by hand, which skips the conditions of the stages between, and `flow.guide` and `version.save` warn with `project.stage_edited`. Migration note: none, because the contract is new; a project with no record gets one at its next flow move, and until then no stage is judged edited.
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

  /** The stage a move began to set, recorded before it wrote benchhand.toml, and absent once it recorded its end: a [flow] stage that holds it is that move's, stopped before it recorded the stage */
  @pattern("^[a-z][a-z0-9_]*$")
  @maxLength(1024)
  moving_to?: string;
}

@@example(
  FlowStageRecord,
  #{ format: "benchhand.flow-stage/1", stage: "specify" }
);
@@example(
  FlowStageRecord,
  #{ format: "benchhand.flow-stage/1", stage: "layout" }
);
@@example(
  FlowStageRecord,
  #{ format: "benchhand.flow-stage/1", stage: "intent", moving_to: "specify" }
);
