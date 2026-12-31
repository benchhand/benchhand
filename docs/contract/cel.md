# CEL rules pipeline

Status: `cel/scope`, `cel/profile` and `cel/bundle` are provisional, version `0.1.0`. `cel/settings` is removed (M5.7h, bead `bhn-dvcjf.7`). Phase 2 builds the generator targets, the compile tool and the host's loader on them (spec 002). Decisions: [ADR-0014](../adr/0014-flow-rules-cel.md), [ADR-0017](../adr/0017-contracts.md), [ADR-0020](../adr/0020-cel-rule-pipeline.md), [ADR-0024](../adr/0024-settings-tunable-limits.md). Sources: [`contracts/cel/scope.tsp`](../../contracts/cel/scope.tsp), [`contracts/cel/profile.tsp`](../../contracts/cel/profile.tsp) and [`contracts/cel/bundle.tsp`](../../contracts/cel/bundle.tsp). Reference: [scope](generated/cel/scope.md), [profile](generated/cel/profile.md) and [bundle](generated/cel/bundle.md).

Every CEL expression is checked against the environment of its scope. A standalone expression, such as a gate's `requires` or an edge guard, is checked at load by cel-expr-python. A rule list, a `<name>.cel.toml` file (the gate machinery's `*.celpolicy` YAML lists, described in [flow](flow.md#rule-lists), go in M5.7e), is compiled before load by the pinned cel-go tool into a bundle (ADR-0020).

## The rule-scope file

`contracts/cel/scopes.yaml` declares every rule scope, in the shape of `Cel.Scope.RuleScopeFile`. Its `profile` holds the settings that every scope shares: the enabled extensions, the checker options, the checkers of record and the container. Each entry of `scopes` names one scope and gives:

- the slot it types;
- its variables, each a schema `$id` and a JSON Pointer to one node of that schema;
- the fields it leaves out, each a variable and a dotted field path.

The generator validates the file against the contract before it reads any scope.

The generator then walks every schema node each scope reaches and types it by ADR-0020's table (`tools/gen/contracts_gen/cel_scopes.py`). It refuses a scope with `cel.scope.not_structural`, naming the schema location and the reason, when a node has more than one shape. It also refuses one that the descriptor set can't hold or that ProtoJSON can't read:

- a list or map of lists or maps, which has no proto3 field type;
- a list or map of nullable scalars, because ProtoJSON can't read a `null` inside one;
- after the omissions, contracts that import each other in a cycle; the finding names every contract and field of the cycle. A message that reaches itself within one contract is legal;
- after the omissions, two fields of one message with the same JSON name, such as `foo_bar` and `fooBar`; the finding names both fields.

A `oneOf` or `anyOf` whose every branch is `type: string` is a plain `string`. Only `format`, `pattern`, `minLength`, `maxLength` and `not` may tell the branches apart, besides annotations such as `description` or an `x-*` keyword. A `not` subschema is held to the same list. Each branch may sit behind a `$ref` chain whose links hold only those keywords. Examples are `record/product`'s `basis_item_name` and the `producer.bundle` of `record/manufacturing-findings`. The validator keeps the branch constraints. Any other keyword refuses the union: an `allOf`, an `enum` or another JSON type in a branch, or an object branch ([ADR-0020, amended 2026-12-01](../adr/0020-cel-rule-pipeline.md#structural-scopes)).

## Descriptor sets

For each scope the generator writes one `.proto` file per contract the scope reaches into the scope's own build tree, `benchhand_contracts/cel/proto/<scope>/`. It compiles them with the pinned `buf` into `benchhand_contracts/cel/<scope>.binpb`. Each message holds only the fields its scope keeps, so two scopes that omit different fields of one node give two projections. A scope that reaches no message has the empty descriptor set, zero bytes. A descriptor set that uses a nullable scalar bundles `google/protobuf/wrappers.proto`, which is under protobuf's BSD-3-Clause licence. No shipped scope uses one. A test fails if a packaged descriptor set holds a `google/protobuf/` file, because that file needs its attribution in `NOTICE` and `REUSE.toml`.

## The environment profile manifest

For each scope the generator writes `benchhand_contracts/cel/<scope>.profile.json`, in the shape of `Cel.Profile.EnvironmentProfile`, beside the scope's descriptor set. Nobody writes a manifest by hand. Every engine builds its environment from it:

- `descriptor_set` names the descriptor-set file and its SHA-256. The host and the tool each hash the bytes they loaded and refuse a mismatch.
- `variables` gives each activation variable its CEL type.
- `extensions` lists the enabled extensions at their versions. `bindings` isn't one of the names, so no profile can enable it.
- `options` sets `cross_type_numeric_comparisons` and `homogeneous_aggregate_literals`, both `false`.
- `checkers_of_record` lists the checkers whose bundles the host may run. The compile tool's entry also names its cel-go version.

The profile digest is the SHA-256 of the manifest's RFC 8785 bytes. The manifest doesn't store it, and each adapter computes it.

Beside the manifest the generator writes `benchhand_contracts/cel/<scope>.declaration.json`. This file holds the scope's entry of the scope file in the shape of `Cel.Scope.ScopeDeclaration`: each variable's schema `$id` and pointer, and the scope's omissions. The host reads it the way it reads the manifest, and only from the installed distribution: no argument points it at another folder. It validates each activation variable against the schema node the file names (spec 002, FR-027), so no caller can hand it another node. The file isn't part of the manifest, so it changes no profile digest. `task contracts-drift` compares it with the scope file, as it does every generated file.

Declarations are trusted installed-wheel data. Generation and the drift check keep them consistent with the scope file. The profile digest doesn't cover them, so it neither authenticates their contents nor detects one replaced after install (spec 003, FR-063).

`Cel.Profile` also defines `ScopeName` and `VariableName`, which the scope file and the bundle refer to. Contracts don't refer to each other in a cycle, because datamodel-codegen generates wrong models from a cross-file reference cycle. The generator refuses such a cycle between definitions of two schemas before it runs datamodel-codegen, naming both schemas.

## Rules bundles

Each rule list has its own bundle, in the shape of `Cel.Bundle.RulesBundle`:

- A bundle of one of benchhand's own lists, of a policy provider's, or of a project's is `<stem>.celbundle.json` beside `<stem>.cel.toml`.
- A project's own lists live under `rules/` (design-v8.7 section 1), and `benchhand rules compile` writes each bundle beside its list. A flow condition reads a list's output as `rules.outputs.<name>` ([ADR-0033](../adr/0033-flow-rule-outputs-spelling.md)).
- `tools/celcheck` reads a list as TOML. It turns the document into the YAML node tree that cel-go's policy parser reads, keeps each node's TOML line and column, and gives every finding of a bad list the line of the TOML.

A bundle isn't signed: there is no MAC and no per-user key (ADR-0026). The host's project compile is `benchhand_core.cel.compile.compile_rule_list`. It runs only a trusted `benchhand-celcheck`: the installed distribution's (benchhand depends on it wherever a wheel ships: Linux on x86-64 and arm64, macOS on Apple silicon), else the development build that `BENCHHAND_CELCHECK` selects (an absolute path to a regular file outside the project). It runs the tool's `version` against the manifest's checkers of record, then the tool's `compile` on the list's bytes, which the host read once and passes on standard input. The tool publishes the bundle whole under `.benchhand/rules/`, and the host refuses a compile that passes the fixed time or output bound, with no bundle evaluated.

A bundle's identity is its `profile_sha256`, its `checker` and the `sha256` of each payload. Only the compile tool writes a bundle, so its `checker` is always `benchhand-celcheck`, with the tool's version and its cel-go version. `rule_list` names the list it was compiled from. `file` is the list's path relative to its origin's root, which is benchhand's package data, the provider's package folder, or `design/rules/` for a project's list. `rule_list` also records the SHA-256 of the list's exact source bytes, the scope, the kind and the output type. `output` holds the list's checked expression. `explanation` is present when every choice of the list has one. Each payload is the base64 of a `google.protobuf.Any` that holds a `cel.expr.CheckedExpr`.

The host refuses a missing, stale or tampered bundle of benchhand's lists or a provider's. For a project's list it compiles the list once and reports the compile as a `RuleListCompile`: the list, the bundle written, the bundle's SHA-256 and the reason. The reasons are:

- `missing`, `untrusted` and `malformed`;
- `wrong_list`;
- `profile_changed`, `checker_changed` and `source_changed`;
- `payload_mismatch`;
- `requested`, for a compile that `benchhand rules compile` asked for.

Spec 001's load report and spec 009's `rules.compile` payload carry it.

## Loading and evaluating a list

`benchhand_core.cel.rule_lists.load_rule_lists` loads lists through `load_bundle` and returns one `RuleLoadReport`, a refused load too: the lists loaded, each `RuleListCompile`, the findings of the refusal, every file read (once, through the caller's step-interface opener when it gives one; the packaged manifest, descriptor set and declaration included) and every bundle written, each by its spec 011 root (`package`, `provider` or the project) and relative path, and the providers whose lists were applied. The adapter neither stamps nor audits. `evaluate_rule_list` gives a `RuleListResult`: the value, the explanation's text on the same activation (bounded to 1 KiB, control characters escaped, the one place an activation value may show) and the list's own unknown finding at the list's path: `cel.eval.unknown` with no value for a failed evaluation, `cel.dispatch.unknown` with the value `"unknown"` for a dispatch with no handler, whose message is the explanation's text when there is one. The output and the explanation run on one activation, typed once by `CelHost.prepare`. A list that isn't there refuses the load with `cel.path.outside_root`, and the report keeps what was read before it. Spec 001's merge decides what falls through.

## Design-parameter rules

A part's `parameter_rules` (`record/part` 2.1.0) hold the rules across its design parameters, each a `condition` and a `message` (spec 002, FR-044; lead decision 002-Q2). There is no fifth rule-list kind. `benchhand_core.cel.parameters.check_parameter_rules` checks each condition in the `part.design_parameters` scope like a standalone expression, with a `bool` output and the presence lint. Its one variable, `part`, holds the part's `parameters` with each `default`, `min` and `max` in its dimension's canonical unit (`record/units.py`, `to_canonical`), so a rule writes its literals in canonical units, millimetres for a length and degrees for an angle. `benchhand_core.cel.dimensions` then walks the checked expression with each quantity's dimension: a comparison, a sum or a difference of two values of different dimensions refuses the load with `cel.parameters.dimension_mismatch`, naming the parameters of both sides. A product adds the exponents and a quotient subtracts them, and a parameter read by a computed name matches no dimension, so the check refuses rather than passes. The check follows a parameter's dimension only from a read of `part.parameters.<name>` used directly, as an operand of a comparison or arithmetic or as an argument of a function whose result the check types, such as `int`, `double`, `math.abs` or `math.greatest`. A rule that puts a parameter's value in an item of a list, a key or value of a map, a field of a message or the range of a comprehension, or that uses `part` or `part.parameters` anywhere else that gives a value to read from, such as a branch of `?:`, refuses the load with `cel.parameters.unresolved_read`, whose action says to use a parameter's value directly; don't put it in a list, map or message. A read by a computed name, `has()`, `in`, `size()` and a comprehension over the parameters' names stay allowed. A rule that doesn't check refuses the load with the checker's issue. A rule that holds gives nothing. A false rule gives an error `cel.parameters.rule_failed` with the rule's message, bounded to 1 KiB with its control characters escaped, and the names of the parameters it reads, never their values (FR-049); the load goes on. A rule that can't be decided gives `cel.eval.unknown`. Each finding is at the part's file, pointer `/parameter_rules/<rule>/condition`, and names the part and the rule.

## CEL settings

No contract holds CEL settings. `cel/settings` 0.4.0 held only the optional `celcheck_path`, which no `benchhand.toml` composed and no code read, so M5.7h removed it (bead `bhn-dvcjf.7`; [archived history](versions/cel/settings.md)). A development build of the compile tool is selected with the environment variable `BENCHHAND_CELCHECK`. The bounds of the pipeline are fixed constants in `benchhand_core.cel.limits` (spec 002, FR-048 and FR-049), and `benchhand.toml` holds no `cel` table. Version `0.3.0` removed `CelLimits`; the migration note is in [versioning](versioning.md).
