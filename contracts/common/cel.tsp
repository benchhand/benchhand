// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/common/cel/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `common/cel.schema.json` (version `0.2.0`) is provisional. It is the one CEL expression type (ADR-0014). Every CEL field refers to it by `$ref`, which is how the flow interpreter finds the expressions, and the generator refuses a string or a list of strings whose description says CEL. The type has no `format`: `jsonschema lint` refuses a format outside the specification, prefixed or not. Version `0.1.1` changed only its description: a rule list compiles into its own bundle, and the host compiles a project's own list when its bundle is missing or stale (spec 002). Migration note: none.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `common/cel.schema.json` moves from 0.1.1 to 0.2.0.
        """,
    }
  ]
)
namespace Common.Cel;

/** Provisional: the CEL expression types (ADR-0014). Every CEL field of every contract refers to CelExpression or CelExpressions here, and that $ref is how the flow interpreter finds them all */
@summary("benchhand CEL expression types, provisional")
@id("https://benchhand.dev/contracts/common/cel.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
union Cel {
  unknown,
}

/** A CEL expression. A standalone one, in flow.yaml or a policy contribution, is checked at load by cel-expr-python against the activation types generated from the contracts; one in a rule list is compiled before load by the pinned cel-go tool (ADR-0020), into the list's own bundle. The host compiles a project's own list when its bundle is missing or stale. The schema only checks that it is a non-empty string. x-cel is a readable annotation that nothing depends on */
@extension("x-cel", true)
@minLength(1)
scalar CelExpression extends string;

/** One or more CEL expressions, each of which must hold */
@minItems(1)
model CelExpressions is CelExpression[];

@@example(Cel, "version.fast_checks.all(c, c.status == \"pass\")");
@@example(CelExpression, "version.fast_checks.all(c, c.status == \"pass\")");
