// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../cel/bundle.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/rules/compile/")
namespace Rules.Compile;

const rulesCompileTool: Tool.Descriptor.ToolDescriptor = #{
  name: "rules.compile",
  title: "Compile rule lists",
  description: "Compiles each rule list under a directory with the pinned compile tool. Writes each bundle next to its list, or under `.benchhand/rules/` for a project's own list. Needs that tool installed. Downloads nothing.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of rules.compile, which benchhand rules compile runs (spec 009, FR-043). The payload is RulesCompilePayload */
@summary("benchhand rules compile arguments, provisional")
@id("https://benchhand.dev/contracts/rules/compile.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", rulesCompileTool)
@extension("x-tool-payload", RulesCompilePayload)
model RulesCompileInput {
  /** The directory that holds the rule lists: a policy provider's package, benchhand's own flow/, or a project's design/rules/ */
  @minLength(1)
  root: string;
}

/** What one rules.compile call compiled. Each entry is one compile of one list, spec 002's Cel.Bundle RuleListCompile with reason requested, one per list and sorted by list (ledger 002-M7). A list that fails to compile gives a finding and no entry (FR-043). The if, which every payload meets, narrows reason without a sibling beside the items' $ref */
@extension("if", #{ required: #["bundles"] })
@extension(
  "then",
  #{
    properties: #{
      bundles: #{
        items: #{ properties: #{ reason: #{ `const`: "requested" } } },
      },
    },
  }
)
model RulesCompilePayload {
  bundles: Cel.Bundle.RuleListCompile[];
}

@@example(RulesCompileInput, #{ root: "design/rules" });
@@example(RulesCompilePayload, #{ bundles: #[] });
@@example(
  RulesCompilePayload,
  #{
    bundles: #[
      #{
        file: "checks_by_iteration.celpolicy",
        reason: "requested",
        bundle: "checks_by_iteration.celbundle.json",
        sha256: "c4b3a2918070f6e3e2d1c0b9a8f7e6d5c4b3a29180f6e5d4c3b2a1908f7e6d5c",
      },
      #{
        file: "dispatch.celpolicy",
        reason: "requested",
        bundle: "dispatch.celbundle.json",
        sha256: "7f6e5d4c3b2a1908f7e6d5c4b3a2918070f6e3e2d1c0b9a8f7e6d5c4b3a29180",
      }
    ],
  }
);
