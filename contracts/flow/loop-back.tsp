// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// flow.loop_back: move [flow] stage back to any earlier stage, at any time, and record the reason as a proposed
// decision, both in one write plan (design-v8.7 §5 Flow graph, Loop back; O3; M3.8; bead bhn-ni4ib.38).

import "@typespec/json-schema";
import "../project/decision.tsp";
import "../project/flow.tsp";
import "../store/one-path-plan.tsp";
import "../store/result.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}flow/loop-back/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `flow/loop-back.schema.json` 0.2.0 makes `op_id` optional on `flow.loop_back` (bead `bhn-9rd01`). A call that leaves it out gets a ULID the server makes, and the envelope's `op_id` (`envelope/envelope` 0.10.0) reports the one the write ran on, so a caller that wants to retry has it; a call that gives one works as before. Every caller had to make a ULID, which cost an agent a hand-written generator in each script. The change loosens a required argument, so it is additive. Its `idempotentHint` is now false: a call that leaves `op_id` out and is sent again runs as a new write, so only a caller that gives its own `op_id` before the first attempt can retry safely. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `flow/loop-back.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Flow graph, Loop back; M3.8; bead `bhn-ni4ib.38`). Its root, `FlowLoopBackArguments`, holds the arguments of `flow.loop_back`: `op_id`, a ULID, `stage`, the stage id to go back to, and `reason`, one non-blank line of at most 2000 characters. It carries the `flowLoopBackTool` descriptor: access `write`, stage-gate class `none`, mode `sync`, phase 3, the v8 layout, and not read-only, not destructive, idempotent, closed-world annotations. The payload, `FlowLoopBackPayload`, holds `direction`, `resume` once the loop back is done or `abort` when a replay took it back, `stage`, the stage `[flow] stage` holds then, absent for the first stage, and on resume `decision`, `store/result`'s `DecisionReply` of the `proposed` decision it added. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Flow.LoopBack;

const flowLoopBackTool: Tool.Descriptor.ToolDescriptor = #{
  name: "flow.loop_back",
  title: "Go back to an earlier stage",
  description: "Moves the project's stage, [flow] stage in benchhand.toml, back to the earlier stage that stage names, at any time, and evaluates no condition. It records the move as a proposed decision, decisions/DR-nnn-<slug>.md, with affects = [\"flow\"] and a body that names both stages and the reason; the user approves it with record.approve_decision. The decision and benchhand.toml change together, in one write plan: a call killed partway is finished by benchhand replay --resume or taken back by --abort. A blank reason is refused with flow.reason_missing, and a stage that isn't earlier in the flow than the current one with flow.not_earlier; nothing is written either way. A retry with the same op_id returns the first reply and writes nothing.",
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

/** Provisional: the arguments of flow.loop_back. op_id is the call's id, a ULID: a retry with it returns the first reply. stage is the stage to go back to, earlier in the flow than the current one. reason is why, one line, which the decision's body records. The object is closed. The payload is FlowLoopBackPayload */
@summary("benchhand flow.loop_back arguments, provisional")
@id("${ID_PREFIX}flow/loop-back.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", flowLoopBackTool)
@extension("x-tool-payload", FlowLoopBackPayload)
model FlowLoopBackArguments {
  /** The call's id, a ULID, optional. A retry with the op_id of a write that finished returns its stored first reply and writes nothing; a refusal stores none. To retry safely after a lost reply, give your own op_id before the first attempt: a call that leaves it out gets a new one, which only the result's op_id reports, so the same call sent again runs as a new write */
  op_id?: Store.OnePathPlan.OpUlid;

  /** The stage to go back to */
  stage: global.Project.Flow.FlowName;

  /** Why, one line. A reason of only spaces is refused with flow.reason_missing */
  @extension("not", #{ pattern: "[\\n\\r]" })
  @maxLength(2000)
  reason: string;
}

/** What flow.loop_back returns: the direction its plan finished in, the stage [flow] stage holds then, absent for the first stage, and on resume the proposed decision it added. The object is closed */
model FlowLoopBackPayload {
  direction: "resume" | "abort";
  stage?: global.Project.Flow.FlowName;
  decision?: Store.Result.DecisionReply;
}

@@example(
  FlowLoopBackArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WX",
    stage: "specify",
    reason: "The pivot needs a requirement for its travel",
  }
);
@@example(
  FlowLoopBackPayload,
  #{
    direction: "resume",
    stage: "specify",
    decision: #{
      decision: "DR-004",
      path: "decisions/DR-004-loop-back-from-layout-to-specify.md",
      title: "Loop back from layout to specify",
      status: "proposed",
      created: true,
      rewritten: #[],
      sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
      decision_sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    },
  }
);
