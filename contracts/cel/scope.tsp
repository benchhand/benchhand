// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./profile.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/cel/scope/")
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
