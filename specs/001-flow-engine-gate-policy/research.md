<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Flow engine and gate policy

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

The Technical Context has no open "needs clarification" item. Each entry below records a design choice the plan
relies on, in the form decision, rationale, alternatives.

## R1. Where the engine lives

- **Decision**: a module, `benchhand_core.flow`, in `benchhand-core`. The shipped flow, its four rule lists and
  their bundles are package data under `benchhand_core/flow/data/`. The wheel check in `test_core_wheel.py`
  loads the shipped flow from an installed wheel.
- **Rationale**: the package description already names the flow engine (`packages/benchhand-core/pyproject.toml:6`).
  The record service, the evidence assessment and spec 011's chain are in the same package, so the engine calls
  them in-process. Spec 002 puts a list's bundle next to its `.celpolicy` file (002, FR-013), and package data
  keeps them together in the wheel.
- **Alternatives**: a `benchhand-flow` package (rejected: it would depend on everything in core and nothing would
  depend on it alone); the flow in `benchhand-contracts` (rejected: that package holds generated shapes, and
  `flow.yaml` is an instance, not a shape).

## R2. What each flow slot sees: `Flow.Activation`

- **Decision**: one provisional contract, `contracts/flow/activation.tsp`, holds a sealed model for each slot kind
  (gate requirements, edge guards, the VOID scope, the stage checks) and each rule-list kind. The engine builds
  the instance for each evaluation in `activation.py`, from the record, the decision records, the evidence
  assessment and the policy. The variable names follow the prototype fixture where it has them: `version`,
  `full_check`, `light_review`, `prev_human_gate`, `policy`, `answer`, `provisional`, `decisions`, `gates`,
  `record`, `critique`, `stage` and `voided`. Spec 002's scope files point at these models.
- **Rationale**:
  - ADR-0020's structural scopes refuse a `oneOf` whose branches carry shapes. The record's facts are such
    unions (`contracts/record/common.tsp:458`), so the raw record can't be a scope.
  - Much of what a gate reads is derived and stored nowhere, such as `bom.reconciled`, `answer.approved` or
    `prev_human_gate.approved`.
  - A sealed model per slot means a typo or a read of a field the slot doesn't offer fails the check at load
    (FR-004).
  - Spec 002 says it types the variables and this spec decides what they are (002, Assumptions), which needs a
    contract node for each (M3).
- **Facts with no producer yet** (ledger 002-M3; critique C7): a late fact, one whose producer lands after
  Phase 2, is an optional field of its activation model, and the shipped requirement guards it with `has()`.
  An absent fact fails the requirement, so the gate doesn't pass, which matches RULE-05. A field left out of a
  sealed model instead would fail the type check and refuse the whole flow. Each fact the shipped flow needs
  before the freeze has one source:
  - `record.selection.decision`: the manufacturing-selection record's `decision`, on `main`;
  - `record.concept.handoff`, `light_review` and `critique`: `FactReader` in `facts.py`, one method each,
    giving the generated activation part or none. The Phase 2 default gives none. The end-to-end test feeds
    schema-valid synthetic parts through it, and a Phase 4 swap bead connects the producers.
- **Alternatives**:
  - scope the record contracts directly (rejected: the `oneOf` unions above);
  - untyped maps (rejected: ADR-0020 forbids `dyn`);
  - one model for every slot (rejected: a guard could then read `answer`, which only a human step has).

## R3. The key-gate rule in three places

- **Decision**:
  - the `record/policy` schema refuses `auto` on `gates.design_freeze` and `gates.release`, version 2.0.0;
  - the policy service reads `default: auto` as `ask` for those two gates and reports the source `key_gate`;
  - validation reports a gate decision with channel `auto` on either gate, whatever the policy says (FR-034), in
    `record/rules/decisions.py`.
- **Rationale**: constitution IV and FR-027. The schema stops a hand-written policy at read time. The service
  covers the default, which the schema allows by design. Validation catches a decision record written by hand,
  since gates guide and don't secure (ADR-0003). The existing validation rule skips any gate whose mode is `auto`
  (`record/rules/decisions.py:128`), so it changes.
- **Alternatives**: only the loader (rejected: see Complexity Tracking in the plan); a schema rule that refuses
  `default: auto` (rejected: FR-027 keeps `default: auto` valid and leaves both gates at `ask`).

## R4. `when` has no slot

- **Decision**: the loader checks every node that `flow/flow` types as `Common.Cel.CelExpression` or
  `CelExpressions`, found by `$ref` the way `docs/contract/versioning.md` says the interpreter finds them. There is
  no `when` field, so there is nothing to check under that name. M4 asks spec 002 and this spec to drop `when` at
  analyze.
- **Rationale**: FR-004, 002's FR-002, ADR-0020 and the design plan name `when`, but neither the contract nor the
  fixture has it. The edge guard is the edge's condition. Walking the contract's CEL nodes also covers any slot a
  later version adds.
- **Alternatives**: add a `when` field (rejected: no requirement says what it would gate).

## R5. Locations in the flow file

- **Decision**: the loader parses with the record service's strict loader, which refuses a duplicate key with its
  line (`record/formats.py:43`). It then composes the same text into PyYAML nodes and maps each JSON path to the
  start mark of its value. An issue carries the path, the line and column of the expression plus the CEL
  checker's offset inside it, the source line and a caret under the column. A block scalar (`>-`) is mapped line
  by line, so the caret lands on the folded text.
- **Rationale**: FR-003 and FR-004 need a location for every refusal, all in one pass. The strict loader already
  holds the duplicate-key rule, so the flow uses the same one.
- **Alternatives**: `ruamel.yaml` round-trip positions (rejected: a new dependency for what node marks give).

## R6. The CEL seam and the stub

- **Decision**: `cel.py` defines `FlowCel`, a protocol with two operations: `check(scope, expression)`, which
  returns the issues with their offsets and the output type, and `eval(program, activation)`, the name ADR-0020
  and 002's FR-022 use (ledger 002-M2). Spec 002's `CelHost` implements it as it is. Until that adapter lands, the default is `CelHostUnavailable`, which refuses every load
  with the finding `flow.load.cel_unavailable` and names spec 002's adapter. Tests use a stand-in on
  `cel-expr-python`, which checks syntax with every variable untyped, the way `tests/rule_lists.py` does on `main`.
- **Rationale**: FR-004 and FR-005 forbid running anything spec 002 didn't check or verify. A stub that skipped
  the check would ship an unchecked flow, and a refusing one can't (constitution V).
- **What the stand-in can't do**: type-check. The cases of US2 that need types, a requirement that gives a number
  and a field the scope lacks, run only once spec 002's adapter is in, and the tasks mark them so.
- **Swap point**: the `FlowCel` argument of `load_flow`. Spec 002's tasks pass the adapter, and the loader tests
  rerun.

## R7. The Phase 2 transition input

- **Decision**: the Phase 2 service is `transition(state, to=None, version=None, request=None)`. `request` is
  the generated `Flow.Flow.GateDecisionRequest` model on `main`. When the approvals spec's `TransitionRequest`
  lands, the service takes it whole, and `GateDecisionRequest` goes with spec 16's contract change.
- **Rationale**: ADR-0017 forbids a hand-written copy of a shape. `GateDecisionRequest` already holds the
  approval part (status, channel, who, quote, the provisional decision), and `to` and `version` are plain
  arguments. The service needs nothing that isn't generated.
- **Alternatives**: an in-process dataclass shaped like the transition request (rejected: a copy of a wire shape,
  however internal); waiting for spec 16 (rejected: Q1).

## R8. The decision writer seam

- **Decision**: `decisions.py` defines `DecisionWriter`, a protocol whose `render` method takes a generated
  `record/decision` model with the id the boundary assigned and gives the decision file's path and text. The
  write boundary puts that text into its commit and writes it (R17), so the commit, not the writer, decides which
  call gets an id. The Phase 2 default renders through `record.store`'s decision rendering, which refuses a
  duplicate id (`record/store.py:377`).
- **Until spec 16 adds the fields** (M1): a gate decision names its gate, stage and version. The transition it
  approves is the one edge through that gate. In the shipped flow each gate sits on at most one edge, and
  `test_shipped_flow.py` checks that; the loader adds no rule for it. The `release` gate sits on no edge and
  approves no transition: its approval is a step at stage `release` that leaves the stage there (FR-057).
- **Swap point**: the engine's `DecisionWriter` argument. Spec 16's writer replaces the default, and the
  transition tests rerun.

## R9. Staying inside the complexity limits

- **Decision**: each transition runs as a fixed list of step functions over one `TransitionState`: resolve the
  edge, check the order, check the step's requirements, write the decisions, move the stage, derive the next
  actions. Each returns `None` to continue, or a refusal. The gate kinds are a table from kind to its steps, not
  branches.
- **Rationale**: `C901` caps a function at 10 branches and `PLR0913` at five arguments. Spec 011 uses the same
  one-state pattern for its chain (011, research R6).

## R10. Gate state is derived, never stored

- **Decision**: a gate's state is computed on every call from the effective decision records (FR-061) and the
  pending VOIDs:
  - its latest effective `provisional`, `approved` or `void` decision on the version in question;
  - minus any approval that a later VOID reopens: a VOID on gate G reopens G's stage and every later stage for
    which `void_scope` holds, which in the shipped flow are the stages built on the voided version.

  A decision whose commit is pending counts for nothing. A failing full check or a MAJOR light-review finding on
  the provisional version is a pending VOID: it counts as the VOID from the moment the result exists, so the
  stage check, next actions and the guide read the gate as `void` and the stage as the voided stage. When the
  record's `flow.stage` is later than the voided stage, the VOID moves it back there. The transition service
  records a pending VOID at the next transition call that the reopened state allows, before that call's step,
  and a call that the reopened state refuses makes no write of its own. Settling an earlier commit is recovery,
  which its result reports apart (FR-010, FR-017, FR-061). Nothing is cached.
- **Rationale**: constitution VI and SC-009. FR-017 asks for one VOID for the gate, not one per reopened stage,
  so the reopening has to be derived.
- **Alternatives**: a VOID decision per reopened gate (rejected: FR-017 records one VOID); a gate-state table in
  `state.sqlite` (rejected: SC-009).

## R11. The test-only mode override

- **Decision**: `FlowEngine` takes an optional `mode_override`, a mapping from gate id to mode, that the caller
  passes. The server and the CLI never pass it. The policy contract has no such field, and a contract test checks
  that. The override obeys the key-gate rule too: `auto` on design freeze or release is refused.
- **Rationale**: FR-028.

## R12. Service-class scope without its table

- **Decision**: `obligations.py` reads service-class scope through one function. Until spec 007's table and
  `scope.in_scope()` land (007, FR-032 and FR-033; lead 001-Q4), that function says every obligation is in scope.
  Then it calls `scope.in_scope()`, where an unknown or absent class keeps every obligation in scope, and an
  out-of-scope obligation becomes an information finding that names the rule and the class (FR-020).
- **Rationale**: a stub that guessed a scope would rewrite results without a source. Keeping everything in scope
  can block a fit-only prototype wrongly (IR-048 stays open) but never passes an unproved one (RULE-05).
- **Swap point**: that one function.

## R13. Next actions

- **Decision**: `next_actions.py` returns a list of generated `EnvelopeNextAction` models, most useful first, and
  the engine returns them with its status and findings to the caller. Spec 008's builder puts them into the
  envelope (FR-037). The first entry after a refusal is the missing step's transition call, with the `to` and
  `version` the record gives (FR-039).
- **Rationale**: spec 008 owns the envelope and its order. The engine owns only what the gate state allows next
  (FR-038). Spec 008's guide reads the same function (008, FR-017), so the guide and a transition result agree.

## R14. The stage check

- **Decision**: `FlowStageCheck` implements spec 011's `StageCheck.check(context, stage_gate_class)`. It reads
  the current stage from the project's product record and evaluates `stage_checks[class]` against
  `StageCheckActivation`. It returns allowed, or refused with a reason and the next action toward the first stage
  where the class runs. It refuses with `flow.stage_check.unknown` when the record can't be read, the flow has no
  `stage_checks`, or the condition fails to evaluate. Class `none` never reaches it (011, FR-040), and it holds
  no rule for `none`.
- **The shipped conditions** (FR-046, FR-057): `seal` at `layout` and every later stage, `freeze` at
  `design_freeze`, and `release` at `release` with the release gate approved in `gates`. They are written against
  `stage.index` and the stage ids, so a reordering of the stage enum shows up as a check failure, not a silent
  change. A `release` ask refused for want of the approval names the release gate's transition first, with the
  arguments `to: release`, `version` from `flow.frozen.version`, and a `GateDecisionRequest` for gate `release`
  with status `approved`, for the user to complete with an approval. The transition service runs that call as
  the release step (R8), never through edge resolution, since `release` has no edge to itself.
- **The stage**: the check reads the effective stage, with a pending VOID applied (R10), never only the stored
  `flow.stage`.

## R15. Policy-provider contributions as inputs

- **Decision**: `load_flow` takes the contributions as loaded inputs: each provider's name, its
  `PolicyContribution` model and the verified bundles of its rule lists, from spec 002's host (002, FR-039). The
  loader refuses a contribution by FR-006. The merge runs by FR-035 and FR-036. Phase 2 tests use synthetic
  contributions, because no policy provider has a phase (002, Assumptions).
- **Provenance**: a contribution is reported under the stamp's `providers`, with the provider's name and version
  and the sha256 of its contribution files (M10).

## R16. The design freeze

- **Decision**: when the design-freeze gate's human step passes, `freeze.py`:
  1. reads the sealed version and its manifest sha256 through spec 003's seal service (until then, the evidence
     reader), and reads each cited file once;
  2. runs `record.evidence.assess` on it, and hashes the same bytes for the evidence digest;
  3. refuses, naming the refusal, when the acceptance is refused, when spec 003's presence check finds cited bytes
     absent, or when its collision check finds the label collided (ledger 003-M1);
  4. assembles the decision and the marker `flow.frozen {version, manifest_sha256, decision, evidence_sha256}`
     as the targets of one record transaction (FR-061; superseded by ADR-0026: it once assembled a flow
     commit);
  5. refuses with `flow.write.conflict` when a record file it read was edited meanwhile (FR-061). There is no
     second verification of the manifest or the cited bytes: the assessed bytes are the digest input (FR-065;
     superseded by ADR-0026: the earlier `flow.freeze.changed` re-check);
  6. otherwise writes the transaction (FR-061; superseded by ADR-0026: it once published a flow commit and
     completed it). The marker keeps the digest of the assessed bytes, so a later check of the freeze sees a
     change after the write as a mismatch.

  The digest is the acceptance digest in `record/evidence/digest.py`, which hashes the cited files' bytes.
  `freeze.py` also holds the frozen-marker reader, which spec 003's baselines read (003 bead `bhn-psgd`).
- **Rationale**: FR-047 to FR-049. The assessment and the digest exist on `main`, so the freeze adds no second
  way to judge evidence.

## R17. The write boundary (added at analyze, revised at the analyze check)

*Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md). FR-061 now uses one record transaction under the project lock. Only the text below the History marker is history; the amendment above it is live.*

- **Amendment (bead bhn-mol-g7o.7)**: the write boundary of FR-061 carries four duties for decision files, in its one record transaction under the project lock (spec 012, plan ruling D1): it regenerates the decision index `design/decisions/index.md` on every decision write; it updates an existing decision under its own id; it renames the decision file when a retitle changes the slug; and it rewrites the links to the old file name in the record documents the call read, the index included. The effect list is product, policy, trials and `manufacturing/selection.yaml` (bead bhn-zu8y) for `commit`; the index is the boundary's own output and `commit_update` takes the rewrites. Spec 012 keeps no second writer. The mechanism is `WriteSession.commit`, `WriteSession.commit_update` and `flow.decision_index`; its last check covers the decision files the index was made from and the folder's listing of them, and the index is built from the texts the same write stages; a kill at any step of the rename recovers to the old or the new record by the journal's own recovery, with no step of its own.
- **History**: the text below, up to R18, is the commit, swap and flow-lock design that ADR-0026 replaced.

- **Decision**: `boundary.py` writes one commit per decision, numbered by the decision id. Steps 1 to 5 run
  under an advisory `fcntl.flock` on `.benchhand/flow/.lock`, held from the read of the parent through `.done`.
  The in-process record tools that write `product.yaml`, `policy.yaml` or `decisions/` take the same flock, so
  between benchhand writers the hash check and the replace are one critical section:
  1. **Recover.** Before the call validates its own step, it settles the newest commit if that one is neither
     done nor superseded (step 5), and reports what it did apart from its own outcome. A leftover
     `<target>.flow-prev-<DR-NNN>` or `<target>.flow-new-<DR-NNN>` file is a crash mid-swap, resolved by step 5's
     rules.
  2. **Read.** The call reads its record files and keeps the sha256 of each. It notes `parent`, the last settled
     commit (done or superseded), and the base sha256 of each effect target, a decision file's base being absent.
  3. **Assemble.** The decision id is the parent's number plus one, or, before the first commit, one more than
     the highest decision id the call read. The boundary renders the decision's text through the
     `DecisionWriter` (R8) and each effect file's new text. It writes them, with `parent`, the base hashes and
     spec 003's bundle manifest (`record/bundle-manifest`) listing the target paths and sha256, into an assembly
     folder beside the commits, synced.
  4. **Publish.** It hashes the read files again, and checks that `parent` is still the last settled commit and
     that no decision file holds the id. Any failure refuses with `flow.write.conflict`. It then publishes the
     folder at `.benchhand/flow/commits/<DR-NNN>/` by spec 003's no-replace rename (003 research R2), through
     spec 003's no-follow folder handles (003 research R16). `EEXIST` means another call with the same parent
     won, or that the caller is stale and its derived id is already taken. Either way the call is refused with
     `flow.write.conflict`, its files unchanged. A stale caller can't take a newer id, because its id comes from
     its parent. The publish is the commit point.
  5. **Complete.** The boundary writes the decision file, then each effect file, then creates `<DR-NNN>.done`
     beside the commit. Every rename is spec 003's no-replace rename, so none overwrites a target. Each target is
     swapped, never replaced blind:
     - **install:** rename the target aside to `<target>.flow-prev-<DR-NNN>`, put the new bytes in place from a
       temporary file in the same folder, and hash `.flow-prev-<DR-NNN>`. The base hash or the commit's text
       means the swap is done;
     - **rollback**, when `.flow-prev-<DR-NNN>` is neither: rename the target aside to
       `<target>.flow-new-<DR-NNN>` and hash it. The commit's text means no later save, and `.flow-prev-<DR-NNN>`
       goes back as the target. Anything else is a save after the install: `.flow-new-<DR-NNN>` goes back as the
       target, and `.flow-prev-<DR-NNN>` stays beside it;
     - **occupied target:** when any rename finds the target occupied, the call stops and leaves every file where
       it is.

     A rollback or an occupied target creates `<DR-NNN>.superseded`, writes nothing more, and returns
     `flow.write.conflict` naming each file involved. Benchhand never unlinks a `.flow-*` file: a writer that
     still has the old target open can write to it after any hash check, so a check followed by a delete is
     never safe. After `.done`, each is moved by the no-replace rename into `.benchhand/flow/settled/<DR-NNN>/`,
     where it keeps its bytes. The pruning pass removes `settled/<DR-NNN>/` only once it is older than
     `flow.settled_retention_days` (host config, default 14), and only while the flow is idle: it holds the flock
     and no commit is unsettled. A write into the old file during that period lands in the kept copy, not in the
     target. No benchhand write destroys a save. A save written to a file benchhand has moved aside is kept under
     `.benchhand/flow/settled/` for at least the retention period. A conflict may leave extra files, which the
     user resolves. Completing is idempotent, so two calls that complete one commit write the same bytes.

  A commit is effective once it is done or every effect target holds its text, and pending until then. A
  superseded commit is never effective, and its decision, if written, is ignored by readers and reported by
  validation. Since publishing needs the last settled commit as parent, only the newest commit can be unsettled,
  so recovery never replays an older commit after a newer one. Readers ignore a decision that isn't effective
  (FR-061). A commit is never undone. An assembly folder is named by a fresh token
  and holds nothing in force; one that a crash left is removed by the next write once it is older than a
  minute, far longer than a synchronous write takes. A call whose publish lost the race burns no id. A superseded
  commit keeps its id, and the next commit takes the one after it, so the ids have no gaps.
- **The injected failures** that the tests cover, each followed by a fresh read of the gate state, the stage
  check and `policy.get`: before the publish (nothing in force, nothing written); after the publish (the
  decision is pending, the old state in force); after the decision write (the same); after the effect write,
  before the done mark (the write in force). After each, the next call's recovery settles the commit with
  exactly one decision, or marks it superseded when a target changed in between.
- **Rationale**: security review S1, the analyze check S1/T4 and its re-checks. A hash check followed by a
  rename lets a paused writer overwrite. The flock makes the check and the replace one step between benchhand
  writers, and the swap keeps any save from a writer that doesn't take it. The no-replace rename of one name per
  id gives one winner without a database, as spec 003's publish does (003, FR-048). One person may run
  `benchhand policy set` while an agent calls `flow.transition`. Spec 003 bans lock and PID files as run guards
  for builds and seals (003, FR-049). The flock is neither: it holds no owner and goes away when its process
  exits, so a crash leaves nothing to clear. A lease in `state.sqlite` would not survive the deletion SC-009
  allows. The commits live in `.benchhand/`, which is machine data, never a cache, so SC-009's deletion doesn't
  touch them.
- **Limits**: the boundary covers the engine's writes and the record tools' saves of flow-effect targets.
  During a swap, a reader that doesn't take the flock may find the target absent and get a read finding, which
  a retry clears. A decision that a tool writes outside the boundary at the next derived id refuses every engine
  write, naming the file, until that tool takes its ids from the boundary (analyze, For other specs).
- **Alternatives**:
  - a project lock file with an owner (rejected: a held lock outlives a crash, and 003 FR-049 bans it for
    builds and seals);
  - a hash recheck alone (rejected by the analyze check: it doesn't give one winner);
  - writing the effect first (rejected: a stage move or a relaxation without its decision is what S1
    forbids);
  - a claim row in `state.sqlite` (rejected: SC-009).

## R18. Bounds and disclosure (added at analyze)

- **Decision**: the file-size and depth bounds of FR-063 are the record store's fixed constants: the 4 MiB
  text-read cap and the YAML depth of 64 levels (`record/formats.py`, `MAX_TEXT_BYTES` and `MAX_YAML_DEPTH`).
  `limits.py` checks each flow, policy and contribution file against them before any parse, and holds the issue
  bound, 100 issues per load, as a registry entry (R19). There is no bound on the size of an activation list, and
  `flow.eval.limit_exceeded` is gone. A CEL evaluation cost budget is deferred as spec 002 defers it (002,
  FR-048), to the spec that first lets a less-trusted party supply a rule list or an activation, under the open
  question `cel-evaluation-cost`. Findings follow FR-064: project-relative or named-root paths, a one-line
  excerpt of the expression only, with the content of every string and bytes literal elided in the excerpt and in
  any CEL checker message, and no raw parser text in a log.
- **Rationale**: security reviews S3 and S4; ADR-0026, which turns the work caps into fixed constants. The shipped
  flow is about 220 lines, far inside every bound.

  Superseded by security cut S23 (bead `bhn-5wqf.23`). History:

  > **Decision**: `limits.py` holds the FR-063 constants: 1 MiB and 64 levels per file, the same bounds spec 011
  > sets on arguments (011, FR-069); 100 issues per load; 10,000 entries per activation list. A CEL evaluation cost
  > budget is deferred as spec 002 defers it (002, FR-048), to the spec that first lets a less-trusted party supply
  > a rule list or an activation, under the open question `cel-evaluation-cost`; until then the list bound caps a
  > comprehension's work.

## R19. Tunable limits (ADR-0024)

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md) and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). The "project may raise" column is dropped, because precedence is plain. A key that became a fixed constant or was removed is retired and gives `settings.retired_key`. The table below stays as history.*

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): each limit below is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `flow` table in `benchhand.toml`. Its
  default is unchanged. Its ceiling follows ADR-0024's starting rule: 16 times the default, and 256 for a nesting
  depth. A project's file may lower each one, and may raise only the ones the table marks (009 FR-074).
  `limits.py` reads them from the registry instead of holding them.

  | Name | Default | Ceiling | Project may raise | Source |
  | --- | --- | --- | --- | --- |
  | `flow.max_file_bytes` | 1,048,576 (1 MiB) | 16,777,216 (16 MiB) | no | FR-063 |
  | `flow.max_depth` | 64 | 256 | no | FR-063 |
  | `flow.max_issues` | 100 | 1,600 | no | FR-063 |
  | `flow.max_activation_entries` | 10,000 | 160,000 | no | FR-063 |
  | `flow.excerpt_max_chars` | 200 | 3,200 | yes | FR-064 |
  | `flow.settled_retention_days` | 14 | 224 | yes | FR-061, R17 |
  | `flow.escalate_after_attempts` | 3 | 48 | no | FR-070 |
  | `flow.max_view_packets` | 200 | 3,200 | no | FR-067, FR-063 |

  Superseded by security cut S23 (bead `bhn-5wqf.23`): `flow.max_file_bytes`, `flow.max_depth`,
  `flow.max_activation_entries` and `flow.settled_retention_days` are retired keys that give
  `settings.retired_key`. The file-size and depth bounds are the fixed 4 MiB text-read cap and YAML depth of 64
  (R18). The activation list has no bound (FR-063), and the settled folder that the retention pruned is gone
  (FR-061). The registry keeps `flow.max_issues`, `flow.excerpt_max_chars`, `flow.escalate_after_attempts` and
  `flow.max_view_packets`. The table above stays as history.

  Amended 2026-12-20 (owner decision, FR-070): 0.3.0 keeps `flow.escalate_after_attempts` in the registry and in
  `benchhand.toml`, so a file that sets it still loads, but reads it nowhere: every open failing or unknown finding
  asks the owner. The count it bounds is bead `bhn-mol-g7o.25`.

- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values. The CEL evaluation cost stays deferred under `cel-evaluation-cost`, so it
  has no entry.
