// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/policy/")
@extension(
  "x-history",
  #[
    #{
      version: "3.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/policy.schema.json` moves from 2.0.1 to 3.0.0.
        """,
    },
    #{
      version: "2.0.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        `record/policy.schema.json` 2.0.0 refuses `auto` on the four commitment gates, `brief`, `layout_freeze`, `design_freeze` and `release` (spec 001, FR-027 as amended on 2026-11-30, FR-068 and FR-074). Each is an explicit act of the owner, so a `gates` entry for one of them sets `ask` or `chat`. A `dependentSchemas` rule on `gates` holds the refusal and leaves `gates` a map of `gate`, so the generated Python model keeps `gates` as a `dict` of `Gate`. That model and the TypeScript types leave the rule out. The record store validates `hw/policy.yaml` against the published schema before it builds the model. `default: auto` with its decision stays valid, and the policy service reads it as `ask` on the four commitment gates. Any other gate may still be `auto` when it cites its decision. The schema has no field that sets a mode for tests (FR-028). A test passes a test-only override to the engine instead.
        
        The change refuses instances that 1.1.0 accepted. Before the first release a narrowing may keep its version, but spec 001's plan announces this one with a major version. The breaking-change check against `main` reports `/dependentSchemas` as `constraint-added`, and accepts it with the major bump. Migration note: migrate leaves a project without `hw/policy.yaml`, so only a hand-written file can set a commitment gate to `auto`. Such a file fails its contract, and the violation's pointer names the gate, such as `/gates/design_freeze/mode`. Set that gate's mode to `ask` or `chat` in the file. Once spec 001 ships `benchhand policy set`, that command sets the mode and records its decision. `benchhand_contracts.models.record.policy_schema` is unchanged.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/policy.schema.json` 1.1.0 added the optional `rigor`, `standard` or `regulated`, where an absent value means `standard`. The change is additive, so it raised the minor version.
        """,
    }
  ]
)
namespace Records.Policy;

/** How each flow gate asks for approval (ADR-0003): ask (the default) asks the user through the richest interaction the client offers, chat asks in the conversation, auto approves without a human (for development and tests). Gates guide the process; they are not a security control. Every relaxation from ask cites the decision that records it. The four commitment gates, brief, layout_freeze, design_freeze and release, always need the user's explicit approval (FR-027): their gates entry can't set auto, and a default of auto leaves them at ask. rigor is the rigor policy: regulated adds the requirements of flow.yaml's rigor rules. An absent file means every gate asks and the rigor is standard */
@summary("benchhand gate policy (design/policy.yaml)")
@id("https://benchhand.dev/contracts/record/policy.schema.json")
@extension("x-version", "3.0.0")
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
