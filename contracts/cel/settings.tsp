// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/cel/settings/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `cel/settings.schema.json` moves from 0.3.0 to 0.4.0.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `cel/scope.schema.json`, `cel/profile.schema.json`, `cel/bundle.schema.json` and `cel/settings.schema.json` (each version `0.1.0`) are provisional. They are the rule-scope file, each scope's environment profile manifest, each rule list's bundle with the `RuleListCompile` record of one compile, and the settings of the CEL compile tool ([CEL rules pipeline](../../../cel.md); spec 002, FR-011). They move to `1.0.0` in Phase 3, when spec 009's `rules.compile` payload refers to the bundle contract and a provider can ship bundles. Migration note: none, because no file of these shapes existed before. `cel/settings.schema.json` moves to `0.3.0` and removes `CelLimits`, so it is a breaking change, announced by a minor version before the first release. `CelSettings` keeps only `celcheck_path`. The eight limits `max_source_bytes`, `max_artifact_bytes`, `max_json_depth`, `max_expression_depth`, `compile_timeout_seconds`, `max_output_bytes`, `max_error_bytes` and `max_authored_text_bytes` are now fixed constants (ADR-0024, amendment; ADR-0026; spec 002, FR-048 and FR-049). Each fixed value is its old default, except `max_source_bytes`: the rule-list source cap moves from 256 KiB to the shared 4 MiB text-read cap, as ADR-0026 (line 63) allows. The values are 4 MiB for a bundle, manifest or descriptor set, 64 levels for JSON and for expressions, 10 seconds for a compile, 1 MiB for the tool's output, 64 KiB for its errors and 1 KiB for authored text. Migration note: remove the keys from the `cel` table of `benchhand.toml`. See `config/benchhand` 0.11.0 for how the loader treats them. A value that was raised is now refused at the fixed bound: with `cel.compile.timeout` for the compile time, and with `cel.limit.exceeded` for the other bounds, except the error stream: past its bound the host cuts and drops it while the compile goes on.
        """,
    }
  ]
)
namespace Cel.Settings;

/** Provisional: spec 002's CEL settings: the development build of the compile tool. The pipeline's bounds are fixed constants. The host stops a compile tool that runs past its time and refuses with cel.compile.timeout. It stops one whose output passes its bound and refuses with cel.limit.exceeded. In both cases it evaluates no bundle from that compile. The host cuts the error stream at its bound and drops it, and the compile goes on. Any other bound refuses with cel.limit.exceeded. config/benchhand composes no part of this model into benchhand.toml, so neither the user's nor the project's benchhand.toml can set celcheck_path */
@summary("benchhand CEL settings, provisional")
@id("https://benchhand.dev/contracts/cel/settings.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
model CelSettings {
  /** A development build of the compile tool, an absolute path. The supported way to select a development build is the environment variable BENCHHAND_CELCHECK, and no benchhand.toml composes this field. It has no default */
  celcheck_path?: Provider.Protocol.AbsPath;
}

@@example(CelSettings, #{});
@@example(
  CelSettings,
  #{ celcheck_path: "/home/dev/benchhand/tools/celcheck/benchhand-celcheck" }
);
