<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: CEL rules pipeline

**Branch**: `specs/002-cel-rules-pipeline` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/002-cel-rules-pipeline/spec.md`, owner's list item 15. Clarify signed
off by the owner on 2026-11-28. The cross-spec ledger's spec items for this spec were applied to the spec first
(Clarifications, "Session 2026-11-28 (plan alignment)"), and its plan item 009-M9 in research R11.

## Summary

Every rule is typed from the published contracts, and no rule runs before it has been checked. The plan builds the
pipeline in this order:

1. The three contracts: the rule-scope file, the environment profile manifest and the rules bundle. Spec 001's load
   report and spec 009's `rules.compile` payload reference the bundle contract, so it lands first and alone.
2. The generator targets: the structural-scope check, one descriptor set per scope, the manifests and the env YAML,
   all under the drift check.
3. The host adapter on `cel-expr-python`, with its five operations, and the canonical digest.
4. The pinned compile tool in `tools/celcheck/`, in Go.
5. The presence lint, in both engines, over one case file.
6. Bundle judging by origin, and the host's compile of a project's own lists.
7. The scopes of the flow and of the four rule-list kinds, pointing at spec 001's `Flow.Activation`.
8. benchhand's four rule lists through their bundles, and the CI step that fails on a stale one.
9. The conformance gate per engine role, the cel-spec suite, and the end of the test stand-in.
10. The design-parameter scope (FR-044): condition-and-message pairs in the part record, checked at load on
    canonical-unit values (lead decision 002-Q2).

All of it is Phase 2. This spec owns no tool, so it declares no descriptor. In Phase 3, spec 009 builds
`benchhand rules compile` on the compile operation, and distribution (list item 42) ships the tool as a wheel.

## Technical Context

**Language/Version**:

- Python 3.12 and later (`packages/benchhand-core/pyproject.toml:7`; ruff `target-version = "py312"`,
  `pyproject.toml:31`).
- Go for the compile tool, as ADR-0020 decides, pinned in `mise.toml` (see Complexity Tracking).
- TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- `cel-expr-python==0.1.4`, moved from the dev group (`pyproject.toml:22`) to a runtime dependency of
  `benchhand-core`. `protobuf`, pinned, joins it for the descriptor pool and the JSON parser (research R9).
- `benchhand-contracts`: the published schemas, the generated models and `validation.violations()`.
- Spec 011's `benchhand_core.middleware.digest` for RFC 8785 and SHA-256 (research R6), called directly, with no stub.
- In `tools/celcheck/go.mod`: `cel.dev/cel-go` and its `policy` module at one version each, the spike's
  v0.33.4 and v0.33.3 to start (`research/cel-neutral/go/go.mod`), `google.golang.org/protobuf`, and
  `github.com/cyberphone/json-canonicalization`. Each licence is checked when it is added.
- New mise tools: `go`, `buf` (research R4) and `golangci-lint` (research R16), each exact and checksummed in
  `mise.lock`.

**Storage**: none of its own. The scope file is `contracts/cel/scopes.yaml`. The generated profiles are package data
of `benchhand-contracts`. A rule list's bundle sits beside the list (FR-013), for benchhand's own lists in spec
001's `benchhand_core/flow/data/` (M1). A project's lists live in `design/rules/`, and the host writes their
bundles under `.benchhand/rules/` (lead decision 002-Q1, FR-013). Nothing goes into
`state.sqlite`.

**Testing**: pytest and `go test`, in the kinds of `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/cel/`;
- contract and generator tests in `tests/`;
- Go tests in `tools/celcheck/`;
- a wheel test: `packages/benchhand-core/tests/test_core_wheel.py` loads a shipped profile from the installed wheels;
- shared case files under `tests/fixtures/cel/`, which both engines run (research R15).

The prototype oracle cases ported here:

- `reference/skills/cad-record/tests/test_fail_fast.py:93`: a commit iteration at the `parts` stage gives the form
  check and the changed-only check, in that order (US5, scenario 1);
- `reference/skills/cad-record/tests/test_fail_fast.py:103`: a step that doesn't apply is skipped with its reason,
  as the checks-by-iteration list's conditional check;
- `reference/skills/cad-design/tests/test_process_checks.py:862`: a process with no handler is UNKNOWN coverage,
  never a pass (US5, scenario 2; FR-030);
- the cases already ported against the stand-in from `tests/test_flow_contract.py:491` on, which move to the
  bundles (FR-034).

`reference/skills/cad-record/tests/test_flow_profile_gate.py:348` (regulated rigor refuses a profile that turns a
check off) is compared with the fixture's rigor list in B8, and ported only where the list covers it. The
prototype has no CEL, so nothing else applies. All test data is synthetic.

**Target Platform**: wherever the core runs: macOS and Linux natively, and Windows through the container (spec 010,
FR-069). `cel-expr-python` 0.1.4 ships wheels for macOS and manylinux on x86-64 and arm64 (`uv.lock:263`). The Go
tool cross-compiles with cgo off.

**Project Type**: a library module in the uv workspace, three contracts with generator targets, and a Go dev tool.

**Performance Goals** (estimates, untested, measured in B6 and reported in the phase doc):

- building the environments of the shipped flow's ten scopes at load: under 200 ms;
- judging a bundle: one SHA-256 of the list and of each payload;
- one host compile of a project's list: under 1 s, including the tool's start.

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:43-48`): `C901` at most 10, and `PLR0912` (12), `PLR0915` (50) and
  `PLR0913` (5) at ruff's defaults. The generator dispatches one function per keyword group, and the adapter's
  operations take a `LoadedScope` value (research R16).
- Go: `gofmt`, `go vet` and a cyclomatic limit of 10 (research R16).
- `just typecheck` must report no errors.
- No other CEL engine runs in benchhand (FR-022). The tool runs on the load path only to compile a project's list.
- The PR job stays one runner with one environment sync (`docs/testing.md`). Go joins it through mise.

**Scale/Scope**: ten scopes (five standalone slots, four rule-list kinds and the design parameters); four shipped
rule lists; about 30 standalone expressions in the shipped flow (estimate, from spec 001's 8 gates and 12 edges);
1,640 cel-spec simple tests.

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The spec adds no tool. A load's compiles and refusals reach the agent through spec 001's tools and spec 011's chain. `benchhand rules compile` is spec 009's admin command for authors and CI. |
| II. Contracts have one source | Pass | The scope file, the manifest and the bundle are TypeSpec contracts (FR-011). The profiles are generated (FR-006). The tool's Go types are generated too (research R7). |
| III. Every integration is a provider | Pass | A policy provider's lists are data read from its package (FR-039), and nothing imports a provider. The compile tool is benchhand's own pinned binary (ADR-0020), not an integration. |
| IV. Flow is data, rules are CEL | Pass | Every rule list is compiled and checked before it runs (FR-015 to FR-021), and every standalone expression is checked at load (FR-026). |
| V. Results are honest | Pass | A failed evaluation and a dispatch `"unknown"` are UNKNOWN with a finding (FR-028, FR-030). A refused or failed compile stops the load, and no old bundle runs (FR-024, FR-040). |
| VI. Record is the truth | Pass | A bundle is derived and reproducible from its list, so deleting it loses nothing. The host writes a project's bundle under `.benchhand/rules/`, never into `design/` (002-Q1, FR-013, FR-040). |
| VII. STEP AP242 | Not applicable | No geometry or exchange format. |
| VIII. Rewrite to the prototype's behaviour | Pass | The shipped lists carry the fixture's tables at `412b5d9`. Three oracle cases are ported, and `reference/` stays read-only. |
| IX. Tests test real behaviour | Justified | The tests drive the real engines on synthetic scopes. The cel-spec suite runs third-party engines, which the constitution would otherwise exclude. It stays because it guards the profile against an engine upgrade (FR-037, ADR-0020). |
| X. Public by default | Pass | Synthetic fixtures only. New files carry SPDX headers. The vendored cel-spec protos and suite keep their Apache-2.0 licence (`REUSE.toml:97-103`). |
| Constraints | Justified | Go isn't among the constitution's languages. ADR-0020 adds it for the compile tool (see Complexity Tracking). Every tool is pinned through mise. No flag is needed (research R19). The new recipes join `just check`. |

No principle fails.

## Project Structure

### Documentation (this feature)

```text
specs/002-cel-rules-pipeline/
├── spec.md
├── plan.md          # this file
├── research.md
├── data-model.md
├── quickstart.md
└── checklists/
```

No `contracts/` folder sits under the spec: every shape is in the repository's `contracts/` (ADR-0017). Task state
lives in beads, never in `tasks.md`.

### Source code (repository root)

```text
contracts/
├── main.tsp                          # imports the three new files
├── cel/
│   ├── scope.tsp                     # new (B1): Cel.Scope, the rule-scope file
│   ├── profile.tsp                   # new (B1): Cel.Profile, the environment profile manifest
│   ├── bundle.tsp                    # new (B1): Cel.Bundle, the rules bundle and RuleListCompile
│   └── scopes.yaml                   # B2 synthetic, B7 real: the one scope file
├── common/cel.tsp                    # doc comment only (B1)
└── flow/rules.tsp                    # doc comment only (B1): one bundle per list

tools/gen/contracts_gen/
├── cel_scopes.py                     # scope file, structural walk, refusals (FR-003 to FR-005, FR-043)
├── cel_proto.py                      # .proto writer and the pinned buf build (research R4)
├── cel_profile.py                    # manifests, the FR-009 refusals, env YAML
├── cel_expr/                         # vendored cel-spec checked.proto and syntax.proto (Apache-2.0)
└── go_types.py                       # Go structs for the contracts celcheck reads and writes (research R7)

packages/benchhand-contracts/src/benchhand_contracts/cel/   # generated: <scope>.profile.json, .binpb,
                                                            # .env.yaml, proto/, cel-expr.binpb

packages/benchhand-core/src/benchhand_core/cel/
├── __init__.py                       # CelHost, load_rule_list, evaluate_rule_list, the public names
├── profile.py                        # manifest load, descriptor check, inventory, options, digest
├── host.py                           # CelHost: load, check, program, eval, identity
├── activation.py                     # activation validation and ParseDict (FR-027)
├── presence.py                       # the host's presence lint over the CheckedExpr (FR-031)
├── bundle.py                         # read and judge a bundle (FR-024)
├── rule_lists.py                     # by origin: refuse or compile; evaluate a list (FR-025, FR-028 to FR-030)
├── compile.py                        # compile_rule_list: locate and run celcheck (FR-040, FR-041)
└── findings.py                       # the stable finding codes of the data model

tools/celcheck/                       # Go module (B4)
├── go.mod, go.sum
├── main.go                           # compile, verify, check, version
├── internal/contracts/               # generated Go types
├── internal/profile/                 # manifest, descriptor check, inventory, JCS, environment
├── internal/policy/                  # restricted profile, slot type, explanations
├── internal/bundle/                  # write and verify
└── internal/lint/                    # presence lint

packages/benchhand-core/tests/cel/
├── test_profile.py                   # US1, FR-023, FR-038, the JCS vector
├── test_check.py                     # US1, FR-026, SC-001
├── test_presence.py                  # US6
├── test_rule_lists.py                # US3, US8, SC-003, SC-010
├── test_eval.py                      # US4, SC-005
├── test_shipped_rule_lists.py        # US5, SC-004
└── test_conformance.py               # US7, SC-006, SC-008, SC-011

tests/
├── test_cel_contracts.py             # the three contracts, the checkers-of-record pins
├── test_contracts_gen_cel.py         # US1 generation, SC-002, FR-009
└── fixtures/cel/                     # jcs-vector/, presence/, accept/, reject/, profile/, policy-refusals/,
                                      # explanations/, stale/, extensions/, spec-simple/

docs/contract/cel.md, versioning.md   # the contract page and the version entries
justfile                              # cel-tool, cel-bundles, cel-bundles-check, cel-conformance; Go lint
mise.toml, mise.lock                  # go, buf, golangci-lint
```

**Structure decision**: the host side is a module of `benchhand-core`, beside the flow engine that calls it. The
generated profiles ship in `benchhand-contracts` with the schemas they come from. The tool is a Go module where
ADR-0020 puts it (research R1).

## Contracts (TypeSpec under `contracts/`)

Each new contract starts provisional at `0.1.0` (FR-011), like the envelope (`docs/contract/versioning.md:108`). It
stays at 0.x while benchhand is pre-release (ADR-0026, cut 13: a break bumps the minor version). *Superseded: the earlier
plan promoted it to `1.0.0` in Phase 3, when spec 009's `rules.compile` payload references the bundle contract and a
provider can ship bundles.* The fields are in [data-model.md](data-model.md).

**New** (this spec):

1. `contracts/cel/scope.tsp`, namespace `Cel.Scope`, root `RuleScopeFile`:
   - `profile`, the settings every scope shares: extensions, options, checkers of record and container;
   - `scopes`, each with `name`, `slot`, `variables` (each a name, a schema `$id` and a JSON Pointer) and `omit`
     (each a variable and a field path);
   - the union `ScopeSlot`, whose values include `stage_check` and `design_parameters` (FR-002, FR-044).

   **This is the first deliverable**, with the other two.
2. `contracts/cel/profile.tsp`, namespace `Cel.Profile`, root `EnvironmentProfile`:
   - `manifest_version`, `name`, `descriptor_set` (`file` and `sha256`), `variables` (`name` and `type`),
     `extensions` (`name` and `version`), `options` and `checkers_of_record`, and `container`;
   - `Checker` (`engine`, `version`, and `cel_go` for the tool) and `CheckerOptions`, with both options the literal
     `false`;
   - the extension names leave out `bindings` (FR-008);
   - the scalars `ScopeName` and `VariableName`, which the scope file and the bundle use. Contracts must not
     reference each other across files in a cycle, because datamodel-codegen breaks on that.
3. `contracts/cel/bundle.tsp`, namespace `Cel.Bundle`, root `RulesBundle`:
   - `profile_sha256`, `checker`, `rule_list` (`file`, `source_sha256`, `scope`, `kind` and `output_type`),
     `output` and an optional `explanation`, each a `payload` in base64 with its `sha256`;
   - the file-name rule, `<stem>.celbundle.json` beside `<stem>.celpolicy` (FR-013);
   - `RuleListCompile`: `file`, `reason`, `bundle` and the bundle's `sha256`, which spec 001's load result and
     spec 009's payload carry.
     `reason` drops `untrusted` (superseded by ADR-0026, with the MAC): a 0.x minor bump of `cel/bundle` under cut 13.
4. `contracts/cel/settings.tsp`, namespace `Cel.Settings`, root `CelSettings`, added at analyze: the optional
   `celcheck_path` of FR-047. The supported way to select a development build is the environment variable
   `BENCHHAND_CELCHECK` (FR-047, FR-052), and no `benchhand.toml` composes `CelSettings` (security cut S25). The compile
   time and the I/O and depth caps are fixed constants in `benchhand_core.cel.limits`, not fields (FR-048; ADR-0026,
   cut 8). *Superseded: the earlier model carried every bound, and a project could only lower them.* Additive, part of B1.

**Changed** (this spec, doc comments only, no shape change):

| File | Change | Version |
| --- | --- | --- |
| `contracts/common/cel.tsp` | The description says that the host compiles a project's own list when its bundle is missing, malformed, stale or bound to another list (FR-045). | `0.1.0` to `0.1.1`, patch, provisional. Migration: none. |
| `contracts/flow/rules.tsp` | "one checked expression of the rules bundle" becomes the list's own bundle, beside the list. | `0.1.0` to `0.1.1`, patch, provisional. Migration: none. |

**Changed, in contracts other specs own** (requested here, made in the owning spec's contract task):

| File | Change | Owner | Version |
| --- | --- | --- | --- |
| `contracts/common/finding.tsp` | an optional 1-based `column` beside `line`, and a way to name a file outside the project: benchhand's package data or a provider's package (M6) | spec 008 | minor |
| `contracts/record/part.tsp` | rules across a part's parameters, each a CEL condition and its message (002-Q2) | spec 005 | minor |

**Generated** (never written): the pydantic models, TypeScript types and Go structs of the four contracts and of
`Common.Finding` for Go; their reference pages; and per scope the `.proto` files, the descriptor set, the manifest
and the env YAML.

## Build order and phases

Each block is one feature bead at the tasks step. A block that needs another spec's contract blocks on that spec's
contract feature only, with a stub swap bead (beads ledger rule).

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. CEL contracts** (first deliverable) | 2 | nothing | none |
| **B2. Scope generator** | 2 | B1 | Synthetic scopes over existing record schemas until B7 adds the real ones. |
| **B3. Host adapter and profile** (early deliverable for spec 001's B2) | 2 | B2; spec 011's `benchhand_core.middleware.digest` (011 B1, its FR-049, `bhn-9rut`) | `_canonical_json` on the FR-009 subset (research R6). **Swap** (`bhn-wht9`): call `middleware.digest` and delete it. Not needed: `middleware.digest` merged first, so `profile.py` calls it directly with no stub (`bhn-nsw`). |
| **B4. Compile tool** | 2 | B1, B2 | none |
| **B5. Presence lint** | 2 | B3, B4 | none |
| **B6. Bundles by origin, and the host compile** (early deliverable for spec 001's B2 and B6) | 2 | B3, B4, B5 | The caller passes a project list's `design/rules/` path with origin `project`; tests use a synthetic project folder (research R18). **Swap** (Phase 2): spec 001's loader passes the project's `design/rules/` lists. CI and development select the repository build through `BENCHHAND_CELCHECK`, because no wheel exists yet. **Swap** (Phase 3): the lookup finds distribution's wheel first once list item 42 ships it (research R11, FR-047). |
| **B7. Flow and rule-list scopes** | 2 | B2; spec 001's `Flow.Activation` (001 B1); spec 16's approval-scope node (M11) | Without spec 16's node, the approval-scope selector has no scope, and FR-002 is met for every other slot. **Swap**: add the scope when the node lands. |
| **B8. benchhand's rule lists** | 2 | B6, B7; M1's decision on who writes the lists | none |
| **B9. Conformance gate** | 2 | B5, B6, B8; spec 001's shipped flow (001 B3) for FR-036; spec 001's merge (001 B6) for FR-034 | Until 001 B3, FR-036 runs on the fixture flow `tests/fixtures/flow/prototype-412b5d9/flow.yaml`. **Swap**: the shipped `flow.yaml`. The stand-in `tests/rule_lists.py` is deleted when 001 B6 has moved its merge cases. |
| **B10. Design-parameter scope** | 2 | B2, B3; spec 005's quantity (005 B1), parameters (005 B8) and normalization (`record/units.py`, `bhn-zgcd`) | none: the block starts after these. |

What each block holds:

- **B1**:
  - `cel/scope.tsp`, `cel/profile.tsp` and `cel/bundle.tsp`, with examples;
  - the doc-comment patches of `common/cel` and `flow/rules`;
  - `tests/test_cel_contracts.py`, including the checkers of record held equal to the pins (research R3);
  - `docs/contract/cel.md` and the `versioning.md` entries.
- **B2**:
  - `cel_scopes.py`, `cel_proto.py` and `cel_profile.py`, joined to `generate()` and `drift()`;
  - `buf` in mise;
  - the seven refusals of FR-003, with one fixture each (SC-002);
  - the FR-009 refusals;
  - the committed JCS vector;
  - `tests/test_contracts_gen_cel.py`.
- **B3**:
  - `profile.py`, `host.py`, `activation.py` and `findings.py`;
  - the two runtime dependencies;
  - the four reject cases (SC-001);
  - the descriptor-set and extension refusals (FR-038);
  - the host side of the JCS vector;
  - UNKNOWN on a failed evaluation (FR-028);
  - the wheel test.
- **B4**:
  - `tools/celcheck/` with `compile`, `verify`, `check` and `version`;
  - the restricted-profile refusals (FR-017) and the slot types (FR-018);
  - explanations (FR-019);
  - the bundle writer (FR-020);
  - the tool side of the JCS vector;
  - `go_types.py`;
  - `go`, `golangci-lint` and `just cel-tool`.

  The first task confirms that the pinned cel-go implements the versions of research R5.
- **B5**: `internal/lint/`, `presence.py` and the vendored `cel.expr` protos, with `tests/fixtures/cel/presence/`
  run by both engines (US6).
- **B6**:
  - `bundle.py`, `rule_lists.py` and `compile.py`;
  - the stale bundles of a provider (an edited source, another profile's digest, a checker not of record), refused (SC-003; the tamper cases are superseded by ADR-0026);
  - a project's missing, malformed, stale and wrong-list bundles, each compiled once and reported (SC-010);
  - a failed compile and a missing tool, each stopping the load;
  - the explanation text (FR-029) and the dispatch `"unknown"` (FR-030);
  - no write into a provider's package (FR-039).
- **B7**: the scope file's real entries: gate requirements, edge guards, the VOID scope, the stage checks, the four
  rule-list kinds, and the approval-scope selector once its node exists. Each points at its `Flow.Activation`
  model, and its profile is generated.
- **B8**:
  - the four lists in the fixture's tables, at spec 001's `flow/data/` path, with their bundles;
  - `just cel-bundles` and `just cel-bundles-check` in `just check` (FR-021, SC-007);
  - the oracle cases through the bundles (SC-004);
  - the extensions used where they make a rule clearer (FR-033).
- **B9**:
  - `just cel-conformance` and the shared case sets (FR-035);
  - both checkers on every shipped standalone expression (FR-036);
  - the cel-spec suite and its baselines (FR-037);
  - the extension proofs and their findings (FR-042, SC-011);
  - the stand-in's removal (FR-034).
- **B10**: the design-parameter scope over spec 005's `parameters` in canonical units, its profile, and the
  load-time check of each condition-and-message pair, with the dimension check and the three outcomes of FR-044.

Added at analyze (FR-045 to FR-052):

- **B1**: `cel/settings.tsp` (`Cel.Settings.CelSettings`), an additive model for the `cel` table of the user's
  `benchhand.toml` (FR-052).
- **B3**: the numeric boundary of an activation (FR-051) and the finding text rules (FR-049).
- **B4**: the tool reads a list's bytes from standard input, writes its bundle whole to the destination it is
  given inside its root (FR-046), and holds to the size and depth bounds (FR-048).
- **B6**:
  - the stale-bundle digest checks and the check order before any payload is deserialized (FR-045; superseded by ADR-0026: no trust by origin, MAC or key);
  - the root of each origin, the confined opens and the confined publish folder (FR-046);
  - the trusted tool lookup, with a development build only when explicitly selected, and its launch (FR-047);
  - the fixed 10 s compile timeout and the fixed output, size and depth caps (FR-048, FR-052; superseded by ADR-0026: the caps were settings);
  - the load report's inputs by spec 011 root, read once through 011's step-interface handle (FR-050).

**Early deliverables other specs block on**:

- B1's contracts: spec 001's load report and spec 009's `rules.compile` payload carry `RuleListCompile`, and spec
  009's command writes the bundle contract.
- B3's `CelHost.check`, for spec 001's loader (its B2 swap of `FlowCel`).
- B6's `load_rule_list` and `evaluate_rule_list`, for spec 001's loader and merge (its B2 and B6).

**Later phases, done by other specs over this one**:

- **Phase 3, spec 009**: `benchhand rules compile` over `compile_rule_list`, with the `rules.compile` descriptor
  (009, FR-043 to FR-045, FR-054).
- **Phase 3, distribution (list item 42)**: the `benchhand-celcheck` wheel, whose binary the locator takes first,
  and the install smoke test.
- **Phase 3**: the three contracts stay at 0.x (ADR-0026, cut 13; the earlier promotion to `1.0.0` is superseded).

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 001 at `8d8879c2`;
- 003 at `4b19d4c0`;
- 004 at `d1f45543`;
- 005 at `abc75413`;
- 006 at `8e1081c7`;
- 007 at `b3fd5e6a`, its plan included;
- 008 at `b3ad71e7`;
- 009 at `1c5a9e04`, its plan included;
- 010 at `260609ab`;
- 011 at `418f1f26`, as the brief fixes it, with its plan's tip `ce19a80d` checked for `digest.py`.

**Consistent**:

- Spec 001:
  - FR-004 and FR-005 take this spec's check and verified bundles;
  - its research R2 writes `Flow.Activation`, which B7's scopes point at, with every model sealed and of one
    shape per node;
  - FR-045 puts the stage checks in the flow, and FR-002 now gives them a scope;
  - the merge and the out-of-domain results are its own (its FR-022 and FR-035).
- Spec 003: nothing of its storage service is needed, apart from Q1.
- Spec 004: no interface. No compile runs as a job: a project's compile is short and inside the load.
- Spec 005: the quantity contract is structural for FR-004, because its two forms are a `oneOf` of `required`
  clauses (005 data model, "Quantity, unit and dimension").
- Spec 006: no interface.
- Spec 007: no interface; FR-027's validator is the Phase 1 one (M8).
- Spec 008: FR-018 reads the checks from the checks-by-iteration list, which B6 evaluates.
- Spec 009: FR-002 lets `rules compile` write only the bundle, where this spec places it. FR-043 to FR-045 call the
  one compile operation and refuse a missing tool. FR-054 declares `rules.compile`. Its plan's B7 calls
  `compile_rule_list`, and research R11 takes its tool search and its two `infra.celcheck` codes (009 research R9,
  ledger item 009-M9).
- Spec 010: a policy provider's contribution file has no manifest field yet (ledger, 001-M13). B6's tests use a
  synthetic provider folder, which is enough for Phase 2.
- Spec 011: its `benchhand_core.middleware.digest` (011 B1, FR-049) serves this spec's profile digest. Its chain
  opens reported inputs inside its roots (its FR-065), and does the validation, audit and provenance of
  whatever tool loads the flow. This spec adds none of them.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | 001 | Spec 001's research R1 and B3 ship "the four prototype rule lists and their bundles" in `benchhand_core/flow/data/`. This spec's FR-032 and FR-033 ship the same four lists, with the oracle cases. | Two specs would write the same files. | This spec's B8 writes the lists, their bundles and the oracle tests at spec 001's `flow/data/` path. Spec 001's B3 names them in `flow.yaml` and doesn't author them. Spec 001 edits its B3 at analyze. (Lead.) |
| M2 | 001 | Spec 001's `FlowCel` protocol has `check(scope, expression)` and `evaluate(program, activation)` (its research R6). ADR-0020 and FR-022 name the adapter's operation `eval`. | A wrapper would be needed only to rename a method. | Spec 001 names it `eval`, so `CelHost` satisfies `FlowCel` as it is. |
| M3 | 001 | Spec 001's research R2 says that a fact with no producer yet "is absent from the activation" and that a requirement reading it fails, so the gate doesn't pass. A field absent from a sealed model fails the check at load (FR-001), which refuses the whole flow (its FR-004). A field declared optional and read bare is refused by the presence lint (FR-031). | The shipped flow wouldn't load while `light_review` has no producer. | Spec 001 declares such a fact as an optional message in `Flow.Activation`, and the shipped requirement guards it with `has()`. The gate then stays closed, and the flow loads. |
| M4 | 001 and 002 | Spec 001's FR-007 and this spec's FR-027 both validate a record before it enters an evaluation. | Two validations, and neither spec says which object each validates. | Spec 001 validates each record it reads. This spec's `eval` validates the activation against its scope's schema (research R13). This spec rewords FR-027 at analyze. |
| M5 | 003 | Spec 003's FR-001 says that benchhand MUST NOT write generated output into `design/`. This spec's FR-013 and FR-040 write a project's compiled bundle beside its list. A read tool that loads the flow would then write into the record, against spec 011's checklist item 3. | If a project's lists live in `design/`, FR-040 breaks FR-001. | Decided by 002-Q1: the host writes a project's bundle under `.benchhand/rules/` (FR-013). |
| M6 | 008 | `Common.Finding` has `line` but no `column` (008 plan, B1), while FR-026 and spec 001's FR-004 report a column. Its `path` is project-relative, so a refusal of a list in benchhand's package data or in a provider's package can't put that file in `path`. | SC-009's location can't be carried in the shape. | Spec 008 adds an optional 1-based `column`, and a way to name a file outside the project. **Resolved (bhn-uhkx)**: `Finding` 1.3.0 carries `column` and `host_path`; a finding names its file in `path` or `host_path` and its place in `line` and `column`, not in the message. A standalone expression has no file, so its message states the position. |
| M7 | 009 | Spec 009's FR-056 gives `rules.compile` the payload "the bundle entries written", and its US6 says the command "writes no entry for that list". Since 2026-11-28 a bundle holds one list, and there are no entries. Its plan's `RulesCompilePayload.bundles` defines its own `{list, bundle, sha256}` per bundle (009 plan, `contracts/rules/compile.tsp`). | Two shapes for one compiled bundle, and a payload text about a shape that no longer exists. | Spec 009 says "bundles", and each item of `RulesCompilePayload.bundles` is a `Cel.Bundle.RuleListCompile`, with reason `requested`. |
| M8 | 002 | This spec says that spec 007 owns the record validation FR-027 calls (Assumptions). A record is validated against its schema when the record store reads it (`record/store.py`, `read_record`), through `benchhand_contracts.validation`, both built in Phase 1. Spec 007's plan found the same (its M5). | A dependency on spec 007 that doesn't exist. | This spec cites the store's contract read and the Phase 1 validator at analyze. |
| M9 | 002 | FR-030 records a dispatch `"unknown"` as UNKNOWN. Under spec 001's merge, a contributed list's `"unknown"` is a fall-through (`docs/contract/policy.md`, "Provider contributions"). | A contributed list's no-match could be recorded as UNKNOWN. | This spec says at analyze that FR-030 applies to the result the merge gives. Each list's result carries its finding, and the merge decides (research R14). |
| M10 | 005 | Spec 005's quantity holds a value and its unit, and a part's parameters may use different units. A rule comparing `value` across two parameters in different units would decide wrongly without an error. | FR-044's rules could pass wrongly. | Decided by 002-Q2: the scope reads each value in its dimension's canonical unit (FR-044). |
| M11 | 16 (approvals, not written) | FR-002 needs a scope for the approval-scope selector. Spec 001 leaves its model out of `Flow.Activation` (001 plan, item 3), and no written spec defines it. | B7 can't type the selector. | Spec 16 delivers the selector's activation model with its first contract feature. B7 adds the scope then. |
| M12 | Docs | ADR-0020 ("Standalone expressions") and the design plan (`docs/design-plan.md:161`) still name `when`, and the design plan says "an entry of the rules bundle" (`:166`, `:557`). | The docs contradict FR-002 and FR-012. | Changed at merge, with spec 001's M4. |

## Spec 011 conformance

This spec owns no tool, so it declares no descriptor. The checklist, item by item:

1. **Descriptors**: not applicable. `rules.compile` is spec 009's (009, FR-054), and the tools that load the flow are
   spec 001's.
2. **Stage-gate classes**: not applicable. Nothing here seals, freezes or releases.
3. **Read tools change nothing**: the host compile writes a project's bundle during a load, which a read tool can
   trigger. Under lead decision 002-Q1 that bundle goes under `.benchhand/rules/`, the derived zone (no MAC and no per-user key; ADR-0026). The load leaves `design/`,
   sealed and released output and the flow state unchanged (FR-040, FR-045).
4. **Envelope and contracts**: every finding is spec 008's `Common.Finding`. The only payload part is
   `RuleListCompile`, in TypeSpec. No quantity is used, except through spec 005's contract in B10.
5. **Descriptions**: not applicable.
6. **No middleware of its own**: the adapter validates an activation before a rule (FR-027). That is a rule
   input, not a tool's arguments, so it isn't spec 011's validation step. Nothing here audits, stamps, caches,
   times or cuts a result.
7. **Stage rules**: none. The stage-check conditions are spec 001's; this spec only types them.
8. **Inputs reported**: `RuleLoadReport` lists every list, bundle, manifest and descriptor set the load read, and
   every bundle it wrote, for the calling tool's stamp, each by its spec 011 root (`package`, `provider` or the
   project) and a relative path, with the providers applied, a refused load included (FR-050). In a tool call the
   loader reads each of them once through the handle 011's step interface returns (its FR-065), so the stamp is
   over the bytes evaluated. The per-user key is not an input.
9. **Jobs**: not applicable. No compile runs as a job.
10. **Refusals**: a refusal is a list of findings with the first actionable one first, returned, never raised
    past the adapter. Spec 001's tool puts them in the envelope.
11. **No audit as input**: nothing reads the audit.
12. **Catalogue vocabularies**: not applicable.

## Constitution Check (after design)

| Principle | Result | Change from before design |
| --- | --- | --- |
| I | Pass | none |
| II | Pass | Research R7 generates the Go types, so no shape has a hand-written copy in any language. |
| III | Pass | none |
| IV | Pass | none |
| V | Pass | R14 keeps each list's unknown result, and the merge records UNKNOWN for its result (M9). |
| VI | Pass | B6 stubs the project path until spec 001's loader passes it, and writes only under `.benchhand/rules/`. |

| VII | Not applicable | none |
| VIII | Pass | none |
| IX | Justified | none |
| X | Pass | The vendored `cel.expr` protos get a REUSE annotation like the suite's. |
| Constraints | Justified | `go`, `buf` and `golangci-lint` are pinned in mise, and Go has its complexity limit (R16). |

No principle fails.

## Questions for the owner

None open. The lead settled both plan questions on 2026-11-28 (cross-spec ledger, "Lead decisions"):

1. **Q1 (002-Q1), where a project's own rule lists live** (M5, research R18): in `design/rules/`, with the host's
   bundle at `.benchhand/rules/<list path>.celbundle.json`. benchhand's and a provider's bundles stay next to
   their lists (FR-013, FR-020, FR-039, FR-040).
2. **Q2 (002-Q2), the rules across a part's design parameters** (FR-044, M10, research R17):
   condition-and-message pairs in the part record, checked when the flow loads, on values in each dimension's
   canonical unit. There is no fifth rule-list kind.

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`, which is optional. It
was not run. To run it: `/speckit.agent-context.update`.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| Go in the toolchain (`tools/celcheck/`), outside the constitution's languages | ADR-0020: cel-go is the reference checker and the only engine whose policy compiler writes CheckedExprs. The host runs it only to compile a project's list. | A Python compiler: `cel-expr-python` has no policy API, and the ADR rejected compiling policy source in the host's engine. |
| A Go target in `contracts_gen` (research R7) | Constitution II: the tool reads and writes three contract shapes and the finding. | Hand-written Go structs would be copies of the shapes. |
| Two presence-lint implementations (research R10) | FR-041 puts the lint in the compile tool, and FR-022 keeps Go off the load path for standalone expressions. One case file holds them equal. | One Python lint after the compile would split the one compile operation. |
