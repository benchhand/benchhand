<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: CEL rules pipeline

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

The one source of each shape is its TypeSpec file under `contracts/cel/` (ADR-0017), and the tables give the fields
in prose. The pydantic models, the TypeScript types, the Go structs of research R7 and the reference pages are
generated from it. Each contract is new and provisional at `0.1.0` (FR-011). `Sha256` is `Provider.Protocol.Sha256`,
as spec 011's stamp uses it.

## Rule-scope file

Source: `contracts/cel/scope.tsp`, namespace `Cel.Scope`, root `RuleScopeFile`. One instance exists, at
`contracts/cel/scopes.yaml` (FR-014, FR-043).

| Model | Fields | Rules | FR |
| --- | --- | --- | --- |
| `RuleScopeFile` | `profile`, `scopes` | sealed; `scopes` has at least one entry, each name once | FR-014, FR-043 |
| `ProfileSettings` | `extensions`, a list of `Cel.Profile.Extension`; `options`, a `Cel.Profile.CheckerOptions`; `checkers_of_record`, a list of `Cel.Profile.Checker`; `container`, a string that may be empty | shared by every scope; `checkers_of_record` has at least one entry | FR-007, FR-008 |
| `ScopeDeclaration` | `name` (a `Cel.Profile.ScopeName`); `slot` (`ScopeSlot`); `variables`, a list of `ScopeVariable`; `omit`, a list of `OmittedField` | at least one variable, each name once | FR-001, FR-002, FR-044 |
| `ScopeVariable` | `name`, a `Cel.Profile.VariableName`; `schema`, the published schema's `$id`; `pointer`, a JSON Pointer into it | the generator refuses a pointer that resolves to nothing | FR-001, FR-003 |
| `OmittedField` | `variable`, the name of a variable of the scope; `path`, a dotted field path below it | the generator refuses a path that names no field | FR-001 |
| `ScopeSlot` | union: `gate_requirement`, `edge_guard`, `void_scope`, `stage_check`, `approval_scope_selector`, `checks_by_iteration`, `dispatch`, `fidelity`, `rigor`, `design_parameters` | each standalone slot has a `bool` output type, and each rule-list slot the type of `flow/rules`' table | FR-002, FR-018, FR-044 |

**Validation**: the generator validates the file against the contract first, and refuses a file that fails with a
named finding before it reads any scope (FR-043).

## Environment profile manifest

Source: `contracts/cel/profile.tsp`, namespace `Cel.Profile`, root `EnvironmentProfile`. One instance per scope,
`benchhand_contracts/cel/<scope>.profile.json`, written only by the generator (FR-006). `Cel.Profile` also owns
`ScopeName` and `VariableName`, which `Cel.Scope` and `Cel.Bundle` use: contracts must not reference each other
across files in a cycle, because datamodel-codegen breaks on that.

| Model | Fields | Rules | FR |
| --- | --- | --- | --- |
| `EnvironmentProfile` | `manifest_version` (the integer `1`), `name` (a `ScopeName`), `descriptor_set`, `variables`, `extensions`, `options`, `checkers_of_record` and `container` | sealed, with no float, no non-ASCII string and no integer beyond ±(2^53 - 1) | FR-007, FR-009 |
| `DescriptorSetRef` | `file`, the descriptor set's file name beside the manifest; `sha256` | the host and the tool hash the bytes they loaded and refuse a mismatch | FR-015, FR-023 |
| `VariableDeclaration` | `name`; `type`, a CEL type name: a `PrimitiveType` (`bool`, `int`, `uint`, `double`, `string`, `bytes`, `duration`, `timestamp`, `null_type` or `dyn`), or a `MessageTypeName`, the fully qualified name of a message of the descriptor set | each name once; the schema checks a message name's form, and the generator that it names a message of the descriptor set | FR-007 |
| `Extension` | `name`, one of `math`, `optional`, `lists`, `sets`, `strings` and `encoders`; `version`, an integer in cel-go's numbering | `bindings` isn't a value, so no profile can enable it | FR-008, FR-016 |
| `CheckerOptions` | `cross_type_numeric_comparisons` and `homogeneous_aggregate_literals`, each the literal `false` | sealed | FR-007 |
| `Checker` | `engine`, `benchhand-celcheck` or `cel-expr-python`; `version`; `cel_go`, the cel-go module version, required when the engine is `benchhand-celcheck` and absent otherwise | a bundle's checker must equal one of the manifest's | FR-012, FR-024 |
| `ScopeName` | scalar, `^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$`, for example `flow.gate` or `rule_list.dispatch` | also the file stem of its outputs | FR-006 |
| `VariableName` | scalar, `^[A-Za-z_][A-Za-z0-9_]*$`, and not a reserved word of CEL | the name of an activation variable | FR-001, FR-007 |

**Profile digest**: the SHA-256 of the manifest's RFC 8785 bytes (FR-009). It isn't stored in the manifest; each
adapter computes it. The test vector under `tests/fixtures/cel/jcs-vector/` fixes one manifest, its canonical bytes
and its digest (FR-010).

**State**: a manifest changes only when the generator runs. A change to anything it holds, the descriptor-set hash
included, changes the digest, and every bundle compiled against the old digest is then stale.

## Rules bundle

Source: `contracts/cel/bundle.tsp`, namespace `Cel.Bundle`, root `RulesBundle`. One instance per rule list, at
`<stem>.celbundle.json` beside `<stem>.celpolicy` for benchhand's and a provider's lists, and at
`.benchhand/rules/<path under design/rules>/<stem>.celbundle.json` for a project's list (FR-012, FR-013, lead
decision 002-Q1, research R8). A bundle carries no MAC and no per-user key: the host uses it when its recorded
source and profile digests match (the profile digest already binds the descriptor set), and otherwise treats it as stale
(FR-045; ADR-0026). Earlier text kept a
`<stem>.celbundle.mac` file and a per-user key beside each project bundle. Those are gone.

| Model | Fields | Rules | FR |
| --- | --- | --- | --- |
| `RulesBundle` | `profile_sha256`, `checker` (a `BundleChecker`: `engine` the literal `benchhand-celcheck`, `version` and `cel_go`, all required), `rule_list`, `output` and an optional `explanation` | sealed. Its identity is `profile_sha256`, `checker` and each payload's `sha256` | FR-012, FR-020 |
| `CompiledRuleList` | `file` (the list's path relative to its origin's root: benchhand's package data, the provider's package folder, or `design/rules/` for a project's list, whose bundle is under `.benchhand/rules/`), `source_sha256` (over the list's exact bytes), `scope` (a `Cel.Profile.ScopeName`), `kind` (one of the four kinds of `flow/rules`) and `output_type` (`string` or `list(string)`) | `output_type` is the kind's slot type; the host compares `file` with the list it is loading (FR-045) | FR-012, FR-018, FR-045 |
| `CompiledExpression` | `payload`, base64 bytes of a `google.protobuf.Any` holding a `cel.expr.CheckedExpr`; `sha256`, over the decoded bytes | `explanation` is present exactly when every choice of the list has one, and its checked type is `string` | FR-012, FR-019, FR-029 |
| `RuleListCompile` | `file`, the list compiled; `reason`, one of `missing`, `malformed`, `wrong_list`, `profile_changed`, `checker_changed`, `source_changed`, `payload_mismatch` and `requested`; `bundle`, the file written; `sha256`, over the bundle's bytes | one per compile: the host's during a load, or one that `benchhand rules compile` asked for (`requested`) | FR-040, SC-010; spec 009, FR-056 |

**How the host judges a bundle** (FR-024, FR-045, research R12), in this order. Every step before the last reads
only the bundle's JSON and the base64-decoded payload bytes, and no payload is deserialized before it:

```text
no file at the origin's bundle path    -> missing
file past its size bound               -> read stops; project bundle: malformed (rebuilt once),
                                          benchhand or provider bundle: refused, cel.limit.exceeded
fails Cel.Bundle, a payload not base64 -> malformed
rule_list names another list path,
  scope, kind or output type           -> wrong_list
profile_sha256 != the computed digest  -> stale (profile_changed)
checker not in checkers_of_record      -> stale (checker_changed)
source_sha256 != sha256(list bytes)    -> stale (source_changed)
a payload's sha256 != sha256(decoded)  -> payload_mismatch
a payload isn't a CheckedExpr          -> malformed
otherwise                              -> valid
```

For benchhand's own lists and a provider's, every result but `valid` refuses the load. For a project's list, it
triggers one compile and gives one `RuleListCompile` (FR-040); an oversized project bundle stops the read, is judged
`malformed` and is rebuilt once, never refused. An oversized benchhand or provider bundle is refused with
`cel.limit.exceeded`. This is FR-045's one recovery table: `missing`, `malformed`, `wrong_list`, each stale reason
and `payload_mismatch` recompile a project's list and refuse benchhand's or a provider's. A descriptor set that differs
from the manifest is not a bundle result: it refuses the load for every origin, with the reinstall action.

## Host values (Python, not contracts)

These are in-process types of `benchhand_core.cel`. They hold contract models and findings and copy no shape.

| Type | Holds | FR |
| --- | --- | --- |
| `LoadedScope` | the manifest model, the descriptor pool, the `cel.Env`, the profile digest | FR-023, FR-024 |
| `CheckResult` | the findings, each with its line and column; the checked output type; the checked program when there are no errors | FR-026, FR-031 |
| `RuleListSource` | the list's path, its kind, and its origin: `benchhand`, `provider` or `project` | FR-024, FR-039, FR-040 |
| `LoadedRuleList` | the source, the verified bundle model, and the output and explanation programs | FR-025 |
| `RuleListResult` | the value; the explanation text when the list has one; an `unknown` finding when evaluation failed or a dispatch gave `"unknown"` | FR-028 to FR-030 |
| `RuleLoadReport` | the loaded lists, the `RuleListCompile` entries, the findings, every file the load read (each read once, through spec 011's step-interface handle in a tool call) or wrote by its spec 011 root and relative path, and the providers applied; returned on a refused load too, with the inputs read before the refusal | FR-040, FR-050; spec 011, FR-065 and checklist item 8 |

## CEL settings

Source: `contracts/cel/settings.tsp`, namespace `Cel.Settings`, root `CelSettings`: the `cel` table of the user's
`benchhand.toml`, which spec 009 composed once (its FR-062). `benchhand.toml` holds no `cel` table now (security cut S25), and FR-048 fixes every bound as a constant in code. *Superseded by ADR-0026 and S25: the earlier rules made the bounds settings.*

| Model | Fields | Rules | FR |
| --- | --- | --- | --- |
| `CelSettings` | an optional `celcheck_path`. *Superseded by ADR-0026 and S25: `compile_timeout_seconds`, `max_source_bytes`, `max_artifact_bytes`, `max_json_depth`, `max_expression_depth`, `max_output_bytes`, `max_error_bytes` and `max_authored_text_bytes` are fixed constants (FR-048), not fields* | sealed; `celcheck_path` an absolute path, never set by a project's file; the host never reads `celcheck_path`. When no wheel is installed, `BENCHHAND_CELCHECK` selects a development build (FR-047) | FR-047, FR-048, FR-052 |


## Finding codes

Every refusal and every unknown result is a `Common.Finding` (spec 008) with a stable code. The finding names the
file, and the line and column where they apply (SC-009).

| Code | When | FR |
| --- | --- | --- |
| `cel.scope.file_invalid` | the scope file fails its contract | FR-043 |
| `cel.scope.not_structural` | a reachable node has more than one shape; the message names the path and the reason | FR-003 |
| `cel.profile.not_canonical` | a manifest holds a float, a non-ASCII string or an integer beyond 2^53 - 1 | FR-009 |
| `cel.profile.unknown_type` | a variable declaration's type is neither a CEL primitive nor a message of the scope's descriptor set, as when the variable's node types as a list, a map or a nullable scalar; the message names the variable, and the type only when it has a message name's form | FR-007 |
| `cel.profile.invalid` | a packaged manifest or descriptor set that is missing, isn't JSON, fails `Cel.Profile`, names another scope, or doesn't load; the action is reinstalling benchhand | FR-023, FR-024 |
| `cel.descriptor_set.mismatch` | the loaded bytes differ from the manifest's SHA-256 | FR-015, FR-023 |
| `cel.extension.unsupported` | an extension version outside the engine's inventory | FR-016, FR-023 |
| `cel.option.unsupported` | an option the engine can't set | FR-016, FR-023 |
| `cel.check.failed` | a type-check issue, one finding per issue | FR-026 |
| `cel.check.output_type` | a standalone expression whose output type isn't its slot's | FR-026 |
| `cel.presence.unguarded` and `cel.presence.has_on_required` | the two refusals of the presence lint | FR-031 |
| `cel.policy.excluded_feature`, `cel.policy.slot_type` and `cel.policy.explanation` | the compile tool's profile refusals | FR-017 to FR-019 |
| `cel.bundle.missing`, `cel.bundle.stale` and `cel.bundle.payload_mismatch` | a bundle refused at load; the action names `benchhand rules compile` | FR-024 |
| `cel.bundle.malformed` and `cel.bundle.wrong_list` | a bundle that fails its contract, holds a payload that isn't base64, or holds one that isn't a `CheckedExpr` once every other check passed; and one bound to another list path, scope, kind or output type; refused for benchhand and a provider, recompiled for a project | FR-045 |
| `cel.path.outside_root` | a path that resolves outside its origin's root, or a file that isn't regular | FR-046 |
| `cel.limit.exceeded` and `cel.compile.timeout` | a source, bundle, manifest, descriptor set, nesting depth or compile output past its bound, and a compile past its time | FR-048 |
| `cel.activation.unrepresentable` | an activation value its typed message can't hold, such as an integer outside 64 bits | FR-051 |
| `cel.parameters.dimension_mismatch` and `cel.parameters.rule_failed` | a design-parameter rule over two dimensions, refused at load; a rule whose condition is `false`, with the rule's message | FR-044 |
| `cel.parameters.unresolved_read` | a design-parameter rule that puts a parameter's value in a list, a map or a message, or uses `part` or `part.parameters` where the dimension check can't follow its reads, refused at load: use a parameter's value directly | FR-044 |
| `infra.celcheck.missing` and `infra.celcheck.version` | no installed tool and no explicitly selected build, with both ways to select one named; or a version that isn't a checker of record. The codes are spec 009's (its research R9) | FR-040, FR-047; spec 009, FR-045 |
| `cel.compile.failed` | a project list that doesn't compile | FR-040 |
| `cel.activation.invalid` | an activation that its schema refuses | FR-027 |
| `cel.eval.unknown` | an evaluation that failed; coverage UNKNOWN | FR-028 |
| `cel.dispatch.unknown` | a dispatch list that gave `"unknown"`; coverage UNKNOWN, with the explanation's text when there is one | FR-029, FR-030 |
| `cel.conformance.extension_failed` | an enabled extension that fails its cases on one engine | FR-042 |
