// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./profile.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/cel/scope/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `cel/scope.schema.json` 0.3.0 adds the slot `flow_condition` to `ScopeSlot`, which types the `flow.condition` scope of `contracts/cel/scopes.yaml`. The slot's output type is bool. The change widens the enum, so every scope file that validated before still validates. Migration note: none.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `cel/scope.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `cel/scope.schema.json`, `cel/profile.schema.json`, `cel/bundle.schema.json` and `cel/settings.schema.json` (each version `0.1.0`) are provisional. They are the rule-scope file, each scope's environment profile manifest, each rule list's bundle with the `RuleListCompile` record of one compile, and the settings of the CEL compile tool ([CEL rules pipeline](../../../cel.md); spec 002, FR-011). They move to `1.0.0` in Phase 3, when spec 009's `rules.compile` payload refers to the bundle contract and a provider can ship bundles. Migration note: none, because no file of these shapes existed before. `cel/settings.schema.json` moves to `0.3.0` and removes `CelLimits`, so it is a breaking change, announced by a minor version before the first release. `CelSettings` keeps only `celcheck_path`. The eight limits `max_source_bytes`, `max_artifact_bytes`, `max_json_depth`, `max_expression_depth`, `compile_timeout_seconds`, `max_output_bytes`, `max_error_bytes` and `max_authored_text_bytes` are now fixed constants (ADR-0024, amendment; ADR-0026; spec 002, FR-048 and FR-049). Each fixed value is its old default, except `max_source_bytes`: the rule-list source cap moves from 256 KiB to the shared 4 MiB text-read cap, as ADR-0026 (line 63) allows. The values are 4 MiB for a bundle, manifest or descriptor set, 64 levels for JSON and for expressions, 10 seconds for a compile, 1 MiB for the tool's output, 64 KiB for its errors and 1 KiB for authored text. Migration note: remove the keys from the `cel` table of `benchhand.toml`. See `config/benchhand` 0.11.0 for how the loader treats them. A value that was raised is now refused at the fixed bound: with `cel.compile.timeout` for the compile time, and with `cel.limit.exceeded` for the other bounds, except the error stream: past its bound the host cuts and drops it while the compile goes on.
        """,
    }
  ]
)
namespace Cel.Scope;

/** Provisional: the rule-scope file, contracts/cel/scopes.yaml (ADR-0020). It declares every rule scope: the variables a CEL expression of the scope sees, each typed by one node of a published schema, and the fields the scope leaves out. The generator validates the file against this contract before it reads any scope, and writes each scope's descriptor set and environment profile manifest from it. profile holds the settings every scope shares. Each scope name appears once */
@summary("benchhand CEL rule-scope file, provisional")
@id("https://benchhand.dev/contracts/cel/scope.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model RuleScopeFile {
  profile: ProfileSettings;

  @minItems(1)
  scopes: ScopeDeclaration[];
}

/** The profile settings every scope's manifest carries */
model ProfileSettings {
  extensions: Cel.Profile.Extension[];
  options: Cel.Profile.CheckerOptions;

  /** The checkers whose bundles the host may run: the pinned compile tool and cel-go, and the pinned cel-expr-python */
  @minItems(1)
  checkers_of_record: Cel.Profile.Checker[];

  container: Cel.Profile.Container;
}

/** One scope: the slot it types, its variables, and the fields it leaves out. Each variable name appears once */
model ScopeDeclaration {
  name: Cel.Profile.ScopeName;
  slot: ScopeSlot;

  @minItems(1)
  variables: ScopeVariable[];

  /** The fields the scope leaves out. An omitted field isn't declared, so an expression that reads it fails the check */
  omit: OmittedField[];
}

/** One variable, typed by a node of a published schema. The generator refuses a pointer that resolves to nothing */
model ScopeVariable {
  name: Cel.Profile.VariableName;

  /** The published schema's $id */
  @pattern("^https://benchhand\\.dev/contracts/([a-z0-9-]+/)+[a-z0-9-]+\\.schema\\.json$")
  @extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
  schema: string;

  /** A JSON Pointer into the schema; empty for its root */
  @pattern("^(/([^~/]|~[01])*)*$")
  @extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
  pointer: string;
}

/** A field a scope leaves out. The generator refuses a path that names no field */
model OmittedField {
  /** The name of a variable of the scope */
  variable: Cel.Profile.VariableName;

  /** A dotted field path below the variable, such as intent.facts */
  @pattern("^[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)*$")
  @extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
  path: string;
}

/** The slot a scope types. Each standalone slot's output type is bool, flow_condition (a condition of flow.toml) included. Each rule-list slot, checks_by_iteration, dispatch, fidelity and rigor, has its kind's output type (flow/rules) */
union ScopeSlot {
  "gate_requirement",
  "edge_guard",
  "void_scope",
  "stage_check",
  "approval_scope_selector",
  "checks_by_iteration",
  "dispatch",
  "fidelity",
  "rigor",
  "design_parameters",
  "flow_condition",
}

@@example(
  RuleScopeFile,
  #{
    profile: #{
      extensions: #[
        #{ name: "math", version: 2 },
        #{ name: "optional", version: 2 },
        #{ name: "lists", version: 2 },
        #{ name: "sets", version: 0 }
      ],
      options: #{
        cross_type_numeric_comparisons: false,
        homogeneous_aggregate_literals: false,
      },
      checkers_of_record: #[
        #{ engine: "benchhand-celcheck", version: "0.1.0", cel_go: "v0.33.4" },
        #{ engine: "cel-expr-python", version: "0.1.4" }
      ],
      container: "",
    },
    scopes: #[
      #{
        name: "rule_list.checks_by_iteration",
        slot: "checks_by_iteration",
        variables: #[
          #{
            name: "part",
            schema: "https://benchhand.dev/contracts/record/part.schema.json",
            pointer: "",
          }
        ],
        omit: #[
          #{ variable: "part", path: "intent" },
          #{ variable: "part", path: "drawing" }
        ],
      },
      #{
        name: "flow.gate",
        slot: "gate_requirement",
        variables: #[
          #{
            name: "decision",
            schema: "https://benchhand.dev/contracts/record/decision.schema.json",
            pointer: "/$defs/gate_decision",
          }
        ],
        omit: #[],
      }
    ],
  }
);
