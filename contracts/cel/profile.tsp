// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/cel/profile/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `cel/profile.schema.json` moves from 0.1.0 to 0.2.0.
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
namespace Cel.Profile;

/** Provisional: one rule scope's environment profile manifest, benchhand_contracts/cel/<scope>.profile.json (ADR-0020). The generator writes it from the published schemas and the scope file, beside the scope's descriptor set, and nobody writes it by hand. Every engine's adapter builds its CEL environment from it. The profile digest is the SHA-256 of the manifest's RFC 8785 canonical bytes; it isn't stored here, and the generator refuses a manifest with a float, a non-ASCII string or an integer beyond 2^53 - 1 in either sign. Each variable name appears once */
@summary("benchhand CEL environment profile manifest, provisional")
@id("https://benchhand.dev/contracts/cel/profile.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model EnvironmentProfile {
  /** The version of the manifest format */
  manifest_version: 1;

  /** The scope the manifest types */
  name: ScopeName;

  descriptor_set: DescriptorSetRef;
  variables: VariableDeclaration[];
  extensions: Extension[];
  options: CheckerOptions;

  /** The checkers whose bundles the host may run. A bundle's checker must equal one of them */
  @minItems(1)
  checkers_of_record: Checker[];

  container: Container;
}

/** The scope's FileDescriptorSet. The host and the compile tool each hash the bytes they loaded and refuse them when the SHA-256 differs */
model DescriptorSetRef {
  /** The descriptor set's file name, beside the manifest */
  @pattern("^[a-z0-9][a-z0-9_.-]*\\.binpb$")
  @extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
  file: string;

  /** The SHA-256 of the descriptor set's exact bytes */
  sha256: Provider.Protocol.Sha256;
}

/** One activation variable and its CEL type */
model VariableDeclaration {
  name: VariableName;

  /** The variable's type: a CEL primitive, or the fully qualified name of a message of the descriptor set */
  type: PrimitiveType | MessageTypeName;
}

/** A CEL primitive type */
union PrimitiveType {
  "bool",
  "int",
  "uint",
  "double",
  "string",
  "bytes",
  "duration",
  "timestamp",
  "null_type",
  "dyn",
}

// The pattern checks only the name's form. contracts_gen.cel_scopes.check_declared_types checks that the name is a
// message of the scope's descriptor set, which a schema can't.
/** The fully qualified name of a message of the scope's descriptor set: a package and a name, joined by dots, such as benchhand.contracts.record.part.Part */
@pattern("^[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)+$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar MessageTypeName extends string;

/** One enabled CEL extension at its pinned version. bindings isn't a name, so no profile can enable it: cel-expr-python has no bindings version 1 */
model Extension {
  name: ExtensionName;

  /** The extension's version, in cel-go's numbering */
  @minValue(0)
  version: integer;
}

union ExtensionName {
  "math",
  "optional",
  "lists",
  "sets",
  "strings",
  "encoders",
}

/** The checker options, each set explicitly. Both are false */
model CheckerOptions {
  /** int, uint and double never mix in a comparison at check time */
  cross_type_numeric_comparisons: false;

  /** A list or map literal may mix element types */
  homogeneous_aggregate_literals: false;
}

/** A checker: the engine and its version. cel_go is the cel-go module version, present exactly when the engine is benchhand-celcheck */
@extension(
  "if",
  #{ properties: #{ engine: #{ `const`: "benchhand-celcheck" } } }
)
@extension("then", #{ required: #["cel_go"] })
@extension("else", #{ not: #{ required: #["cel_go"] } })
model Checker {
  engine: CheckerEngine;

  /** The engine's version: the compile tool's version constant, or cel-expr-python's release */
  version: Version;

  /** The cel.dev/cel-go module version the compile tool is built with */
  cel_go?: Version;
}

/** benchhand-celcheck is the pinned cel-go compile tool, tools/celcheck/. cel-expr-python is the host's engine */
union CheckerEngine {
  "benchhand-celcheck",
  "cel-expr-python",
}

/** A scope's name, such as flow.gate or rule_list.dispatch. It is also the file stem of the scope's generated outputs */
@pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar ScopeName extends string;

/** An activation variable's name: an identifier of letters, digits and underscores that isn't a reserved word of the expression language */
@pattern("^[A-Za-z_][A-Za-z0-9_]*$")
@extension(
  "not",
  #{
    anyOf: #[
      #{ pattern: "[\\u0000-\\u001f\\u007f]" },
      #{
        `enum`: #[
          "false",
          "in",
          "null",
          "true",
          "as",
          "break",
          "const",
          "continue",
          "else",
          "for",
          "function",
          "if",
          "import",
          "let",
          "loop",
          "package",
          "namespace",
          "return",
          "var",
          "void",
          "while"
        ],
      }
    ],
  }
)
scalar VariableName extends string;

/** A release version, such as 0.1.4 or v0.33.4 */
@pattern("^v?[0-9]+\\.[0-9]+\\.[0-9]+$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar Version extends string;

/** The container that qualifies the names an expression reads, a dotted name or empty */
@pattern("^([A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)*)?$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar Container extends string;

@@example(
  EnvironmentProfile,
  #{
    manifest_version: 1,
    name: "rule_list.checks_by_iteration",
    descriptor_set: #{
      file: "rule_list.checks_by_iteration.binpb",
      sha256: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    },
    variables: #[
      #{ name: "stage", type: "string" },
      #{ name: "iteration", type: "string" },
      #{ name: "part", type: "benchhand.contracts.record.part.Part" }
    ],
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
  }
);
