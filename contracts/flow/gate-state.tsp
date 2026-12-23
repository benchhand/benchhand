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
@baseUri("https://benchhand.dev/contracts/flow/gate-state/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `flow/gate-state.schema.json` (version `0.2.0`) is provisional. Its root, `GateState`, is the state of one flow gate (spec 001, FR-053; lead decision 001-Q7): `gate`, the gate id, a `record/common` `gate_id`; `state`, one of `open`, `provisional`, `full_passed`, `approved` and `void`; and `version`, the version the state is on when there is one, a `record/common` `version`. `gate` and `state` are required, `version` is optional, and the object is closed. `flow/guide`'s `GuidePayload.open_gates` references it and doesn't redefine it. `flow/transition`'s `TransitionPayload.gates`, not defined yet, will do the same. No tool registers it yet. Spec 001 owns the contract. Migration note: none, because the contract is new.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `flow/gate-state.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Flow.GateState;

/** Provisional: the state of one flow gate. The object is closed */
@summary("benchhand gate state, provisional")
@id("https://benchhand.dev/contracts/flow/gate-state.schema.json")
@extension("x-version", "0.2.0")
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
