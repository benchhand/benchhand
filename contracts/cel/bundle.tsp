// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../flow/rules.tsp";
import "../provider/protocol.tsp";
import "./profile.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/cel/bundle/")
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
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `cel/bundle.schema.json` moves from 0.1.0 to 0.2.0.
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
namespace Cel.Bundle;

/** Provisional: the rules bundle of one rule list, compiled by the pinned cel-go tool (ADR-0020). Every rule list has its own bundle, and its file name is the list's with .cel.toml replaced by .celbundle.json, and it sits beside the list: <stem>.celbundle.json beside <stem>.cel.toml, for benchhand's own lists, a policy provider's and a project's, whose lists live under rules/ (design-v8.7 section 5) A bundle's identity is profile_sha256, checker and each payload's sha256. explanation is present exactly when every choice of the list has one */
@summary("benchhand CEL rules bundle, provisional")
@id("https://benchhand.dev/contracts/cel/bundle.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model RulesBundle {
  /** The profile digest the list was compiled against: the SHA-256 of the scope manifest's RFC 8785 bytes */
  profile_sha256: Provider.Protocol.Sha256;

  /** The checker that compiled the list. It must equal one of the manifest's checkers of record */
  checker: BundleChecker;

  rule_list: CompiledRuleList;

  /** The list's output expression */
  output: CompiledExpression;

  /** The list's explanation expression, the list with each output replaced by its explanation. Its checked type is string */
  explanation?: CompiledExpression;
}

/** The checker of a bundle: the pinned compile tool, its version and the cel-go version it is built with (FR-012). Only the compile tool writes bundles, so cel-expr-python can't be a bundle's checker */
model BundleChecker {
  engine: "benchhand-celcheck";

  /** The compile tool's version constant */
  version: Cel.Profile.Version;

  /** The cel.dev/cel-go module version the compile tool is built with */
  cel_go: Cel.Profile.Version;
}

/** A rule list's path: lowercase segments joined by slashes, ending in .cel.toml. The gate machinery's YAML lists, .celpolicy, still validate here until M5.7e deletes that machinery, and no host loads or compiles one. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^([a-z0-9][a-z0-9_-]*/)*[a-z0-9][a-z0-9_-]*\\.(cel\\.toml|celpolicy)$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar RuleListPath extends string;

/** The rule list the bundle was compiled from. The host compares file, scope, kind and output_type with the list it is loading */
@extension(
  "if",
  #{ properties: #{ kind: #{ `enum`: #["checks_by_iteration", "rigor"] } } }
)
@extension(
  "then",
  #{ properties: #{ output_type: #{ `const`: "list(string)" } } }
)
@extension("else", #{ properties: #{ output_type: #{ `const`: "string" } } })
model CompiledRuleList {
  /** The list's path relative to its origin's root: benchhand's installed package data, the provider's package folder, or rules/ for a project's list. The bundle sits beside the list */
  file: RuleListPath;

  /** The SHA-256 of the list's exact source bytes */
  source_sha256: Provider.Protocol.Sha256;

  scope: Cel.Profile.ScopeName;
  kind: RuleListKind;

  /** The type of the list's output, its kind's slot type: list(string) for checks_by_iteration and rigor, string for dispatch and fidelity */
  output_type: OutputType;
}

/** The kind of a rule list, a key of flow/rules' FlowRuleLists */
union RuleListKind {
  "checks_by_iteration",
  "dispatch",
  "fidelity",
  "rigor",
}

union OutputType {
  "string",
  "list(string)",
}

/** One checked expression */
model CompiledExpression {
  /** The base64 bytes of a google.protobuf.Any holding a cel.expr.CheckedExpr */
  payload: Base64;

  /** The SHA-256 of the decoded payload bytes */
  sha256: Provider.Protocol.Sha256;
}

/** One compile of one rule list: by the host during a load, for a project's list whose bundle it judged missing, untrusted, malformed, of another list or stale, or one that benchhand rules compile asked for (requested) */
model RuleListCompile {
  /** The list compiled, relative to its origin's root, as CompiledRuleList.file */
  file: RuleListPath;

  reason: CompileReason;

  /** The bundle written, beside the list: relative to the origin's root, or for a project's list relative to the project root, under rules/ */
  @pattern("^([a-z0-9][a-z0-9_-]*/)*[a-z0-9][a-z0-9_-]*\\.celbundle\\.json$")
  @extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
  bundle: string;

  /** The SHA-256 of the bundle's bytes */
  sha256: Provider.Protocol.Sha256;

  /** The warnings of the write that installed a project's bundle, such as write.recovered for bytes an editor wrote into the bundle it replaced, which name where they are kept. Absent when it gave none */
  findings?: Common.Finding.Finding[];
}

/** Base64 bytes, standard alphabet with padding. TypeSpec's bytes would publish the same schema, but an example can't give a bytes value */
@pattern("^([A-Za-z0-9+/]{4})*([A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=|[A-Za-z0-9+/]{4})$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
@extension("contentEncoding", "base64")
scalar Base64 extends string;

/** Why a list was compiled. missing: no bundle at the list's bundle path. untrusted: a project bundle without a valid MAC. malformed: a bundle that fails this contract, is past its size bound, or holds a payload that isn't base64 or isn't a CheckedExpr. wrong_list: the bundle names another list path, scope, kind or output type. profile_changed, checker_changed and source_changed: the bundle is stale, because the profile digest changed, its checker isn't a checker of record, or the list's bytes changed. payload_mismatch: a payload's sha256 differs from its decoded bytes. requested: benchhand rules compile asked for it */
union CompileReason {
  "missing",
  "untrusted",
  "malformed",
  "wrong_list",
  "profile_changed",
  "checker_changed",
  "source_changed",
  "payload_mismatch",
  "requested",
}

@@example(
  RulesBundle,
  #{
    profile_sha256: "5d6b2c1f0a9e8d7c6b5a49382716f5e4d3c2b1a09f8e7d6c5b4a392817f6e5d4",
    checker: #{
      engine: "benchhand-celcheck",
      version: "0.1.0",
      cel_go: "v0.33.4",
    },
    rule_list: #{
      file: "checks_by_iteration.cel.toml",
      source_sha256: "9a1f3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a",
      scope: "rule_list.checks_by_iteration",
      kind: "checks_by_iteration",
      output_type: "list(string)",
    },
    output: #{
      payload: "CjB0eXBlLmdvb2dsZWFwaXMuY29tL2NlbC5leHByLkNoZWNrZWRFeHBy",
      sha256: "3e2d1c0b9a8f7e6d5c4b3a291807f6e5d4c3b2a1908f7e6d5c4b3a2918070f6e",
    },
  }
);
@@example(
  RulesBundle,
  #{
    profile_sha256: "5d6b2c1f0a9e8d7c6b5a49382716f5e4d3c2b1a09f8e7d6c5b4a392817f6e5d4",
    checker: #{
      engine: "benchhand-celcheck",
      version: "0.1.0",
      cel_go: "v0.33.4",
    },
    rule_list: #{
      file: "fixture/dispatch.cel.toml",
      source_sha256: "1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a9a1f3c5e7b9d1f3a5c7e9b1d3f5a7c9e",
      scope: "rule_list.dispatch",
      kind: "dispatch",
      output_type: "string",
    },
    output: #{
      payload: "CjB0eXBlLmdvb2dsZWFwaXMuY29tL2NlbC5leHByLkNoZWNrZWRFeHBy",
      sha256: "3e2d1c0b9a8f7e6d5c4b3a291807f6e5d4c3b2a1908f7e6d5c4b3a2918070f6e",
    },
    explanation: #{
      payload: "CjB0eXBlLmdvb2dsZWFwaXMuY29tL2NlbC5leHByLkNoZWNrZWRFeHByEgA=",
      sha256: "7f6e5d4c3b2a1908f7e6d5c4b3a2918070f6e3e2d1c0b9a8f7e6d5c4b3a29180",
    },
  }
);
@@example(
  RuleListCompile,
  #{
    file: "fixture/dispatch.cel.toml",
    reason: "source_changed",
    bundle: "rules/fixture/dispatch.celbundle.json",
    sha256: "c4b3a2918070f6e3e2d1c0b9a8f7e6d5c4b3a29180f6e5d4c3b2a1908f7e6d5c",
  }
);
