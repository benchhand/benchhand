<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: CEL rules pipeline

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

The spike in `research/cel-neutral/` (its `REPORT.md`, `gen/`, `go/` and `py/`) measured most of what follows. A
decision that rests on a probe made for this plan says so, with the command's result.

## R1. Where the code lives

- **Decision**:
  - The host side is a module, `benchhand_core.cel`, in `benchhand-core`.
  - The generator targets are new modules of `tools/gen/contracts_gen/`.
  - The compile tool is a Go module in `tools/celcheck/`, as ADR-0020 and the design plan (`docs/design-plan.md:94`)
    name it.
  - The generated descriptor sets, manifests and env YAML are package data of `benchhand-contracts`, under
    `benchhand_contracts/cel/`, next to the schemas they come from.
- **Rationale**: the package description of `benchhand-core` already names the flow engine and the record service
  (`packages/benchhand-core/pyproject.toml:6`), and spec 001's engine calls the adapter in-process. The profiles
  are derived from the published schemas, which `benchhand-contracts` already ships, so the host and the compile
  tool read the same files from an installed wheel.
- **Alternatives**: a `benchhand-cel` package (rejected: nothing but core would depend on it); the profiles under
  `benchhand_core` (rejected: they are generated from the contracts, and every other generated output sits in
  `benchhand-contracts`).

## R2. The three contracts

- **Decision**: a new folder `contracts/cel/` with three files, each provisional at `0.1.0` (FR-011):
  - `scope.tsp`, namespace `Cel.Scope`, root `RuleScopeFile`;
  - `profile.tsp`, namespace `Cel.Profile`, root `EnvironmentProfile`;
  - `bundle.tsp`, namespace `Cel.Bundle`, root `RulesBundle`, with `RuleListCompile`, the record of one host
    compile.
- **Rationale**: the existing `common/cel` holds only the expression scalar, which every CEL field refers to by
  `$ref` (`contracts/common/cel.tsp:13`). Adding these models there would put three versioned shapes behind one
  version number. `flow/rules` describes a rule-list file, while a profile also types standalone expressions and
  the design-parameter scope (FR-044), so it isn't a flow shape.
  - `RuleListCompile` is what FR-040's report says about each compile. Spec 001's load result and spec 009's
    `rules.compile` payload both carry it, so it needs one source (constitution II).
- **Alternatives**: one `cel/pipeline.tsp` with every model (rejected: a bundle change would bump the scope file's
  version too).

## R3. The scope file

- **Decision**: one file, `contracts/cel/scopes.yaml`, validated against `Cel.Scope.RuleScopeFile` before the
  generator reads a scope (FR-014, FR-043). It holds:
  - the profile settings that every scope shares: the extensions, the options, the checkers of record and the
    container;
  - the scopes, each with its name, the slot it types, its variables and its omitted fields.

  A variable points at a schema node as the published schema's `$id` plus a JSON Pointer. An omitted field is a
  path relative to its variable.
- **Rationale**: the owner chose a scope file beside the contracts (spec, Clarifications). The spike's
  `research/cel-neutral/scopes.yaml` has this form, and its generator reproduced every output from it. The
  generator walks the published schema, so a variable names a node by its schema's `$id` and a pointer.
- **The checkers of record** name the pinned cel-go and tool versions and the pinned `cel-expr-python` version.
  A contract test holds them equal to `tools/celcheck/go.mod`, the tool's version constant and `uv.lock`, so a
  version bump that forgets the scope file fails CI.

## R4. Descriptor sets

- **Decision**:
  - The generator writes one `.proto` file per contract that a scope reaches, and then one FileDescriptorSet per
    scope, `<scope>.binpb`, with `buf build --exclude-source-info`.
  - `buf` is pinned in `mise.toml` and checksummed in `mise.lock`, like `d2`.
  - The `.proto` files are committed next to the descriptor sets and are under the drift check, so a review reads
    a type change as text.
- **Rationale**: ADR-0020 has the generator write `.proto` files and compile them. The spike's `buf build`
  reproduced its descriptor set byte for byte from an empty directory ("The type pipeline", step 4).
  - One descriptor set per scope keeps the staleness local: a contract change makes only the bundles stale whose
    scope reaches it (spec, Edge Cases).
  - The generator refuses to run with any other `buf` version, as it does for D2
    (`tools/gen/contracts_gen/domain_d2.py`, `D2_VERSION`), because the descriptor-set bytes are committed.
- **Alternatives**: `protoc` from `grpcio-tools` (workable, but unmeasured for byte-stable output); building
  `FileDescriptorProto` messages directly in Python (rejected: ADR-0020 names `.proto` files, and no review could
  read the result).

## R5. The first profile's extension versions

- **Decision**: the scope file enables `math` 2, `optional` 2, `lists` 2 and `sets` 0, in cel-go's numbering.
  B4 confirms that the pinned cel-go implements each version, and the conformance run proves each on both engines
  (FR-042).
- **Facts** (probe on `cel-expr-python` 0.1.4 for this plan, building an environment from env YAML that enables
  one extension at each version from 0 to 4 and evaluating that extension's functions):
  - `math`: version 2 runs `greatest`, `sqrt` and `isNaN`; version 1 lacks `sqrt`; versions 3 and 4 run none.
  - `optional`: versions 0 to 2 run `optional.of` and `.?`; 3 and 4 run none.
  - `lists`: version 2 runs `sort`, `slice`, `flatten`, `lists.range` and `distinct`; 3 and 4 run none.
  - `sets`: version 0 runs `contains` and `intersects`; 1 and higher run none.
  - For a version it lacks, `cel-expr-python` builds the environment without an error and the functions are
    missing. So the adapter's own inventory is required (FR-023), as ADR-0020 says of cel-go.
- **Rationale**: FR-008 takes each extension at a version that both engines implement. The highest such version
  gives the rules the most functions.
- **Alternatives**: lower versions (rejected: `math` 1 lacks the functions a rule over measured values is likely to
  use).

## R6. The canonical JSON and the digest

- **Decision**:
  - The host computes the profile digest with spec 011's `benchhand_core.middleware.digest` (RFC 8785 and
    SHA-256). That plan's file tree says the module is shared with this spec.
  - The Go tool uses `github.com/cyberphone/json-canonicalization`, the RFC author's implementation, pinned in
    `go.mod`.
  - The generator refuses a manifest with a float, a non-ASCII string or an integer beyond 2^53 - 1 in either sign
    (FR-009).
  - The test vector is committed data under `tests/fixtures/cel/jcs-vector/`: a manifest, its canonical bytes and
    its digest (FR-010). The Go tests and the host tests both read it.
- **Rationale**: one canonical-JSON implementation in the core, and RFC 8785 as the norm on each side. The vector
  is committed data that both adapters must reproduce, so neither can agree with itself by construction.
- **Stub**: none. Spec 011's `digest.py` merged before this spec's digest task (`bhn-nsw`), so
  `benchhand_core.cel.profile` calls `middleware.digest` directly and no private `_canonical_json` was written. The
  planned swap (`bhn-wht9`) isn't needed.

## R7. Go types from the contracts

- **Decision**: a `contracts_gen` target writes Go structs for the contracts that the tool reads or writes:
  `Cel.Scope` (for its tests), `Cel.Profile`, `Cel.Bundle` and `Common.Finding`. They are written into
  `tools/celcheck/internal/contracts/` and are under the drift check. The target handles only the keywords those
  contracts use (objects, strings, integers, booleans, arrays, base64 bytes and string enums), and refuses any
  other.
- **Rationale**: constitution II says nobody hand-writes a copy of a shape. It names Python and TypeScript because
  those were the languages, and a Go struct copied by hand would drift the same way.
- **Alternatives**: `go-jsonschema` as a Go tool (rejected for now: its handling of 2020-12 `$defs` across files is
  untested); decoding into `map[string]any` (rejected: the shape is then implicit in the code that reads it).

## R8. The bundle file

*Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md) where it describes a bundle MAC, a per-user key, `untrusted` or `cel.bundle.key_unavailable`. A bundle is used when its source and profile digests match (FR-045; the profile digest binds the descriptor set), and is otherwise stale, malformed or bound to another list. The text below stays as history.*

- **Decision**:
  - A list `<stem>.celpolicy` has its bundle `<stem>.celbundle.json` in the same folder (FR-013). The bundle
    contract states the rule.
  - The payloads, each a `google.protobuf.Any` holding a `cel.expr.CheckedExpr`, are base64 strings in the
    bundle (TypeSpec `bytes`).
  - Each payload's SHA-256 is taken over its decoded bytes.
  - The bundle names its list by file name only. A bundle moved away from its list is then missing, never valid
    for another list.
- **Rationale**: one bundle per list beside the list is the owner's choice (spec, Clarifications). The spike wrote
  separate `.binpb` payload files beside a `bundle.json`. With a bundle per list, that would be three files per
  list.
- **Alternatives**: separate payload files (rejected: more files to keep together, and nothing gained).

## R9. The host adapter on `cel-expr-python`

- **Decision**:
  - `CelHost` builds each scope's environment from its manifest: a `DescriptorPool` from the verified
    descriptor-set bytes, and `cel.NewEnv(descriptor_pool=..., config=cel.NewEnvConfigFromYaml(...))` with the
    YAML text built in memory from the manifest. It never reads the generated env YAML.
  - It deserializes a bundle payload with `Env.deserialize`, and an activation enters through
    `json_format.ParseDict(..., ignore_unknown_fields=True)`.
  - The extension inventory is a table in the adapter.
  - `cel-expr-python`'s `Options` exposes only `enable_pratt_parser` (probe). The adapter therefore refuses a
    manifest option that differs from what cel-cpp does without one. The conformance cases prove that cel-cpp
    compares across numeric types and mixed literals as the two `false` options say.
  - `cel-expr-python==0.1.4` moves from the dev group to a runtime dependency of `benchhand-core`, and `protobuf`
    joins it, pinned. `tests/test_package_licences.py` checks both.
- **Rationale**: the spike's `py/typed_demo.py` ran this path, cel-go's CheckedExprs included. Spec 001's plan
  (research R6) expects the dependency to become a runtime one.
- **Probe** (this plan): `Expression.serialize()` returns a `google.protobuf.Any` of `cel.expr.CheckedExpr`.

## R10. The presence lint

- **Decision**: the lint has two implementations over the checked AST, with one case file:
  - Go, in the compile tool, for rule-list sources. FR-041 puts the lint inside the one compile operation.
  - Python, in `CelHost.check`, for standalone expressions at load. The host parses the CheckedExpr bytes with
    `protobuf` against the `cel.expr` messages. Their `.proto` files come from cel-spec (Apache-2.0), vendored
    under `tools/gen/contracts_gen/cel_expr/` with their licence and compiled by the generator into
    `benchhand_contracts/cel/cel-expr.binpb`.
  - Both walk the same rule: a select of a field that is optional (proto3 presence) or a wrapper type is flagged
    unless a `has()` on that path, `.?` or `orValue` guards it. A `has()` on a field without presence is flagged.
    The field kinds come from the scope's descriptor set.
  - `tests/fixtures/cel/presence/cases.yaml` holds the cases, and both engines' tests run all of them (FR-035).
- **Rationale**: the host can't run Go at load except to compile a project's list (FR-022). A lint on the parsed
  AST alone can't tell a nullable field from a required one, because only the checker's type map names the
  message.
- **Alternatives**: one Python lint that also runs after a compile (rejected: the compile would no longer be one
  operation of one tool, and CI and `benchhand rules compile` would need Python around the tool).

## R11. The compile operation and the host's call

- **Decision**:
  - The tool has four commands:
    - `compile --scope <manifest> --kind <kind> <list>` writes `<stem>.celbundle.json` next to the list and prints
      its findings as JSON lines of `Common.Finding`. It exits 0 on success, 1 on refusals and 2 on an
      infrastructure error.
    - `verify --scope <manifest> <list>` judges the list's bundle as the host does (FR-024), for the tool's
      stale-bundle cases (FR-035; the tampered-bundle cases are superseded by ADR-0026) and CI's stale-bundle step (FR-021).
    - `check --scope <manifest> <expression>` serves the cross-checker gate (FR-036).
    - `version` prints the checker as the bundle contract writes it.
  - `benchhand_core.cel.compile.compile_rule_list(list, kind)` runs the binary for the host (FR-040). Before it
    compiles, it compares `version` with the manifest's checkers of record.
  - CI runs the same binary through `just cel-bundles`, which compiles benchhand's lists, and
    `just cel-bundles-check`, which runs `verify` on each and fails on a stale one. Spec 009's `rules compile`
    calls `compile_rule_list`.
- **Lookup and codes** (spec 009's research R9, ledger item 009-M9, FR-047): `benchhand_core.cel.compile.find_celcheck()`
  takes the absolute path that the installed `benchhand-celcheck` distribution lists first. Without it, it takes a
  development build only when one is explicitly selected: the absolute path in `BENCHHAND_CELCHECK`
  (FR-052). `just cel-tool` builds the binary
  from `tools/celcheck/`, and the justfile sets `BENCHHAND_CELCHECK` to it for CI and the tests. A selected path
  must be absolute, a regular file and outside the loaded project. Without either, the result is
  `infra.celcheck.missing`, and the finding names `BENCHHAND_CELCHECK`. The search covers only the
  distribution and the selected path, so a source checkout, the loaded project, the working folder and `PATH`
  are out of it, and it settles the binary's origin before it runs `version`. The launch passes a list of
  arguments, the list's bytes on
  standard input, a fresh temporary working folder and an environment of only the variables the tool needs. A missing binary gives `infra.celcheck.missing`, and one whose
  `version` isn't a checker of record gives `infra.celcheck.version`. Either stops the load of a project list
  that needs compiling (FR-040), and spec 009's command exits 2 on them. Tests pass the binary's path to
  `compile_rule_list` instead of searching.
- **Bounds** (FR-048, FR-052): the host holds every bound as a fixed constant in `benchhand_core.cel.limits` (FR-048; superseded by ADR-0026 and security cut S25: it once read them from `CelSettings`). The tool's
  output is read up to its bound; past it the host kills the tool, refuses with `cel.limit.exceeded` and
  evaluates nothing from that compile. The error stream is cut at its bound and dropped. The fixed 10-second compile
  time is an unvalidated estimate, and the Phase 2 review gate (`bhn-b52q`) measures it.
- **Stub**: in Phase 2 no wheel exists, so CI and development select the repository build through
  `BENCHHAND_CELCHECK`. **Swap** (Phase 3, `bhn-mol-s83.4`): distribution (list item 42) ships the wheel, and the
  lookup then finds it first.

## R12. Judging a bundle, by origin

*Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md) where it describes a bundle MAC, a per-user key, `untrusted` or `cel.bundle.key_unavailable`. A bundle is used when its source and profile digests match (FR-045; the profile digest binds the descriptor set), and is otherwise stale, malformed or bound to another list. The text below stays as history.*

- **Decision**: `benchhand_core.cel.rule_lists` judges a bundle in FR-045's order, then FR-024's. The result is
  `valid`, `missing`, `untrusted`, `malformed`, `wrong_list`, `stale` (with its cause: profile, checker or
  source) or `payload_mismatch`. No payload is deserialized before every other check passes. The list's origin
  then decides what follows:
  - for `benchhand` and `provider`, any result but `valid` is a refusal that names the file and
    `benchhand rules compile` (FR-024, FR-039);
  - for `project`, any result but `valid` is one compile, then the new bundle is judged again and evaluated. The
    report holds one `RuleListCompile`. A failed compile stops the load with its findings, and the old bundle is
    never evaluated (FR-040).

  The module never opens a provider's package for writing; the only write path is `compile_rule_list`, which
  refuses an origin other than `project`.
- **Rationale**: FR-024, FR-039 and FR-040, with the refusal and the compile in one place.

## R13. Validation before a rule

- **Decision**: `CelHost.eval` validates the activation against its scope's root schema with
  `benchhand_contracts.validation.violations()` before `ParseDict`. A violation gives a named finding, and the
  rule isn't evaluated (FR-027). Spec 001 validates each record it reads (its FR-007) before it builds the
  activation from them.
- **Rationale**: what enters a rule is the activation, a `Flow.Activation` instance built by spec 001 (its research
  R2). Validating it catches a forbidden `null` and a builder fault. Validating the records is spec 001's, and the
  record store already does it on each read (`record/store.py`, `read_record`). The validator is the Phase 1 one in
  `benchhand-contracts`, not spec 007's validate rules (M8).

## R14. Results that can't decide

- **Decision**: evaluating a list gives a `RuleListResult`: the value, the explanation text when the list has one,
  and an `unknown` finding when the evaluation failed (FR-028) or a dispatch gave `"unknown"` (FR-030). Spec 001's
  merge reads the raw value for its fall-through, and records UNKNOWN only for the merged result. An error result
  never becomes a pass, and nothing is dropped without a finding.
- **Rationale**: the merge, and which reserved value falls through, are spec 001's (spec, Assumptions). This spec
  gives each list's honest result.

## R15. The conformance gate

- **Decision**:
  - The cases live in `tests/fixtures/cel/`, and each engine has a runner over them:
    - `accept/`, `reject/` and `profile/` cases;
    - `presence/cases.yaml`;
    - `policy-refusals/`, one fixture per excluded cel-policy feature and one for a wrong slot type;
    - `explanations/`;
    - `stale/`, the stale bundles: an edited source, another profile's digest and a checker not of record (replaces `tampered/`, the four bundles; superseded by ADR-0026);
    - `extensions/`, the cases of FR-042, one file per extension.
  - The Go runner is `go test ./...` in `tools/celcheck/`. The Python runner is
    `packages/benchhand-core/tests/cel/test_conformance.py`.
  - The cel-spec simple tests are copied from `research/cel-neutral/conformance/suite.json` into
    `tests/fixtures/cel/spec-simple/suite.json`, with the existing REUSE annotation (Apache-2.0, Google LLC and
    Buf Technologies). Each engine has a committed failure baseline beside the suite.
  - `just cel-conformance` runs both engines. It fails when either is missing, on a new failure and on a new pass
    (FR-037).
  - A failing extension case gives a finding with the extension, its version and the engine (FR-042).
- **Rationale**: one case set per role keeps both engines honest against the same inputs (ADR-0020, "The
  supported-profile gate").

## R16. Complexity limits

- **Decision**:
  - Python stays inside ruff's enforced limits (`pyproject.toml:43-48`): `C901` 10, `PLR0912` 12, `PLR0915` 50 and
    `PLR0913` 5. The generator's structural walk dispatches one function per JSON Schema keyword group. The
    adapter passes a `LoadedScope` value instead of separate arguments.
  - Go gets `gofmt`, `go vet` and a cyclomatic limit of 10 through `golangci-lint`'s `gocyclo`, pinned in mise and
    run by `just lint`.
- **Rationale**: the constitution sets the limits for Python. The same limit on Go keeps the tool reviewable.

## R17. The design-parameter scope (FR-044)

- **Decision**: the scope file gets a scope over one part's `parameters`, which spec 005 adds as a map of
  `parameter_spec` (its data model). Spec 005's `quantity` is a sealed object whose two forms are a `oneOf` of
  `required` clauses, which the generator ignores as validation-only (FR-004). So it is structural, and types as a
  message with `value`, `lower`, `upper` and `units`.
- **Decided** (lead decision 002-Q2): the rules are condition-and-message pairs in the part record, checked when
  the flow loads. The scope reads each parameter's values in its dimension's canonical unit, from spec 005's
  `record/units.py` (`to_canonical`), and a load-time check over the checked expression refuses a comparison,
  sum or difference of two parameters of different dimensions (FR-044).
- **Block**: B10, after spec 005's quantity and parameters blocks and the owner's answer.

## R18. A project's own rule lists

- **Decided** (lead decision 002-Q1): a project's lists live in `design/rules/`, and the host writes their bundles
  under `.benchhand/rules/` (FR-013). Before the decision, no spec or contract said where they live.
  `policy/contribution` references the lists of a policy provider only (`docs/contract/policy.md`, "Provider
  contributions"). Three rules also argue against writing the host's compiled bundle into `design/`:
  - spec 003's FR-001 ("benchhand MUST NOT write generated output into `design/`");
  - spec 011's rule that read tools change nothing in the record (checklist item 3), because a read tool such as
    `flow.guide` loads the flow;
  - constitution VI's zones.
- **Stub**: B6 builds the compile-and-write path against a list path that the caller passes, with origin
  `project`. Its tests use a synthetic project folder. **Swap**: spec 001's loader passes the project's
  `design/rules/` lists.


## R19. No feature flag

- **Decision**: none. Nothing on `main` loads a flow (spec, Assumptions), so the pipeline has no user surface until
  spec 001's loader calls it. The generator's outputs and the CI steps aren't user behaviour.

## R20. Tunable limits (ADR-0024)

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md) and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). The "project may raise" column is dropped, because precedence is plain. A key that became a fixed constant or was removed is retired and gives `settings.retired_key`. Security cut S25 retired all eight keys of the table below, including `cel.compile_timeout_seconds`, into fixed constants in `benchhand_core.cel.limits`, and `benchhand.toml` holds no `cel` table. The table below stays as history.*

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): each limit below is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `cel` table in `benchhand.toml`. Its
  default is unchanged. Its ceiling follows ADR-0024's starting rule, 16 times the default and 256 for a nesting
  depth, unless the table gives another value and its reason. A project's file may lower each one and may raise
  none (009 FR-074), which keeps FR-052. *Superseded by ADR-0026, cut 8 and security cut S25 (FR-048, FR-052): every bound is a fixed constant, and `benchhand.toml` holds no `cel` table.*

  | Name | Default | Ceiling | Project may raise | Source |
  | --- | --- | --- | --- | --- |
  | `cel.max_source_bytes` | 262,144 (256 KiB) | 4,194,304 (4 MiB) | no | FR-048 |
  | `cel.max_artifact_bytes` | 4,194,304 (4 MiB) | 67,108,864 (64 MiB) | no | FR-048 |
  | `cel.max_json_depth` | 64 | 256 | no | FR-048 |
  | `cel.max_expression_depth` | 64 | 256 | no | FR-048 |
  | `cel.compile_timeout_seconds` | 10 | 160 | no | FR-048 |
  | `cel.max_output_bytes` | 1,048,576 (1 MiB) | 16,777,216 (16 MiB) | no | FR-048 |
  | `cel.max_error_bytes` | 65,536 (64 KiB) | 1,048,576 (1 MiB) | no | FR-048 |
  | `cel.max_authored_text_bytes` | 1,024 (1 KiB) | 16,384 (16 KiB) | no | FR-049 |

- **Contract**: `max_authored_text_bytes` is a new field of `CelSettings`, an additive change. The evaluation
  cost stays deferred under `cel-evaluation-cost`, so it has no entry.
- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values.
