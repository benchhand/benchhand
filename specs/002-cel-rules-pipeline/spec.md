<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: CEL rules pipeline

**Feature Branch**: `specs/002-cel-rules-pipeline`

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "Platform spec 15 of the owner's list, Rules pipeline. It covers the
`cel-rule-pipeline` and `rule-lists` capabilities and the bundle side of `policy-provider`, and replaces the
earlier `docs/specs/cel-pipeline.md` with its blocks CP-1 to CP-13."

benchhand moves every decision of the prototype's tables into CEL (ADR-0014). The prototype kept them in Python:
reading a table or adding a row needed a code change, and a wrong condition first showed when it ran. This spec
makes a wrong field name or operand type fail before a rule can run, never mid-flow, and never as a wrong pass.
The rules are typed from the published contracts. Each rule list is compiled into its own bundle. The host
compiles a project's own lists itself when their bundle is missing or stale, and it uses a shipped bundle only
when its recorded digests match (ADR-0020, amended 2026-11-28; ADR-0026).

Actors:

- **The maintainer** writes benchhand's rule lists and the flow's expressions, and needs CI to refuse any of
  them that doesn't type-check against the contracts.
- **A project author** writes a project's own rule lists, and the host compiles them when it loads them.
- **A policy-provider author** ships rule lists with their compiled bundles, which the host must verify before
  it runs them.
- **The agent** gets a refusal at load that names the file and the command to run, or a report of the lists the
  host compiled, never a wrong pass.

## Clarifications

### Session 2026-11-28

- Q: Which CEL extensions does the first profile enable? → A: `math`, `optional`, `lists` and `sets`, each at a
  version that both engines implement, and `bindings` stays out. Rules use them where they help, and an unused
  one is removed later. The conformance run proves each one on both engines before the profile ships, and one
  that fails there is a named finding reported to the owner, never dropped silently. The presence lint treats
  an optional read (`a.?b`, `orValue`) as guarded. (FR-008, FR-031, FR-033, FR-042)
- Q: How is a rule scope declared? → A: In a scope file next to the contracts, which points each variable at a
  schema node and lists the fields it leaves out. (FR-014)
- Q: Where does a bundle live? → A: One bundle per rule list, next to its `.celpolicy` file. (FR-012, FR-013,
  FR-020)
- Q: Does the rule-scope file have a contract? → A: Yes. Its shape is a TypeSpec contract in `contracts/`,
  generated like every other shape (ADR-0017). (FR-011, FR-043)
- Q: What does a presence-lint flag do? → A: It refuses. A flagged standalone expression stops the load, and a
  flagged rule list fails its compile. (FR-031)
- Q: Who compiles a project's and a provider's rule lists? → A: The host compiles a project's own list when its
  bundle is missing or stale, writes the bundle next to the list and reports that it did. A provider package
  ships compiled bundles, and the host refuses a provider's missing or stale bundle. `benchhand rules compile`
  stays for authors and CI: spec 009 owns the command, this spec says what compiling does, and distribution
  (list item 42) ships the `benchhand-celcheck` wheel. This amends ADR-0020. (FR-022, FR-024, FR-039, FR-040,
  FR-041)

### Session 2026-11-28 (plan alignment)

- The plans of specs 001 and 005 found four gaps, and the lead applied them here: the stage-check conditions
  get a scope and `when` is dropped, because the flow contract has no `when` field (FR-002); spec 001 writes
  the `Flow.Activation` models that the flow scopes point at (Assumptions); and the rules across a part's
  design parameters get a scope (FR-044).

### Session 2026-11-28 (analyze)

- Lead decision 002-Q1: a project's own rule lists live in `design/rules/`, and the host writes their bundles
  under `.benchhand/rules/`. benchhand's and a provider's bundles stay next to their lists. This refines the
  clarify answer on where a bundle lives for a project's lists only, so no generated output goes into
  `design/` (FR-013, FR-020, FR-039, FR-040).
- Lead decision 002-Q2: a rule across a part's design parameters is a condition-and-message pair in the part
  record, checked when the flow loads, on values in each dimension's canonical unit. There is no fifth
  rule-list kind (FR-044).
- The plan-level and task-level reviews added the trust, confinement and bounds requirements FR-045 to FR-049,
  the load report's inputs (FR-050) and the numeric boundary of an activation (FR-051). See `analyze.md`.
- Lead decisions on the analyze check: the project bundle's MAC stays, and detects a copied or stale cache, not
  another process of the same user (FR-040, FR-045). A development build of the compile tool runs only when
  it's explicitly selected (FR-047). The bounds are defaults in the user's `benchhand.toml`, to be measured in
  Phase 2 (FR-048, FR-052). The evaluation cost budget is deferred under `cel-evaluation-cost` (FR-048).
  Superseded (ADR-0026): a bundle carries no MAC and no per-user key, and a project's bundle is recompiled when it is
  missing, malformed, stale or bound to another list, and benchhand's or a provider's bundle then refuses the load
  (FR-040, FR-045). The compile time was the last bound left as a setting. Security cut S25 fixes it at 10 seconds too (FR-048).
## User Scenarios & Testing *(mandatory)*

### User Story 1 - A rule is typed from the contracts, so a typo fails before it runs (Priority: P1)

The maintainer declares which variables a rule sees, each pointing at a node of a published schema. benchhand
generates a typed environment for that scope from the schemas. A rule that names a wrong field or uses a wrong
operand type then fails the check, and so does a rule that reads a field the scope leaves out or an undeclared
variable. A scope that can't be typed exactly is refused when it is generated, not typed loosely.

**Why this priority**: every other story checks and evaluates against this environment. Without it a typo
passes the check and shows only when the rule runs.

**Independent Test**: Generate the environment for a synthetic scope and run the four reject cases against it.
Then generate a scope over each non-structural shape and expect one refusal that names the path and the reason.

**Acceptance Scenarios**:

1. **Given** a scope over a sealed record node, **When** an expression reads a field that doesn't exist, compares
   a string with an integer, reads a field the scope omits or names an undeclared variable, **Then** the check
   refuses each one with its location.
2. **Given** a scope that reaches a `oneOf` whose branches carry shapes, **When** the environment is generated,
   **Then** generation fails and names the schema path and the reason.
3. **Given** a generated environment, **When** someone edits a generated file by hand, **Then** the drift check
   fails.
4. **Given** one manifest, **When** the host and the compile tool compute its digest, **Then** both give the
   committed test vector's canonical bytes and digest exactly.

---

### User Story 2 - Each rule list compiles into its own bundle, and a stale shipped bundle fails CI (Priority: P1)

The maintainer writes a rule list in the restricted cel-policy profile. Compilation fails for
anything outside the profile and any list whose result type isn't its kind's. It writes the compiled list into
the list's own bundle, next to the list and bound to the profile and to the list's source. When the maintainer
edits one of benchhand's lists and forgets to recompile, CI fails.

**Why this priority**: rule lists are compiled before they are evaluated, so a bundle is the only form the host
can run.

**Independent Test**: Compile a synthetic list of each kind, plus one refusal fixture for each excluded
feature. Validate each bundle against its contract. Then edit one list without recompiling and expect CI's
stale-bundle step to fail.

**Acceptance Scenarios**:

1. **Given** a list that uses `variables`, `aggregate`, a nested `rule` or `imports`, **When** it is compiled,
   **Then** compilation fails before the policy compiler runs.
2. **Given** a `dispatch` list whose outputs are all lists, **When** it is compiled, **Then** compilation fails
   because the result type isn't the kind's `string`.
3. **Given** a list in which only some choices have an `explanation`, or one whose explanation isn't a
   `string`, **When** it is compiled, **Then** compilation fails.
4. **Given** a compiled list, **When** any byte of its source changes, **Then** its old bundle is stale through
   `source_sha256` (FR-024). **When** the profile digest changes, **Then** the old bundle is stale through
   `profile_sha256`, separately (FR-024).

---

### User Story 3 - The host runs only a verified bundle, and a project's own list compiles itself (Priority: P1)

When the flow loads, the host checks the descriptor set and the profile. It then checks each rule list's bundle
against the profile, the checker and the list's source. What follows a failed check depends on where the list
comes from:

- a provider's list, or one of benchhand's own, is refused. The load stops, and the refusal names the file and
  `benchhand rules compile`, so the author knows the next step;
- a project's own list, kept in `design/rules/`, is compiled by the host. The host writes the new bundle under
  `.benchhand/rules/`, never into `design/`, and reports that it compiled it and why.

**Why this priority**: an unverified bundle could run rules that differ from their source or the contracts. A
project author shouldn't need a separate command after each edit or upgrade.

**Independent Test**: Load a valid provider bundle, then each stale variant, and expect every variant to be
refused with the file and the command. Then load a project list with no bundle and with each stale bundle, and
expect a fresh bundle under `.benchhand/rules/`, an unchanged `design/` tree and a report of the compile.

**Acceptance Scenarios**:

1. **Given** a provider bundle compiled against another profile's digest, **When** the host loads it, **Then**
   the load stops with a refusal that names the bundle file and `benchhand rules compile`.
2. **Given** a provider bundle whose checker isn't of record in the manifest, **When** the host loads it,
   **Then** the load is refused.
3. **Given** a provider's rule-list source edited after compilation, or a provider list with no bundle, **When**
   the host loads it, **Then** the load is refused and names that list.
4. **Given** a project's own list with no bundle, or with a bundle that is malformed, stale or bound to another list, **When** the host loads it,
   **Then** the host compiles the list, writes the bundle under `.benchhand/rules/`, evaluates the new bundle
   and reports the compile with the list and the reason.
5. **Given** a project's own list that doesn't compile, **When** the host loads it, **Then** the load stops with
   the compile's findings, and no old bundle of that list is evaluated.
6. **Given** a descriptor set whose bytes differ from the manifest's SHA-256, **When** the host starts, **Then**
   it refuses before it builds any environment.

---

### User Story 4 - A rule that can't decide never passes (Priority: P2)

A rule can fail to evaluate, for example on arithmetic with an absent nullable value. The host records that
rule's result as UNKNOWN coverage with a finding, never as a pass. A dispatch list that finds no handler gives
`"unknown"`, which is also UNKNOWN. When the matching choice has an explanation, the finding carries the
explanation's text.

**Why this priority**: an unknown result must never count as a pass (RULE-05). It depends on stories 1 to 3.

**Independent Test**: Evaluate a synthetic list whose matching condition divides by zero and expect UNKNOWN
coverage with a finding. Evaluate a dispatch list with no handler for the input and expect `"unknown"` and the
explanation's text.

**Acceptance Scenarios**:

1. **Given** a rule whose evaluation fails, **When** the host evaluates it, **Then** the result is a finding
   with UNKNOWN coverage.
2. **Given** a matching choice with an explanation, **When** the host evaluates the list, **Then** the
   finding's text is the result of the explanation, evaluated on the same input as the output.
3. **Given** a record that its schema refuses, such as an explicit `null` on a field that forbids it, **When**
   it would enter a rule, **Then** validation stops it with a named finding first.

---

### User Story 5 - benchhand's rule lists reproduce the prototype's tables (Priority: P2)

benchhand ships one rule list of each kind: checks by iteration, process-check dispatch, fidelity per stage and
rigor. They carry the prototype's tables at the reference commit and run through their compiled bundles. They
use the profile's extensions where an extension makes a rule clearer.

**Why this priority**: the flow engine and the checks read these lists. Their behaviour is the prototype's
(constitution VIII).

**Independent Test**: Run the ported prototype oracle cases through the shipped bundles on the typed
environment.

**Acceptance Scenarios**:

1. **Given** a commit iteration at the `parts` stage, **When** the checks-by-iteration list is evaluated,
   **Then** it gives the form check and the changed-only check, in that order.
2. **Given** a process, operation and material with no handler, **When** the dispatch list is evaluated,
   **Then** it gives `"unknown"`.
3. **Given** any stage the fidelity list doesn't name, **When** it is evaluated, **Then** it gives its explicit
   default, `"F0"`.

---

### User Story 6 - A read that can't tell a value from its absence is refused (Priority: P2)

Some field kinds read a zero or `null` when the field is missing. The presence lint refuses a bare read of an
optional or nullable field that no `has()` guard or optional read (`a.?b`, `orValue`) protects. It also refuses
a `has()` on a required scalar, which can't tell zero from missing. A refused standalone expression stops the
load, and a refused rule list fails its compile.

**Why this priority**: without the lint, a missing value can read as a zero and decide a rule wrongly without
any error.

**Independent Test**: Run the lint on synthetic expressions over a scope with nullable, optional and required
fields, then load one flagged standalone expression and compile one flagged rule list.

**Acceptance Scenarios**:

1. **Given** a bare read of a nullable or an optional field, **When** the lint runs, **Then** it flags the read
   with its location.
2. **Given** the same read inside a `has()` guard, or written as an optional read such as `a.?b.orValue(0)`,
   **When** the lint runs, **Then** it doesn't flag it.
3. **Given** a `has()` on a required scalar, **When** the lint runs, **Then** it flags it.
4. **Given** a flagged standalone expression, **When** the flow loads, **Then** the load stops. **Given** a
   flagged rule list, **When** it is compiled, **Then** compilation fails.

---

### User Story 7 - CI proves that both engines agree (Priority: P3)

Two engines take part: the compile tool checks the rule lists, and the host checks the standalone expressions
and evaluates everything. CI runs the supported-profile cases of each engine's role. It also checks every
shipped standalone expression with both checkers, proves each enabled extension on both engines, and runs the
CEL specification's simple tests against a committed failure baseline. CI fails on any disagreement or
regression.

**Why this priority**: it guards stories 1 to 4 against an engine upgrade or a profile change. It needs the
shipped flow from the flow engine spec.

**Independent Test**: Run the gate on a fixture expression that one checker accepts and the other refuses, and
expect a failure. Run it on the shipped flow and lists, and expect a pass.

**Acceptance Scenarios**:

1. **Given** a fixture expression whose output type differs between the two checkers, **When** CI runs,
   **Then** it fails.
2. **Given** a new failure or a new pass outside the baseline, **When** the specification tests run, **Then**
   CI fails.
3. **Given** an unknown extension version in a manifest, **When** either engine loads it, **Then** it is
   refused.
4. **Given** an enabled extension whose cases fail on one engine, **When** CI runs, **Then** it fails with a
   named finding that names the extension, its version and the engine, and the extension stays in the profile
   until the owner decides.

---

### User Story 8 - A policy provider's rule lists load from its package (Priority: P3)

A policy provider ships rule lists as data, each with its compiled bundle next to it. The author compiles them
with the same tool at the same version. The host verifies each provider bundle as it verifies benchhand's own,
and never compiles a provider's list.

**Why this priority**: no policy provider exists yet (`policy-provider` has no phase). The bundle place and
the checks keep that route open.

**Independent Test**: Place a synthetic provider package with its bundles next to its lists, and load it.

**Acceptance Scenarios**:

1. **Given** a provider list with its bundle next to it, **When** the flow loads, **Then** the host verifies the
   bundle and hands the list to the flow engine.
2. **Given** a provider bundle compiled before a benchhand upgrade changed its scope, **When** the flow loads,
   **Then** the host refuses it, names `benchhand rules compile`, and writes no bundle into the provider's
   package.

---

### Edge Cases

- A contract change alters a scope. Its profile digest changes, so every bundle in that profile is stale. CI
  recompiles benchhand's own, the host recompiles a project's at its next load, and the host refuses a
  provider's until its author ships a recompiled one.
- A project's bundle is present but its payload hash doesn't match: the host treats it as stale and recompiles
  it, because the list's source is the record and the bundle is derived from it.
- The compile tool is missing from the install: a project list that needs compiling stops the load with a
  finding that names the missing tool, and a list whose bundle verifies still loads.
- No profile enables `bindings`: a rule that uses `cel.bind` fails the check.
- A manifest holds a float, a non-ASCII string or an integer beyond 2^53 - 1 in either sign: generation fails.
- The canonical bytes end at the closing brace, although some encoders append a newline.
- A list has an explanation on its final choice only: compilation fails, because that explanation
  would explain every output.
- A condition that is always false without being the literal `false` compiles. That is a known limit of the
  policy compiler.
- A comparison with an enum value that doesn't exist, such as `decision.status == "aproved"`, passes the check
  and is always false. The checker doesn't check enum values, and no enum lint is decided.
- A required scalar at its zero value can't be told from missing. `has()` on it is refused (story 6).
- A record field holds an explicit `null`. For a nullable scalar or a message it means absent. Where the schema
  forbids `null`, validation refuses the record before activation.
- A cel-go version that isn't a checker of record compiled the bundle: the host refuses a provider's bundle, and
  recompiles a project's.
- A project's `.benchhand/rules/` is copied from another machine: a bundle whose recorded source and
  profile digests match is used, and any other is stale and compiles once (FR-045). No key or MAC is
  involved.
- A cel-spec test that newly passes fails the run as well, so the baseline stays current.

## Requirements *(mandatory)*

### Functional Requirements

A source given as a quoted section name alone, such as "Structural scopes", is that section of ADR-0020.

**Scopes and the typed environment**

- **FR-001**: Each rule scope MUST name the variables a rule sees, each pointing at one node of a published
  contract schema. A scope MAY omit fields, and a rule that reads an omitted field MUST fail the check.
  (Source: "Structural scopes"; ADR-0017.)
- **FR-002**: Scopes MUST exist for every standalone-expression slot of the flow (gate requirements, edge guards,
  the VOID scope, the stage-check conditions and the approval-scope selector) and for each of the four
  rule-list kinds. (Source: "Standalone expressions"; design plan, Phase 2; spec 001, FR-045.)
- **FR-044**: A scope MUST exist for rules across one part's design parameters, over that part's `parameters`.
  Each parameter's `default`, `min` and `max` MUST be read in its dimension's canonical unit, which spec 005's
  normalization gives (`record/units.py`, `to_canonical`), so that a rule never compares values in two units.
  A rule across parameters, such as a hole that must stay clear of a boss, MUST be a condition-and-message pair
  in the part record; there is no fifth rule-list kind. The pipeline MUST check each condition, with the
  presence lint, when the flow loads, and evaluate it there:
  - a condition that doesn't check, and one that compares, adds or subtracts two parameters of different
    dimensions, MUST stop the load like a refused standalone expression, with `cel.parameters.dimension_mismatch`
    for the second, naming the part, the rule and both parameters;
  - a condition that evaluates to `true` gives no finding;
  - a condition that evaluates to `false` MUST give an error finding `cel.parameters.rule_failed` whose message
    is the rule's, naming the part and the rule. The load goes on, so the author can correct the part;
  - a condition that can't decide MUST give UNKNOWN (FR-028), never a pass.

  (Source: decision bead `bhn-hdy4`; spec 005, FR-067; lead decision 002-Q2; ledger 002-M10.)
- **FR-003**: The generator MUST refuse a scope that reaches a node with more than one shape, and report the
  path and the reason. It refuses a `oneOf` or `anyOf` whose branches carry shapes, an `allOf` that merges
  shapes, an untyped node, an unsealed object with properties, a map of lists, a nullable message, and a field
  named with a CEL reserved word. No reachable path MAY be typed `dyn`, and there is no exception list.
  (Source: "Structural scopes".)
- **FR-004**: The generator MUST ignore validation-only keywords (`pattern`, bounds, `if`/`then`/`else`, `not`
  and a `oneOf` of `required` clauses), and MUST type a two-branch union of a scalar and `null` as a nullable
  scalar. (Source: "Structural scopes".)
- **FR-005**: The generator MUST type each schema node by the mapping table of ADR-0020. A nullable scalar
  reads `null` when absent, and an `enum` of strings is typed `string` with its values unchecked. (Source:
  "Structural scopes".)
- **FR-006**: For each scope, the contracts generator MUST produce the descriptor set, the environment profile
  manifest and the cel-go env YAML, under the drift check. Nobody writes them by hand. (Source: "The
  environment profile manifest"; constitution II; design plan, Phase 2.)
- **FR-007**: A manifest MUST hold the descriptor set's name and the SHA-256 of its exact bytes, each variable
  with its CEL type, each enabled extension with its pinned version, the checker options set explicitly, the
  checkers of record, the container and the manifest version. `cross_type_numeric_comparisons` and
  `homogeneous_aggregate_literals` MUST both be `false`. (Source: "The environment profile manifest".)
- **FR-008**: The first profile MUST enable the `math`, `optional`, `lists` and `sets` extensions, each at a
  version that both engines implement, and no profile MAY enable `bindings`. An extension that no shipped rule
  uses MAY be removed later, as a profile change. (Source: owner, 2026-11-28 (clarify); ADR-0020, amended
  2026-11-28; "The environment profile manifest".)
- **FR-009**: The profile digest MUST be the SHA-256 of the manifest's canonical JSON under RFC 8785, never of
  protobuf bytes or the env YAML. The generator MUST refuse a manifest with a float, a non-ASCII string or an
  integer `n` with |n| > 2^53 - 1. (Source: "The JCS digest", amended 2026-12-01.)
- **FR-010**: A committed test vector MUST hold a manifest, its canonical bytes and its digest. It covers key
  order, escaping, both integer bounds (±(2^53 - 1)) and the absence of a trailing newline. The compile tool and
  the host MUST each reproduce it byte for byte in CI. (Source: "The JCS digest"; design plan, Phase 2.)

**Contracts**

- **FR-011**: The environment profile manifest, the rules bundle and the rule-scope file MUST each be a
  contract with its one source in `contracts/`, provisional at `0.1.0`. Their models, types and reference pages
  MUST be generated from that source. (Source: ADR-0017; constitution II; "Compilation and the rules bundle";
  owner, 2026-11-28 (clarify sign-off).)
- **FR-012**: Each rule list MUST have its own bundle. A bundle's identity MUST be the profile digest, the
  checker (the cel-go version and the tool's version) and the SHA-256 of the exact payload bytes of its
  expressions, the explanation's included when the list has one. The bundle MUST also carry the rule list's
  path relative to its origin's root (FR-046): benchhand's installed package data, the provider's package folder,
  or `design/rules/` for a project's list, whose bundle sits elsewhere. It also carries the list's output type
  and the SHA-256 of its exact source bytes. (Source: "Compilation and the rules
  bundle", amended 2026-11-28; analyze check C1.)
- **FR-013**: The bundle of one of benchhand's own lists, and of a policy provider's, MUST sit next to its
  `.celpolicy` file. A project's own lists MUST live in `design/rules/`. The host MUST write a project list's
  bundle under `.benchhand/rules/`, at the list's path relative to `design/rules/` with the bundle's file name.
  So no generated output goes into `design/` (lead decision 002-Q1; spec 003, FR-001; ADR-0023). The
  bundle contract MUST name the bundle's file name, derived from the list's. The choice MUST be recorded in
  ADR-0020's open items as decided. (Source: owner, 2026-11-28 (clarify); lead decision 002-Q1, 2026-11-28;
  "Open items"; capability question `user-bundle-location`.)
- **FR-014**: A scope MUST be declared in a scope file next to the contracts. The file points each variable at
  a schema node and lists the fields the scope leaves out, and the generator reads scopes only from it. The
  choice MUST be recorded in ADR-0020's open items as decided. (Source: owner, 2026-11-28 (clarify); "Open
  items"; capability question `user-bundle-location`.)
- **FR-043**: The rule-scope contract MUST describe a scope file: each scope's name, each variable with the
  schema node it points at, and the fields the scope leaves out. The generator MUST validate the scope file
  against it before it reads any scope, and MUST refuse a file that fails with a named finding. (Source: owner,
  2026-11-28 (clarify sign-off); ADR-0017; RULE-08.)

**The compile tool**

- **FR-015**: One compile tool MUST be pinned to one cel-go version and its matching policy module. Before it
  builds an environment, it MUST verify the descriptor-set bytes against the manifest and refuse a mismatch. It
  MUST build its environment from the manifest with explicit options and append no extension. (Source: ADR-0020,
  "Compilation and the rules bundle".)
- **FR-016**: The compile tool MUST refuse an extension version outside its own inventory and a manifest option
  it can't set. (Source: "The environment profile manifest".)
- **FR-017**: The compile tool MUST compile only the restricted profile: a `name` and a `rule` with one
  first-match `match` block, in which every choice has an `output`, every choice but the final one has a
  `condition`, and the final one has none. It MUST refuse `variables`, `aggregate`, a nested `rule`, `imports`
  and every other excluded field before the policy compiler runs. (Source: "The restricted
  cel-policy profile"; `docs/contract/flow.md`, "Rule lists".)
- **FR-018**: The compile tool MUST refuse a list whose compiled result type differs from its kind's slot type:
  `list(string)` for `checks_by_iteration` and `rigor`, and `string` for `dispatch` and `fidelity`. (Source:
  "The restricted cel-policy profile"; `docs/contract/flow.md`, "Rule lists".)
- **FR-019**: The compile tool MUST refuse a list in which only some choices have an `explanation`. For a list
  whose choices all have one, it MUST compile the explanations as a second checked expression and refuse it
  when its result type isn't `string`. (Source: ADR-0020, amended 2026-11-27 by the owner.)
- **FR-020**: The compile tool MUST write each compiled list into its own bundle of the bundle contract, with the
  identity and the fields of FR-012, at the destination FR-013 gives its origin: next to the list for
  benchhand's and a provider's lists, and under `.benchhand/rules/` when the host compiles a project's list.
  (Source: "Compilation and the rules bundle", amended 2026-11-28; lead decision 002-Q1.)
- **FR-021**: CI MUST compile benchhand's own rule lists into their shipped bundles, and MUST fail when a
  shipped bundle is stale. (Source: "Compilation and the rules bundle"; design plan, Phase 2.)
- **FR-041**: Compiling a rule list MUST be one operation, run by the same pinned tool at the same version
  whether CI, the host (FR-040) or `benchhand rules compile` runs it. It covers FR-015 to FR-020 and the
  presence lint of FR-031, and it writes the list's bundle. Its callers differ by origin:
  - CI compiles benchhand's own lists, and writes each bundle next to its list;
  - a provider's author compiles the provider's lists with `benchhand rules compile` in the provider's source
    folder, and writes each bundle next to its list. The host refuses a provider's stale bundle instead of
    compiling it (FR-024);
  - the host compiles a project's own lists, at a load (FR-040) or when `benchhand rules compile` names the
    project, and writes each bundle under `.benchhand/rules/` (FR-013, FR-045).

  Spec 009 owns the command and its interface, and distribution (list item 42) ships the tool. (Source: owner,
  2026-11-28 (clarify); ADR-0020, amended 2026-11-28; analyze check T4.)

**The host adapter**

- **FR-022**: The host MUST check standalone expressions and evaluate every rule with `cel-expr-python`, behind
  one adapter with the operations `load`, `check`, `program`, `eval` and `identity`. No other CEL engine MAY run
  in benchhand. The compile tool MUST run on the host's load path only to compile a project's own list
  (FR-040), and never evaluates a rule. (Source: "Engine roles", amended 2026-11-28; design plan, "CEL
  pipeline".)
- **FR-023**: Before it builds an environment, the adapter MUST hash the descriptor-set bytes it loaded and
  refuse them when they differ from the manifest's SHA-256. It MUST refuse an extension version outside its own
  inventory and an option it can't set. (Source: "The environment profile manifest".)
- **FR-024**: At load, the host MUST:
  1. refuse a descriptor set that doesn't match the manifest, and stop the load. The refusal names the file and
     reinstalling benchhand as the action, because no command repairs an installed file;
  2. build its environment and compute the profile digest;
  3. judge each rule list's bundle. FR-045 alone sets the order of the checks and the one recovery table, each
     judgement with its own reason: `missing`, `malformed`, `wrong_list`, then the stale judgements (profile
     digest, checker of record, source SHA-256) and `payload_mismatch`.
  For one of benchhand's own lists or a policy provider's, a bundle that fails any judgement of that table MUST
  stop the load. The refusal names the file and `benchhand rules compile`. A project's own list follows
  FR-040 instead. (Source: "Compilation and the rules bundle", amended 2026-11-28; owner, 2026-11-28
  (clarify); RULE-08.)
- **FR-025**: After those checks, the host MUST evaluate each compiled expression without checking it again.
  (Source: "Compilation and the rules bundle".)
- **FR-026**: The adapter MUST check a standalone expression against its scope's manifest. It MUST return every
  issue with its line and column, and the expression's checked output type, so that the flow loader can report
  all issues in one pass and check each slot's type. Standalone expressions MUST NOT enter a rules bundle.
  (Source: "Standalone expressions". The loader's reporting is spec 001's FR-004.)
- **FR-027**: Before a rule runs, the adapter MUST validate the activation against its scope's schema: each
  variable against the schema node the scope file points it at, before the variable is read as the scope's typed
  message with unknown fields ignored. An activation that fails MUST give a named finding without reaching the
  rule. The records the activation is built from are validated by spec 001 (its FR-007), through the record
  store's contract read (`record/store.py`, `read_record`, on the Phase 1 validator); the adapter doesn't
  validate them again. (Source: "Presence semantics"; RULE-08; ledger 002-M4, 002-M8, 007-M5.)
- **FR-028**: A rule whose evaluation fails MUST give a finding with UNKNOWN coverage, never a pass. (Source:
  "Engine roles"; RULE-05; constitution V.)
- **FR-029**: When the matching choice of a list has an explanation, the host MUST evaluate the explanation's
  compiled expression on the same input as the output's. The finding's text MUST be its result. (Source:
  ADR-0020, amended 2026-11-27.)
- **FR-030**: Each list's result MUST carry its own finding: a dispatch `"unknown"` gives `cel.dispatch.unknown`,
  and a failed evaluation gives `cel.eval.unknown` (FR-028). UNKNOWN coverage, never a pass, MUST be recorded for
  the result that spec 001's merge gives. A contributed list's `"unknown"` is a no-match that the merge lets
  fall through to the next list. A failed evaluation is never a no-match and never falls through. (Source:
  "The restricted cel-policy profile"; design plan, "Rule lists", with RULE-05 and ledger 002-M9;
  `docs/contract/policy.md`, "Provider contributions".)


**The presence lint**

- **FR-031**: The presence lint MUST refuse a bare read of an optional or a nullable field that no `has()` guard
  protects, and a `has()` on a required scalar. A read through the optional syntax, such as `a.?b`, and a value
  taken with `orValue`, count as guarded. The lint MUST run on standalone expressions and on rule-list sources,
  and report each refusal with its location. A refused standalone expression MUST stop the load, and a refused
  rule list MUST fail its compile. A read is guarded only where its own `has()` decides it: in the right operand
  of `&&` after `has(p)`, in the right operand of `||` after `!has(p)`, in the first branch of
  `has(p) ? x : y`, or in the second branch of `!has(p) ? x : y`. A guard protects only its own path:
  `has(a.b.c)` doesn't guard a
  read of an optional `a.b`, and every optional or nullable field on a read's path needs its own guard or an
  optional read. Both lints MUST run one shared case file covering short-circuit guards, negated guards,
  optional ancestors and optional reads with a fallback, and give the same verdict on each case. (Source:
  "Presence semantics"; owner, 2026-11-28 (clarify); critique C4.)

**benchhand's rule lists**

- **FR-032**: benchhand MUST ship one rule list of each kind: `checks_by_iteration`, `dispatch`, `fidelity` and
  `rigor`. Each has the output type and the last choice of the flow contract's table. Every list but dispatch
  MUST end with an explicit default of its output type, and dispatch MUST end with `"unknown"`. (Source: design
  plan, "Rule lists"; `docs/contract/flow.md`, "Rule lists".)
- **FR-033**: The shipped lists MUST carry the prototype's tables as the fixture of the reference commit writes
  them. The ported oracle cases MUST give the prototype's values through the compiled bundles. The lists SHOULD
  use the enabled extensions where an extension makes a rule clearer. (Source: constitution VIII; ADR-0012;
  owner, 2026-11-28 (clarify); `reference/skills/cad-record/tests/test_fail_fast.py:93`,
  `reference/skills/cad-record/tests/test_fail_fast.py:103`,
  `reference/skills/cad-design/tests/test_process_checks.py:862`.)
- **FR-034**: The test stand-in that evaluates rule lists with every variable untyped MUST be replaced by the
  typed environment and the compiled bundles. (Source: "The supported-profile gate".)

**Conformance in CI**

- **FR-035**: For every profile, the compile tool MUST pass in CI:
  - the accept, reject, profile and presence cases;
  - the reject cases for a wrong field, a wrong operand type, an omitted field and an undeclared variable;
  - a refusal fixture for each excluded cel-policy feature and for a wrong slot type;
  - the explanation cases;
  - the three stale-bundle cases: an edited source, another profile's digest and a checker not of record.

  The host MUST pass the same typed cases, with the presence cases run through the activation path. It MUST also refuse the stale bundles of a provider, recompile those of a project (FR-040), and evaluate every compiled expression the tool shipped to its expected value, explanations included. The tamper cases are dropped (ADR-0026). (Source: "The supported-profile gate"; owner, 2026-11-28 (clarify); ADR-0026.)
- **FR-036**: Both checkers of record MUST check every standalone expression that benchhand ships, and both
  MUST accept it with its slot's output type. CI MUST fail when they disagree on whether it checks or on its
  output type, when both refuse it, and when both accept it with a type other than its slot's. (Source: "The
  supported-profile gate"; critique C2. The shipped expressions come from spec 001's flow definition.)
- **FR-037**: The CEL specification's simple tests MUST run on both engines against a committed failure
  baseline. The suite starts as the research's subset of 1,640 tests. A missing engine, a new failure or a new
  pass MUST fail the run. (Source: "The supported-profile gate".)
- **FR-038**: Each adapter MUST have a test that it refuses an unknown extension version at load, and a
  refusal fixture for descriptor-set bytes that differ from the manifest, refused before any environment is
  built. (Source: "The supported-profile gate".)
- **FR-042**: Before a profile ships, the conformance run MUST prove each enabled extension on both engines,
  with cases that check and evaluate its functions on each. An extension that fails on either engine MUST give
  a named finding that names the extension, its version and the engine, and MUST fail CI. The finding MUST be
  reported to the owner, and the extension MUST NOT leave the profile without the owner's decision. (Source:
  owner, 2026-11-28 (clarify).)

**Project and provider bundles**

- **FR-039**: The host MUST read the bundle of a policy provider's list from next to the list, and of a
  project's list from `.benchhand/rules/` (FR-013), and judge it by FR-024 before it hands the list to the flow
  engine. It MUST NOT write into a provider's package. (Source: "Compilation and the rules bundle", amended
  2026-11-28; lead decision 002-Q1; `docs/contract/policy.md`, "Provider contributions"; design plan, "Policy
  providers".)
- **FR-040**: When the host loads a project's own rule list whose bundle is missing, malformed, stale or bound
  to another list (the table of FR-045), it MUST compile the list once (FR-041), write the bundle under `.benchhand/rules/`
  (FR-013) and evaluate the new bundle. The load MUST report each list it compiled, with the reason. A list that
  doesn't compile, or a compile tool that is missing from the install, MUST stop the load with a finding that
  names the list and the reason, and no older bundle of that list MAY be evaluated. A load, the compile
  included, MUST leave `design/`, sealed and released output and the flow state unchanged. Its only writes are
  the bundles under `.benchhand/rules/`. There is no MAC, no per-user key and no `cel.bundle.key_unavailable`
  warning (ADR-0026). (Source: owner, 2026-11-28 (clarify), and ADR-0020 as amended then; constitution VI; lead
  decision 002-Q1 and spec 011 conformance item 3.)

**Trust, confinement and bounds**

- **FR-045**: The host MUST judge a compiled bundle in one fixed order and recover from each judgement by the same table. Before it deserializes a payload, it checks in this order:
  1. the bundle's size against the fixed artifact cap (FR-048). The cap stops the read, and the table below governs the recovery: an oversized project bundle is judged `malformed`, and an oversized benchhand or provider bundle is refused with `cel.limit.exceeded`;
  2. its JSON against the bundle contract, each payload's base64 form included, reason `malformed` (`cel.bundle.malformed`);
  3. its `rule_list` against the expected list path, scope, kind and output type, reason `wrong_list` (`cel.bundle.wrong_list`);
  4. the profile, checker and source judgements of FR-024 step 3: the recorded `profile_sha256` against the computed profile digest (which already binds the descriptor set), the checker against the manifest's checkers of record, and the recorded `source_sha256` against the SHA-256 of the list's bytes. A difference is stale, with the reason `profile_changed`, `checker_changed` or `source_changed`;
  5. each payload's SHA-256 over its base64-decoded bytes, reason `payload_mismatch`.

  A payload that then fails to deserialize as a `CheckedExpr` is `malformed` too. A bundle with no file is `missing`. `RulesBundle` carries no descriptor-set digest, so none is compared here. The host checks the loaded descriptor set against the manifest (FR-023, FR-024 step 1) before any bundle, and a mismatch refuses the load with its own finding and the action "reinstall benchhand", for every origin. It never triggers a recompile.

  Recovery, one table for every judgement above (`missing`, `malformed`, `wrong_list`, any stale reason and `payload_mismatch`):

  | Origin of the list | Outcome |
  | --- | --- |
  | A project's own list | Recompile once (FR-040), write the bundle under `.benchhand/rules/` and evaluate the new bundle. The load reports each compile with its reason. An oversized project bundle is rebuilt once, with the reason `malformed`. A compile that fails stops the load (FR-040). |
  | One of benchhand's own lists, or a provider's list | Refuse the load with a finding that names the file and `benchhand rules compile`. An oversized bundle is refused with `cel.limit.exceeded` naming the cap. |

  A bundle isn't signed: there is no MAC and no per-user key. (Source: ADR-0026; ADR-0020, stale-bundle cases; analyze check C1, as history.)
- **FR-046**: The host and the compile tool MUST read and write only paths that resolve inside the root their origin allows, and read only regular files. The roots are benchhand's installed package data for its own lists, manifests and descriptor sets; the provider's package folder for a provider's lists and bundles; `design/rules/` for a project's lists; and `.benchhand/rules/` for a project's bundles. A path outside its root, or a file that isn't regular, MUST be refused with `cel.path.outside_root` naming the path as given. Within a tool call, the loader reads each input it reports (FR-050) through the file handle that spec 011's step interface returns (its FR-065). The host MUST read a project list's bytes once, pass those bytes to the compile tool, and check that the published `source_sha256` is the SHA-256 of those bytes. A bundle MUST be published whole: written to a temporary file in its folder, then renamed into place. A reader or a concurrent compile never sees a partial bundle. No compile MAY write to a list source, `design/`, sealed or released output, or a provider's package. (Source: ADR-0026; spec 011, FR-065.)
- **FR-047**: The host MUST run only a compile tool whose origin it trusts, and MUST establish that before it
  runs the tool's `version`. It MUST look in this order:
  1. the absolute path that the installed `benchhand-celcheck` distribution lists;
  2. a development build, only when one is explicitly selected: the path in the environment variable
     `BENCHHAND_CELCHECK`. A selected path MUST be absolute, a regular file and outside the loaded project;
  3. otherwise none, which gives `infra.celcheck.missing` naming `BENCHHAND_CELCHECK`.

  The host MUST NOT find a tool in benchhand's source checkout without that selection, and MUST NOT take one
  from the loaded project, the working folder or `PATH`. It MUST launch the tool with a list of arguments and no
  shell, in a fresh temporary working folder, with an environment holding only the variables the tool needs.
  (Source: security review S3; CWE-426; spec 009, research R9; lead decision on the analyze check's tool-lookup
  item.)
- **FR-048**: The pipeline MUST bound what it reads and runs, and refuse past a bound with
  `cel.limit.exceeded` naming the bound, before a partial result exists. The bounds are:
  - a rule-list source: the fixed 4 MiB text-read cap, shared with record and flow reads;
  - a bundle, manifest or descriptor set: a fixed 4 MiB. The cap stops the read. For an oversized project bundle, FR-045 governs the recovery and the cache is rebuilt once; for an oversized benchhand or provider bundle, manifest or descriptor set, the load refuses with `cel.limit.exceeded`;
  - the JSON nesting depth: a fixed 64;
  - the expression nesting depth: a fixed 32, the limit of cel-expr-python's parser, which the host reports as
    `cel.limit.exceeded` (bead bhn-ronp). History: this was a fixed 64, which the parser's limit of 32 made
    unreachable;
  - a compile's time: a fixed 10 seconds;
  - the tool's output: a fixed 1 MiB;
  - the tool's error stream: a fixed 64 KiB.

  No bound is a setting. Every bound is a constant in code (ADR-0024, amendment; ADR-0026, cut 8 and security
  cut S25; `benchhand_core.cel.limits`), and the old keys (`cel.max_source_bytes`, `cel.max_artifact_bytes`,
  `cel.max_json_depth`, `cel.max_expression_depth`, `cel.compile_timeout_seconds`, `cel.max_output_bytes`,
  `cel.max_error_bytes` and `cel.max_authored_text_bytes`) are retired. The host stops a compile tool that
  runs past its time and refuses with `cel.compile.timeout`. It stops one whose output passes its bound and
  refuses with `cel.limit.exceeded`. In both cases it evaluates no bundle from that compile. The host cuts the error stream at its
  bound and drops it (FR-049), and the compile goes on.

  No bound caps the size of an activation list: spec 001 retired its activation-entry bound (its FR-063,
  ADR-0026). So even a local, trusted rule can stall a load. Evaluation cost bounds are
  deferred under the open question `cel-evaluation-cost`. They go to the spec that first lets a less-trusted
  party supply a rule or an activation, which no phase of the design plan holds yet, and that spec MUST add
  them first. In Phase 2 every rule comes from benchhand, an installed provider or the project's own author,
  and every activation from the local record. (Source: security review S4, with CWE-400 and CWE-770; design
  plan, "Kubernetes controls", and ADR-0020; the lead's limits and evaluation-cost rulings at the analyze
  check.)

- **FR-049**: A finding MUST carry its code, its file, its line and column where they apply, and a message
  built from the scope's names and types. It MUST NOT carry the compile tool's raw error stream, an activation
  value, or source text beyond the names of the identifiers involved. The host MUST drop the
  tool's error stream after its bound and keep only its structured findings. Authored text is the one
  exception, and one policy covers both kinds:
  - an explanation's result (FR-029) may show a value the explanation reads on purpose. That is the one
    documented interpolation of an activation value;
  - a design-parameter rule's message (FR-044) is a literal of the part record. Its finding adds the names of
    the part, the rule and the parameters, never their values.

  The host MUST bound authored text to a fixed 1 KiB (a constant, not a setting; key `cel.max_authored_text_bytes` is retired, security cut S25), and escape control characters in it. No contract that a scope
  points at holds a credential, so authored text shows design data. The host doesn't scan or mask it (ADR-0026). (Source: security review S5; CWE-532; analyze check S5.)
- **FR-050**: A load MUST return a `RuleLoadReport` to its caller, a refused load included. It lists every
  rule list, bundle, manifest and descriptor set the load read, each by its spec 011 root (the project
  folder, `package` for benchhand's installed files, `provider` for a provider's) and a path relative to it;
  every bundle it wrote; and each policy provider whose lists it applied. A refused load lists every input read
  before the refusal. The loader reads each input once, through the handle of FR-046, and evaluates only the
  bytes it read there, so the calling tool's stamp is a digest of the bytes the load used. The
  calling tool stamps the inputs; the adapter neither stamps nor audits. (Source: critique C7; spec 011, FR-051
  and FR-065; spec 011 conformance item 8; analyze check C7.)
- **FR-051**: The adapter MUST refuse an activation value that its typed message can't hold, such as a JSON
  integer outside the 64-bit range of its field, with `cel.activation.unrepresentable` naming the variable and
  the field path, and MUST NOT evaluate the rule. It MUST NOT round or truncate such a value. (Source: critique
  C10.)
- **FR-052**: The compile time of FR-048 is a fixed constant, not a setting, and `benchhand.toml` holds no
  `cel` table (security cut S25). The supported way to select the development build of FR-047 is
  the environment variable `BENCHHAND_CELCHECK`. `Cel.Settings.CelSettings` from `contracts/cel/settings.tsp`
  keeps the optional `celcheck_path` field, which no `benchhand.toml` composes and the host's lookup doesn't read.
  A project's `benchhand.toml` MUST NOT select the development build, because a project is data: it can't pick
  the program that compiles it. (Source: lead decisions on the analyze check's limits and tool-lookup
  items; lead review rulings, 2026-11-29.)

### Key Entities

- **Rule scope**: the variables one kind of rule or one expression slot sees. Each variable points at one node
  of a published schema, and some fields may be left out.
- **Descriptor set**: the typed messages generated for a scope, identified by the SHA-256 of its bytes.
- **Environment profile manifest**: one per scope. It holds the descriptor set's hash, the variables, the
  extensions, the checker options and the checkers of record, and it is a contract.
- **Profile digest**: the SHA-256 of the manifest's canonical JSON. A bundle is bound to it.
- **Test vector**: a manifest, its canonical bytes and its digest, which both engines reproduce.
- **Rule list**: an ordered first-match list of one kind. The kind fixes its output type, and the list may
  carry an explanation on every choice.
- **Scope file**: the file next to the contracts that declares every scope: each variable's schema node and
  the fields each scope leaves out. Its shape is the rule-scope contract.
- **Rules bundle**: one compiled rule list, next to its source for benchhand's and a provider's lists, and under
  `.benchhand/rules/` for a project's list. It holds the output expression, an explanation
  expression when the list has explanations, the list's path relative to its origin's root, its output type and
  its source hash. It is identified by the profile digest, the checker and the payload hashes, and it is a
  contract. A bundle carries no MAC and no key.
- **CEL settings**: the `cel/settings` contract, which holds only `celcheck_path`. No `benchhand.toml` composes it,
  and the host doesn't read it. The compile time is fixed at 10 seconds, and `BENCHHAND_CELCHECK` selects a
  development build (FR-048, FR-052).
- **Checker of record**: an engine and version whose bundles or checks the host accepts: the compile tool for
  rule lists, and the host's engine for standalone expressions.
- **Standalone expression**: a CEL expression in the flow definition or a contribution, checked at load and
  never bundled.
- **Failure baseline**: the committed list of CEL specification tests that each engine is known to fail.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All four reject cases (a wrong field, a wrong operand type, a read of an omitted field and an
  undeclared variable) are refused by both checkers in every shipped scope, and none of them is ever evaluated.
- **SC-002**: Each of the seven non-structural shapes gives exactly one refusal that names its path and reason,
  and no path in a shipped scope is typed `dyn`.
- **SC-003**: Every stale-bundle case of story 3 (an edited source, another profile, a checker not of record, a malformed bundle, a payload that differs from its digest) is refused at load with a finding naming the file, for a provider's bundle. So are a list with no bundle and a bundle bound to another list. Each bundle refusal names `benchhand rules compile`. A descriptor set that differs from its manifest is a separate refusal for every origin and names reinstalling benchhand (FR-024).
- **SC-004**: The ported prototype oracle cases give the prototype's values through the shipped bundles.
- **SC-005**: Across the conformance suite, no rule whose evaluation fails, and no dispatch result of
  `"unknown"`, is recorded as a pass.
- **SC-006**: Both engines reproduce the test vector byte for byte. Both checkers agree, on whether it checks
  and on its output type, for every standalone expression that benchhand ships.
- **SC-007**: Editing any shipped rule list without recompiling fails CI.
- **SC-008**: The CEL specification run shows no change against the committed baseline on either engine.
- **SC-009**: A maintainer can act on each refusal from its fields and its message: the file is in `path` or
  `host_path` and the location in `line` and `column`, where one applies, the message names the cause and not the
  place, and `action` names the command to run. A standalone expression has no file, so its message states the
  position and its finding has no path, line or column.
- **SC-010**: A project list with no bundle, and one with each other judgement of FR-045's table (a malformed
  bundle, a bundle bound to another list, each stale reason and a payload that differs from its digest), loads after
  one compile by the host with no command run by hand. Every such compile appears in the load's report. A project
  whose descriptor set differs from the manifest is refused instead, with the reinstall action.
- **SC-011**: Each of the four enabled extensions passes its conformance cases on both engines, or the run fails
  with a finding that names it.

## Assumptions

- **Phase.** This spec is Phase 2 work (design plan, Steps). It defines what compiling a rule list does
  (FR-041). Spec 009 (CLI) owns `benchhand rules compile`, and distribution (list item 42) ships and publishes
  the `benchhand-celcheck` wheel. Until that wheel exists, the host's compile (FR-040) and CI use the tool built
  from the repository, selected explicitly through `BENCHHAND_CELCHECK` (FR-047).
- **Decided at clarify.** The owner settled ADR-0020's open items for this spec on 2026-11-28 (see
  Clarifications), and the decisions amend ADR-0020.
- **Tools and middleware.** This spec adds no MCP tool. Spec 011 (tool contract and middleware) owns the tool
  descriptors and the middleware chain, so the way a load reports its compiles and refusals to the agent is
  spec 011's and spec 001's. This spec defines only what each report says.
- **Records.** Each record that enters a rule has already been validated against its JSON Schema when the record
  store read it (`record/store.py`, `read_record`, on the Phase 1 validator), and spec 001 validates each record
  it reads (its FR-007). The adapter validates only the activation (FR-027).
- **The flow's variables.** The variables that each flow slot sees, such as the version, the full check, the
  previous human gate, the policy and the answer, follow the flow definition of spec 001 and the prototype
  fixture. Spec 001 writes them as the `Flow.Activation` contract models, and the scopes of the flow slots and
  the rule-list kinds point at those models. This spec types them, and spec 001 decides what they are.
- **No feature flag.** Nothing on `main` loads a flow yet, so the pipeline has no user surface until spec
  001's loader calls it.
- **Out of scope.** The following stay outside this spec:
  - the enum lint and a fallback evaluator, neither decided (ADR-0020, "Open items");
  - cost budgets, collection bounds and a runtime limit, which the plan defers (design plan, "Kubernetes
    controls"). The evaluation cost budget waits under the open question `cel-evaluation-cost` (FR-048);
  - the merge of contributed lists, the out-of-domain handling of a fidelity or dispatch result, and the
    refusal of a literal `"none"` in the flow's fidelity list. Spec 001 owns them;
  - the run of the checks a gate reads. Check orchestration owns it (capability `check-orchestration`, Phase
    4), and IR-043 is deferred there;
  - the default policy provider itself, which has no phase.
- **Dependencies on other specs.**
  - Spec 001 (flow engine and gate policy): its loader reports standalone-expression issues through this
    spec's adapter (FR-026), and its flow definition supplies the expressions that FR-036 checks. It evaluates
    the lists only from bundles this spec verified or compiled.
  - Spec 009 (CLI) builds `benchhand rules compile` on the compile of FR-041.
  - Distribution (list item 42) ships the compile tool that FR-040 needs in every install.
  - The spec that owns scoped re-approval (ADR-0019) defines the approval-scope selector, which FR-002 gives a
    scope.
  - The record store's contract read (`record/store.py`, `read_record`) and the Phase 1 validator, which
    validate each record before spec 001 builds an activation from it (FR-027). Spec 007 isn't a dependency.
  - Spec 011 (tool contract and middleware): the calling tool opens the load's inputs through its step
    interface and stamps them (its FR-065), and FR-050's report names them by its roots.
  - Spec 005 (record model extensions) owns the quantity type and a part's design parameters, which FR-044's
    scope types.

## Current state

On `main` at `bb817137`:

- **Contracts.** `common/cel` (0.1.0, provisional) is the one CEL expression type, and it checks only for a
  non-empty string. `flow/rules` (provisional) describes the restricted profile, the four kinds and their output
  types. `policy/contribution` (0.1.0, provisional) holds the merge rules. The profile manifest, rules bundle
  and rule-scope contracts don't exist.
- **Fixture.** The prototype's flow at `412b5d9` with its four rule lists. They use only core CEL: `has`, `all`,
  `exists`, `filter`, `size`, `startsWith` and `endsWith`. None of them needs an extension.
- **Test stand-in.** A test helper evaluates the lists' first-match semantics on `cel-expr-python` with every
  variable untyped, and the rule-list and policy contract tests use it. It evaluates an explanation directly,
  not as a second compiled expression.
- **Engines.** `cel-expr-python` 0.1.4 is a dev dependency only. The repository has no Go toolchain.
- **Generator.** The contracts generator writes schemas, models, types and reference pages. It has no scope
  check and writes no descriptor set, manifest or env YAML.
- **Not built.** Scopes, the generator targets, the three contracts, the canonical digest and its vector, the
  compile tool, the bundles, the host adapter and its compile, the presence lint, benchhand's own rule lists,
  the CI steps and the conformance gate.

## Traceability to the earlier blocks

Each FR against the block and requirement of `docs/specs/cel-pipeline.md` it came from.

| FR | Earlier block | Earlier requirement |
|---|---|---|
| FR-001, FR-002 | CP-1 | REQ-1 |
| FR-003, FR-004 | CP-1 | REQ-2 |
| FR-005 | CP-1, CP-3 | REQ-3 |
| FR-006 | CP-3, CP-5 | REQ-4 |
| FR-007 | CP-5 | REQ-4 |
| FR-008 | CP-5 | REQ-13, REQ-17, replaced by the owner's 2026-11-28 answer |
| FR-009 | CP-4 | REQ-5 |
| FR-010 | CP-4, CP-6 | REQ-6 |
| FR-011, FR-012, FR-013 | CP-2 | REQ-7 |
| FR-014 | CP-1 | REQ-1 |
| FR-015, FR-016 | CP-6 | REQ-8, REQ-13 |
| FR-017, FR-018, FR-019 | CP-7 | REQ-9 |
| FR-020 | CP-8 | REQ-7 |
| FR-021 | CP-11 | REQ-10 |
| FR-022 | CP-9 | REQ-11 |
| FR-023 | CP-9 | REQ-13 |
| FR-024, FR-025 | CP-9 | REQ-12 |
| FR-026 | CP-9 | new: ADR-0020, "Standalone expressions" |
| FR-027 | CP-9 | new: ADR-0020, "Presence semantics" |
| FR-028 | CP-9 | REQ-11 |
| FR-029 | CP-9 | REQ-19 |
| FR-030 | CP-11 | REQ-16 |
| FR-031 | CP-10 | REQ-14 |
| FR-032, FR-033 | CP-11 | REQ-15 |
| FR-034 | CP-9 | REQ-11 |
| FR-035, FR-038 | CP-13 | REQ-18 |
| FR-036 | CP-12 | REQ-18 |
| FR-037 | CP-13 | REQ-18 |
| FR-039 | CP-9 | REQ-7, REQ-12 |
| FR-040 | CP-9 | new: owner, 2026-11-28 |
| FR-041 | CP-6 to CP-8 | new: owner, 2026-11-28 |
| FR-042 | CP-13 | new: owner, 2026-11-28 |
| FR-043 | CP-1, CP-2 | new: owner, 2026-11-28 |
| FR-044 | none | new: decision bead `bhn-hdy4`, 2026-11-28 |
| FR-045 to FR-049 | CP-6, CP-8, CP-9 | new: security review S1 to S5, 2026-11-28 |
| FR-050 | CP-9 | new: critique C7, 2026-11-28 |
| FR-051 | CP-9 | new: critique C10, 2026-11-28 |
