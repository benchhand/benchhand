// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/record/policy/")
namespace Records.Policy;

/** How each flow gate asks for approval (ADR-0003): ask (the default) asks the user through the richest interaction the client offers, chat asks in the conversation, auto approves without a human (for development and tests). Gates guide the process; they are not a security control. Every relaxation from ask cites the decision that records it. The four commitment gates, brief, layout_freeze, design_freeze and release, always need the user's explicit approval (FR-027): their gates entry can't set auto, and a default of auto leaves them at ask. rigor is the rigor policy: regulated adds the requirements of flow.yaml's rigor rules. An absent file means every gate asks and the rigor is standard */
@summary("benchhand gate policy (design/policy.yaml)")
@id("https://benchhand.github.io/benchhand/contracts/record/policy.schema.json")
@extension("x-version", "2.0.1")
@extension(
  "if",
  #{
    required: #["default"],
    properties: #{ default: #{ `enum`: #["chat", "auto"] } },
  }
)
@extension("then", #{ required: #["decision"] })
@extension(
  "dependentSchemas",
  #{
    gates: #{
      properties: #{
        gates: #{
          properties: #{
            brief: commitment_gate,
            layout_freeze: commitment_gate,
            design_freeze: commitment_gate,
            release: commitment_gate,
          },
        },
      },
    },
  }
)
model Policy {
  policy_version: 1;

  /** The mode of every gate without its own entry */
  default?: mode = "ask";

  /** The decision that records a default other than ask */
  decision?: Common.decision;

  /** Per-gate modes, keyed by the gate id flow.yaml declares. A commitment gate's mode is ask or chat */
  @extension("propertyNames", Common.gate_id)
  gates?: Record<gate>;

  /** The rigor policy. An absent rigor is standard */
  rigor?: rigor = "standard";
}

/** The rule on a commitment gate's entry: its mode is never auto (FR-027) */
const commitment_gate = #{
  properties: #{ mode: #{ `enum`: #["ask", "chat"] } },
};

union mode {
  "ask",
  "chat",
  "auto",
}

union rigor {
  "standard",
  "regulated",
}

@extension("if", #{ properties: #{ mode: #{ `enum`: #["chat", "auto"] } } })
@extension("then", #{ required: #["decision"] })
model gate {
  mode: mode;
  decision?: Common.decision;
}

@@example(Policy, #{ policy_version: 1 });
@@example(
  Policy,
  #{
    policy_version: 1,
    default: "ask",
    gates: #{
      layout_freeze: #{ mode: "chat", decision: "DR-014" },
      parts: #{ mode: "ask" },
    },
  }
);
@@example(Policy, #{ policy_version: 1, default: "auto", decision: "DR-001" });
@@example(Policy, #{ policy_version: 1, rigor: "regulated" });
