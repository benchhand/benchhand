// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../cel/bundle.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/rules/compile/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `cel/bundle.schema.json` 0.3.0 and `rules/compile.schema.json` 0.3.0 read a rule list as TOML (design-v8.7 section 5 and section 14; M2.14; bead `bhn-gp6tx.15`). A list's `file` is a `RuleListPath`, which ends in `.cel.toml` where it ended in `.celpolicy`, so a bundle of a `.celpolicy` list fails validation. A project's list lives under `rules/` with its bundle beside it, so `bundle` drops the `.benchhand/rules/` prefix, and the host keeps no `.celbundle.mac`. The old `Flow.Rules.RuleListFile` stays for the YAML flow that M5.7e deletes. Migration note: recompile each list from its `.cel.toml`; no importer reads a `.celpolicy` file.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `rules/compile.schema.json` (version `0.2.0`) is provisional. Its root, `RulesCompileInput`, holds the arguments of `rules.compile`, the admin tool that `benchhand rules compile` runs (spec 009, FR-043). The root carries the `rulesCompileTool` descriptor, and the payload is `RulesCompilePayload`. Each `bundles` entry is a `$ref` to spec 002's `Cel.Bundle.RuleListCompile`, and no field of it is copied here (ledger 002-M7). A `then`, under an `if` that every payload meets, narrows each entry's `reason` to `requested`. A `$ref` takes no sibling constraint, which is why the narrowing sits in a `then`. The `env/*` and `rules/*` contracts move to `1.0.0` when spec 24 registers `env.doctor`. Migration note: none, because the contract is new.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `rules/compile.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Rules.Compile;

const rulesCompileTool: Tool.Descriptor.ToolDescriptor = #{
  name: "rules.compile",
  title: "Compile rule lists",
  description: "Compiles each rule list under a directory with the pinned compile tool. Writes each bundle next to its list. Needs that tool installed. Downloads nothing.",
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
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", rulesCompileTool)
@extension("x-tool-payload", RulesCompilePayload)
model RulesCompileInput {
  /** The directory that holds the rule lists: a policy provider's package, benchhand's own flow/, or a project's rules/ */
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

@@example(RulesCompileInput, #{ root: "rules" });
@@example(RulesCompilePayload, #{ bundles: #[] });
@@example(
  RulesCompilePayload,
  #{
    bundles: #[
      #{
        file: "checks_by_iteration.cel.toml",
        reason: "requested",
        bundle: "checks_by_iteration.celbundle.json",
        sha256: "c4b3a2918070f6e3e2d1c0b9a8f7e6d5c4b3a29180f6e5d4c3b2a1908f7e6d5c",
      },
      #{
        file: "dispatch.cel.toml",
        reason: "requested",
        bundle: "dispatch.celbundle.json",
        sha256: "7f6e5d4c3b2a1908f7e6d5c4b3a2918070f6e3e2d1c0b9a8f7e6d5c4b3a29180",
      }
    ],
  }
);
