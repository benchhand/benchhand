// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// flow.advance: move [flow] stage in benchhand.toml along a transition out of the current stage, whatever its
// conditions say (design-v8.7 §5 Flow graph; O3; M3.8; bead bhn-ni4ib.38). The conditions only warn: the reply
// lists each one as flow.guide evaluates it. A to that no transition from the current stage names is the one
// refusal, flow.no_transition, a shape error and not a condition.

import "@typespec/json-schema";
import "../project/flow.tsp";
import "../store/one-path-plan.tsp";
import "../tool/descriptor.tsp";
import "./guide.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}flow/advance/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `flow/advance.schema.json` 0.2.0 makes `op_id` optional on `flow.advance` (bead `bhn-9rd01`). A call that leaves it out gets a ULID the server makes, and the envelope's `op_id` (`envelope/envelope` 0.10.0) reports the one the write ran on, so a caller that wants to retry has it; a call that gives one works as before. Every caller had to make a ULID, which cost an agent a hand-written generator in each script. The change loosens a required argument, so it is additive. A retry with the `op_id` of an advance that finished now returns its stored reply (`store/result` 0.5.0), where it answered `flow.no_transition` once the stage had moved; a call that leaves `op_id` out and is sent again runs as a new advance, so only a caller that gives its own `op_id` before the first attempt can retry safely. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `flow/advance.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Flow graph; M3.8; bead `bhn-ni4ib.38`). Its root, `FlowAdvanceArguments`, holds the arguments of `flow.advance`: `op_id`, a ULID, and `to`, a stage id. It carries the `flowAdvanceTool` descriptor: access `write`, stage-gate class `none`, mode `sync`, phase 3, the v8 layout, and not read-only, not destructive, not idempotent, closed-world annotations. The payload, `FlowAdvancePayload`, holds `from`, the stage the call started at, `stage`, the stage it moved to, and `conditions`, each condition of the transition it took as `flow/guide`'s `GuideCondition`. The move is a one-path write of `benchhand.toml`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Flow.Advance;

const flowAdvanceTool: Tool.Descriptor.ToolDescriptor = #{
  name: "flow.advance",
  title: "Move to the next stage",
  description: "Moves the project's stage, [flow] stage in benchhand.toml, along a transition out of the current stage to the stage to names, whatever the transition's conditions say: every condition only warns. The reply lists each condition of the transition as flow.guide evaluates it, and each one that fails or is unknown also comes as a flow.condition_unmet warning with its message and next action. A to that no transition from the current stage names is refused with flow.no_transition, and nothing is written. The write is a one-path write: a benchhand.toml an editor saved between the read and the install is write.conflict, and its bytes stay. Saves, builds and releases run at any stage; to go back to an earlier stage, use flow.loop_back.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of flow.advance. op_id is the call's id, a ULID; to is the stage to move to, which a transition out of the current stage must name. The object is closed. The payload is FlowAdvancePayload */
@summary("benchhand flow.advance arguments, provisional")
@id("${ID_PREFIX}flow/advance.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", flowAdvanceTool)
@extension("x-tool-payload", FlowAdvancePayload)
model FlowAdvanceArguments {
  /** The call's id, a ULID, optional. A retry with the op_id of a write that finished returns its stored first reply and writes nothing; a refusal stores none. To retry safely after a lost reply, give your own op_id before the first attempt: a call that leaves it out gets a new one, which only the result's op_id reports, so the same call sent again runs as a new write */
  op_id?: Store.OnePathPlan.OpUlid;

  /** The stage to move to */
  to: global.Project.Flow.FlowName;
}

/** What flow.advance returns: the stage it started at, the stage it moved to, and each condition of the transition it took, evaluated before the move. The object is closed */
model FlowAdvancePayload {
  from: global.Project.Flow.FlowName;
  stage: global.Project.Flow.FlowName;
  conditions: global.Flow.Guide.GuideCondition[];
}

@@example(
  FlowAdvanceArguments,
  #{ op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WX", to: "concept" }
);
@@example(
  FlowAdvancePayload,
  #{
    from: "specify",
    stage: "concept",
    conditions: #[
      #{
        to: "concept",
        pointer: "/transitions/2/when/0",
        cel: "record.requirements.size() > 0",
        message: "no requirement is written yet",
        next: "record.edit(requirements.toml)",
        result: "fail",
      }
    ],
  }
);
