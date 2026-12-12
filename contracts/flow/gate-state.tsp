// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The state of one flow gate (spec 001, FR-053; data-model.md, "Transition tool contracts"; lead decision
// 001-Q7). Spec 001 owns the contract. flow/guide's GuidePayload.open_gates references GateState and doesn't
// redefine it. flow/transition's TransitionPayload.gates, not defined yet, will do the same. No tool registers
// it yet.

import "@typespec/json-schema";
import "../record/common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/flow/gate-state/")
namespace Flow.GateState;

/** Provisional: the state of one flow gate. The object is closed */
@summary("benchhand gate state, provisional")
@id("https://benchhand.github.io/benchhand/contracts/flow/gate-state.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model GateState {
  /** The gate id */
  gate: Records.Common.gate_id;

  /** open, provisional, full_passed, approved or void */
  state: "open" | "provisional" | "full_passed" | "approved" | "void";

  /** The version the state is on, when there is one */
  version?: Records.Common.version;
}

@@example(GateState, #{ gate: "intent", state: "open" });
@@example(
  GateState,
  #{ gate: "layout_freeze", state: "approved", version: "v3" }
);
