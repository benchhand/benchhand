// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/common/check/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `common/check.schema.json` moves from 1.0.0 to 2.0.0.
        """,
    },
    #{
      version: "1.0.0",
      note: """
        `common/check.schema.json` 1.0.0 is new. It holds `check_id`, the one check id shape of a `checks_by_iteration` list, with the pattern that `flow/activation`'s `CheckId` held in 0.5.0. `flow/activation`'s `CheckId` is a bare `$ref` to it, and `record/bundle-manifest`'s `check` refers to it. A violation now names `common/check.schema.json#/$defs/check_id` as its schema path.
        """,
    }
  ]
)
namespace Common.Check;

/** The check shapes every benchhand contract shares. Flow.Activation.CheckId is a bare reference to check_id, and record/bundle-manifest's check refers to it */
@summary("benchhand check shapes")
@id("https://benchhand.dev/contracts/common/check.schema.json")
@extension("x-version", "2.0.0")
union Check {
  unknown,
}

/** A check id of the checks_by_iteration list, such as sweep.full or evidence.check */
@pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$")
scalar check_id extends string;

@@example(Check, "sweep.full");
@@example(check_id, "fea.stale_cases");
