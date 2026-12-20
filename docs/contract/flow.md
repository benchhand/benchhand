# Flow definition and rule lists

Status: provisional, version `0.3.1`. Phase 2 writes `flow/flow.yaml`, the `flow/*.celpolicy` files and the interpreter that runs them. Decisions: [ADR-0003](../adr/0003-gates-guide.md), [ADR-0014](../adr/0014-flow-rules-cel.md), [ADR-0018](../adr/0018-baseline-and-no-forms.md), [ADR-0019](../adr/0019-scoped-reapproval.md), [ADR-0020](../adr/0020-cel-rule-pipeline.md). Sources: [`contracts/flow/flow.tsp`](../../contracts/flow/flow.tsp), [`contracts/flow/rules.tsp`](../../contracts/flow/rules.tsp) and [`contracts/common/cel.tsp`](../../contracts/common/cel.tsp). Reference: [the generated flow reference](generated/flow/flow.md) and [the generated rule-list reference](generated/flow/rules.md).

`flow.yaml` holds the stage and gate graph as data. Every condition in the graph is a CEL expression. The schema checks the shape. Each expression is a `$ref` to the one CEL type, [`common/cel`](generated/common/cel.md), and that `$ref` is how the interpreter finds every expression. The type also carries `x-cel: true`, a readable annotation that nothing depends on. The generator refuses a plain string whose description says CEL. The flow interpreter checks every standalone expression when it loads the file, so a typo fails at load and not in the middle of a flow. Rule lists are compiled before load instead (ADR-0020).

## Stages, gates and edges

- `stages` has an entry for every stage of the record's stage enum, by its id, and the schema refuses a flow without one. Each stage names a guide fragment for each role. `lead` is required, and any other key is an agent profile such as `cad-part-designer`. `flow.guide` returns the role's own fragment, or else the lead's. A fragment is a Markdown file under `guides/`, with an optional heading anchor.
- `gates` lists the gates. The `kind` of a gate sets its steps:
  - `single-human`: the user approves in one step, and the edge advances then. Its `requires` has one list, `human`.
  - `provisional+full+human`: the gate approves a built version in three steps. The provisional gate follows the fast checks, and the edge advances there. The full check then runs on the same version, and the human gate opens after it. Its `requires` has the lists `provisional`, `full` and `human`. The `full` list says when the full check counts as done.
- Every expression in a `requires` list must hold.
- `edges` are the transitions. An edge can pass through a gate, and its `guard` must hold as well.
- `void_scope` selects the later stages that a VOID reopens, besides the voided stage.

The schema checks one file's shape: every stage, at least one gate and at least one edge. The flow loader checks the references within the file when it loads it. It refuses a duplicate YAML key, two gates with the same id, an edge that names a gate the file doesn't declare, and a standalone expression that doesn't compile or type-check. It also refuses a fidelity rule list with an output that is the literal `"none"`. The schema's example has every stage but only the LAYOUT freeze gate and its edge: it shows the shape, not a working flow.

## Rule lists

Each rule list is a file of its own, `flow/<name>.celpolicy`, written in the [cel-policy](https://github.com/cel-expr/cel-policy) format and checked against the `flow/rules` schema. benchhand supports the restricted profile of ADR-0020:

- The top-level keys are `name` and `rule`.
- `rule` has one `match` block and nothing else: no `aggregate`, no `variables` and no nested `rule`.
- Each choice of `match` has an `output` and, except the last, a `condition`. Both are CEL expressions. The profile has no `imports` and no `description`.
- A choice may have an `explanation`, a CEL expression that gives a `string`: why the choice gives its output, such as a finding's text. Every choice of a list has one, or none does, and the schema refuses a list with only some (ADR-0020, "The restricted cel-policy profile"). The owner admitted `explanation` on 2026-11-27; the all-or-none rule and the string check were proposed by the supervisor and confirmed by the owner on 2026-11-27.
- The first choice whose `condition` holds gives its `output`. The last choice has no condition, so every list gives a value.

The pinned cel-go tool compiles each list before load into a bundle entry. The entry has one output expression and, when the list has explanations, a second expression for them, whose checked type must be `string`. It also refuses a list whose last choice has a condition, a feature outside the profile, a result type other than its kind's, and an explanation whose result isn't a `string`. The schema checks that exactly one choice has no condition (`contains`, `minContains: 1` and `maxContains: 1` on the choices without `condition`). It can't check that this choice is the last; the compiler does.

The file doesn't say which list it is. `flow.yaml` names one file of each kind under `rules`, as `{file, rules_version}` relative to `flow.yaml`. A [policy contribution](policy.md#provider-contributions) names its files in the same shape. `rules_version` is the version of the rule-list format. The kind sets the type of every output:

| Kind | Output type | Output | Last choice of the flow's list |
|---|---|---|---|
| `checks_by_iteration` | `list(string)` | the check ids, in fail-fast run order | `[]`, no checks |
| `dispatch` | `string` | a handler id, or `"unknown"` | `"unknown"`: UNKNOWN coverage, never a pass |
| `fidelity` | `string` | the form-check fidelity, `"F0"` to `"F3"`, or `"none"` | `"F0"`, the fidelity of the other stages |
| `rigor` | `list(string)` | the messages of the requirements the record doesn't meet under the project's rigor policy | `[]`, no unmet requirement |

A check that runs only under its own condition, such as "only when stale" or "once a joint exists", is concatenated into the output as a CEL ternary, `cond ? ["id"] : []`. The slot type of `fidelity` and `dispatch` is `string`, so the compiler accepts any string an output gives, a computed one included, such as `"F4"` or a handler id that no handler has. The Phase 2 evaluator checks the kind's result against its domain, `"F0"` to `"F3"` for `fidelity` and the handler ids that exist, or `"unknown"`, for `dispatch`. It records a result out of the domain as UNKNOWN with a finding that names the value, never as a pass. A dispatch handler id is the obligation family that it judges, such as `process.fdm.orientation`. The dispatch list sees only the obligations that the process-check producer owns. The producer selects them, and the list has no rule for ownership.

### Reserved values

Each kind but `rigor` reserves one no-match value. A list that gives it falls through to the next list of its kind ([merge](policy.md#provider-contributions)):

- `checks_by_iteration`: `[]`. The flow's own list may end in `[]`, which runs no check.
- `dispatch`: `"unknown"`. The flow's own list may end in `"unknown"`, which means UNKNOWN coverage.
- `fidelity`: `"none"`. Only a contributed list gives it. The flow's own list ends in `"F0"`. No schema can refuse `"none"` in it: a rule-list file doesn't say its kind, and `flow.yaml` only names the file. The Phase 2 flow loader refuses an output of the flow's fidelity list that is the literal `"none"`. A computed `"none"` is seen only when the list is evaluated, and the evaluator records it as out of the domain, UNKNOWN with a finding.

The flow's list is evaluated last, and its result is final, so a flow's `[]` or `"unknown"` is the value. `rigor` reserves no value and doesn't fall through: its final `[]` means no unmet requirement.

## Gate decisions

`TransitionRequest`, `{to?, version?, decision?, approval?, listing_sha256?}`, is the request of `flow.transition`, which moves the flow and records a gate decision (spec 012, FR-001). The engine writes the decision record itself, in the [decision](generated/record/decision.md) shape. Superseded by `bhn-e8i` (flow/flow 0.5.0), which removes `GateDecisionRequest`; the old text is under [History](#history-gate-decisions).

- `decision` is `void`, for a change the user names at the human gate, or spec 001's release marker `{gate: release, status: approved}`, which goes with `to: release` (FR-062). A `void` carries the user's approval, and the engine finds the provisional decision it withdraws by gate and version. The interpreter records the other VOIDs itself, after a failing full check or a MAJOR light-review finding, without this request.
- `approval` is `{channel, by, quote}`, with channel `app` or `chat`. A request refuses `form`, because v1 doesn't use form elicitation (ADR-0018), and `auto`, which only the engine records (FR-002). The record contract still accepts both.
- `by` and `quote` have at least one character that isn't whitespace, `NonblankText`, because an empty answer is no answer (plan section 11) and a blank name is nobody. Whitespace there is every Unicode `White_Space` character, which includes every `Zs` character and U+0085 NEXT LINE. It also covers U+FEFF, from the ECMAScript whitespace class, and U+001C to U+001F, from Python's `str.isspace`. The pattern lists them as code points, because the regex engines read `\s` differently.
- `to` is the stage the step moves to, `version` the built version the step decides on, and `listing_sha256` the digest of the `GateView` the user saw, which a request that approves a human gate carries (FR-065).
- The request names no items, and it has no field for the decision that accepts unproved between-sample intervals that the full sweep left. The engine supplies that citation from the record: the decision on the same version that accepts them. The owner decided this on 2026-11-27, at the Phase 0 and 1 gate.

### Decided 2026-11-27: one transition tool

The owner decided that one tool, `flow.transition {to?, version?, decision?, approval?}`, moves the flow. It replaces `flow.record_decision`, `flow.record_provisional` and the proposed `flow.advance`, and `TransitionRequest` is its request. Superseded by `bhn-e8i` (flow/flow 0.5.0). History: "and `GateDecisionRequest` becomes its request. The shape above stays on `main` until the Phase 2 contract change."

- Which steps need an approval comes from the gate's `kind` in `flow.yaml` and its mode in `design/policy.yaml`. A plain edge needs no approval.
- The provisional step of a staged gate needs `version`. It is refused unless every fast check for that version passed and is current: their fingerprints match. Each fast check the step requires, `version.provisional_checks`, must be among them. The engine writes the provisional decision itself, with `channel: auto`, and cites the evidence. The step is idempotent per gate and version, and never takes an `approval`.
- A human gate is refused without `approval {channel: chat|app, by, quote}`, unless its policy mode is `auto`. Then the engine records `channel: auto`.
- A VOID the user names is `decision: void` with an approval, and cites the provisional decision.
- A refusal names the missing step or approval in `next_actions`.

### Decided 2026-11-28: stages, key gates and the freeze digest

The owner answered three questions of the Phase 2 specs, in the Inbox thread "benchhand-next build".

- **Key gates are never `auto`.** The design-freeze gate and the release gate always need the user's explicit approval, so `design/policy.yaml` can't set either to `auto` ([policy](policy.md#the-projects-policy-file)). Another gate may be `auto` when the policy cites the decision that set it. Tests use a test-only override, not the policy file.
- **Tool calls and the stage.** Building and checking run at any stage, so the user can explore. Only a tool that seals, freezes or releases has a stage check, and an out-of-order call fails it with a reason and a next action, as an out-of-order transition does.
- **A freeze needs its digest.** A freeze requires `evidence_sha256`. A refusal by the evidence assessment refuses the freeze.

## Approval scope

`ApprovalScope`, `ApprovedItemState` and the flow's `reapproval_scope` are provisional, and Phase 2 owns them (ADR-0019).

- An `ApprovalScope` lists the items that a human-gate approval covers. Each item has its kind, its id and its fingerprint at approval time.
- `reapproval_scope` selects the approved items that a change affects.
- An `ApprovedItemState` gives an item's status now. The status is `approved` while the fingerprint matches the one recorded at approval, and `changed_since_approval` after it changes. The stage stays where it is, and the next human gate confirms the item with a diff.

The decision contract doesn't refer to `ApprovalScope` yet. Phase 2 adds the reference.

### Decided 2026-11-28: confirming migrated decisions

A migrated decision has no approval scope, and the owner decided how it is confirmed.

- At the next human gate, the gate card lists the migrated decisions. The user's approval through `flow.transition` confirms them, and the decision that approval writes records which migrated decisions it confirmed.
- Freeze and release are refused until the migrated decisions are confirmed, and the refusal names them.

## The prototype fixture

`tests/fixtures/flow/prototype-412b5d9/` writes the prototype's flow at the reference commit in these shapes:

- `flow.yaml`: every stage and its guides, the four single human gates, the three-step gates at L1 to L4, and the VOID cascade scope. Every human gate needs the user's explicit approval. The full sweep runs at each of L1 to L4. Each of those human gates therefore also needs the sweep to leave no unproved between-sample intervals, or a decision on the same version that accepts them. The approval cites its provisional decision and, when intervals are left, the decision that accepts them. The fixture's `answer.cites` stands in for both citations in the tests: the request's `provisional` field, and the citation that the engine supplies from the record.
- one `*.celpolicy` file per rule list, with the checks-by-iteration table among them

The fixture holds the prototype's rules only. benchhand's `policy.mode == "auto"` and ADR-0019's `reapproval_scope` came after the prototype, so the schema's example shows them instead. The veto on an item that is `changed_since_approval` came after it too. No scope declares the `approvals` it reads yet, so the example leaves it out until spec 16 adds that scope (`bhn-efb0`).

`tests/test_flow_contract.py` validates each file, and `tests/test_policy_contract.py` runs the merge on the fixture's lists. The fixture tests the schemas.

## The shipped profiles

`benchhand_core/flow/data/` ships two profiles as package data, and both name the same four rule lists beside them:

- `flow.yaml` is the pinned legacy profile. A record whose `product.yaml` names no `flow.definition` runs under it. It is the prototype's graph with the activations of this contract, and it adds:
  - the reads of each gate's mode
  - the placement of the profile findings
  - the `has()` guards on the late facts
  - the stage outputs and the stage checks.
- `hybrid.yaml` is the hybrid profile, `flow.definition {id: hybrid, revision: 1}`. It keeps that graph and adds the `brief` gate on the edge out of `specify`. It also carries `asks_user` on every human step, and the phases, commitments, check evidence and finding routes of the hybrid wire data.

`packages/benchhand-core/tests/flow/test_shipped_flow.py` evaluates both against activations that this contract accepts.

## Stage outputs and stage checks

- A stage may list its `outputs`: the record documents it produces, relative to `design/`. Each is a file, such as `requirements.yaml`, or a directory that ends in `/`, such as `parts/`. Record validation reports a missing document only from the stage that produces it on.
- A stage may list its `recheck_domains`: the dependency domains of spec 007's fingerprints whose change reopens the stage's checks (spec 013, D1). Spec 013's impact reads a test table of them until its swap to the profile's data (bead `bhn-gtgvi`). A changed domain that no stage names reopens every stage up to the current one. The pinned `flow.yaml` and the hybrid profile's revision 1 list none. Hybrid revision 2, `flow/data/hybrid-2.yaml`, lists each stage's domains from the prototype's table (spec 013, FR-078). Its `layout_freeze` human step also requires `has(record.selection.current) && record.selection.current`, so an absent currency fact fails the step (spec 013, FR-074). A record runs under it only when `product.yaml` names `flow.definition {id: hybrid, revision: 2}`, and no migration moves a record there.
- `stage_checks` says at which stages a tool of each stage-gate class may run. It has one condition for each of `seal`, `freeze` and `release`, and no other key. Class `none` is never checked. Each condition sees the current stage and the gate state, and holds where the class may run. A flow without `stage_checks` refuses every seal, freeze and release, and so does a condition that can't be evaluated.

## Hybrid profile

Version `0.3.0` adds the hybrid profile of [the flow delta](flow-hybrid-delta.md) (spec 001, FR-066 to FR-074). Every field is optional. A flow without `phases` is the legacy profile.

- `phases` lists the phases. Each has an `id`, a `label`, the `view` the server assesses for it and the `stages` it covers. `optional` is true for Make and test. The engine derives a record's phase on every read, and no record field holds it.
- `asks_user` on a gate says whether its human step asks the user. Absent means true. False makes the step agent-owned.
- `commitments` names the gate of each of the four commitments, `brief`, `approach`, `freeze` and `issue`, and needs all four. A brief lists the kinds of named basis item it binds, `requirement` and `verification`, and an approach lists `variant`, `scores` and `interface`, each once and in any order. A freeze or issue lists none, because it binds sealed bytes.
- `check_evidence` says, for a check id of the `checks_by_iteration` list, how the record shows that check: the bundle kind under `top`, and optional `kind`, `producer`, `operation`, `options` and `case_excludes`. A check without an entry is the check bundle named by its id.
- `finding_routes` sends a finding to the activity of the first route whose `prefix` starts its code. An activity is a stage and a role, such as `detail/cad-part-designer`.

The flow loader checks what refers across the file. It refuses a stage in no phase or in two, a flow with `phases` and no `commitments`, and a commitment off its gate (`brief`, `layout_freeze`, `design_freeze` and `release`) or on a gate the flow doesn't declare. Each commitment's gate must close its stage and keep the hybrid example's kind: `provisional+full+human` for approach, `single-human` for the others. Every edge that crosses forward past that stage, skip edges included, must pass through it: brief guards `specify` to `concept`, approach guards `layout` to `parts` and freeze guards `design_freeze` to `release`. Issue is the release step on the last stage, so no edge in either direction may name its gate (FR-057). It also refuses a flow with `phases` that leaves `asks_user` off a human step, and `asks_user: false` on a commitment gate, in a legacy flow too. A route must name a declared stage and role. A `check_evidence` key must be a check id of the pinned `checks_by_iteration` list. Until bead `bhn-6dy` ships the verified list those ids come from, they are the prototype list's ids, so a project list that adds a check id has that id's entry refused. Each check's bundle identity is pinned with the ids. The engine matches a check's bundles by that identity alone, never by the profile's entry, so an entry, when given, must be the pinned identity with no other key, or loading refuses it as `flow.load.check_evidence_remapped`, or as `flow.load.full_sweep_remapped` for `sweep.full`. A check that the hybrid example gives no entry is pinned as the check bundle named by its id. The `sweep.full` entry, when given, is its pinned bundle identity, with no other key: `top: motion`, `operation: sweep`, `options` of exactly `smoke: false` and `changed_only: null`, and `case_excludes: smoke`. No other check's bundle and no smoke sweep matches it. The fixture `tests/fixtures/flow/prototype-412b5d9/hybrid-flow.yaml` is the prototype's flow as hybrid wire data, not a profile that loads: its agent-owned steps keep the prototype's approval requirements. `tests/test_flow_hybrid_contract.py` validates it with the Python schema check and with Ajv. `tests/fixtures/flow/hybrid/flow.yaml` is the same profile with those requirements taken off its agent-owned steps, and the loader's tests load it.

## Activations

[`contracts/flow/activation.tsp`](../../contracts/flow/activation.tsp), version `0.9.0`, provisional, says what each CEL expression of the flow sees. Each standalone slot of `flow.yaml`, each rule-list kind and a part's design-parameter rules have one model: `GateActivation`, `EdgeActivation`, `VoidScopeActivation`, `ReapprovalScopeActivation`, `StageCheckActivation`, `ChecksByIterationActivation`, `DispatchActivation`, `FidelityActivation`, `RigorActivation` and `DesignParametersActivation`. The fields are in [the generated activation reference](generated/flow/activation.md).

Spec 002's scopes in [`contracts/cel/scopes.yaml`](../../contracts/cel/scopes.yaml) point at these models. Each scope declares one CEL variable per top-level field of its model and omits no field:

| Scope | Slot | Model | Variables |
| --- | --- | --- | --- |
| `flow.gate` | gate requirement | `GateActivation` | `gate`, `version`, `full_check`, `light_review`, `prev_human_gate`, `policy`, `answer`, `provisional`, `decisions`, `gates`, `record`, `unconfirmed_decisions`, `commitments` |
| `flow.edge` | edge guard | `EdgeActivation` | `record`, `critique` |
| `flow.void_scope` | VOID scope | `VoidScopeActivation` | `stage`, `voided` |
| `flow.stage_check` | stage check | `StageCheckActivation` | `stage`, `gates`, `version`, `unconfirmed_decisions`, `commitments` |
| `rule_list.checks_by_iteration` | `checks_by_iteration` | `ChecksByIterationActivation` | `iteration`, `stage`, `stage_order`, `gates`, `version`, `unit`, `stale`, `record` |
| `rule_list.dispatch` | `dispatch` | `DispatchActivation` | `obligation`, `operation` |
| `rule_list.fidelity` | `fidelity` | `FidelityActivation` | `stage`, `stage_order` |
| `rule_list.rigor` | `rigor` | `RigorActivation` | `policy`, `record` |
| `part.design_parameters` | design parameters | `DesignParametersActivation` | `part` |

The approval-scope selector has no scope yet. Its model, `ReapprovalScopeActivation`, is in place, and spec 002's swap `bhn-efb0` declares its scope. Superseded by flow/activation 0.6.0 (bead `bhn-8pg19`). The design parameters have a scope since flow/activation 0.9.0 (spec 002, FR-044; bead `bhn-fale`): the rules of a part's `parameter_rules` (`record/part` 2.1.0) read `part.parameters`, the part's parameters by name with each `default`, `min` and `max` in its dimension's canonical unit, and `benchhand_core.cel.parameters` checks and evaluates them when the flow loads. History: "The selector waits for the approvals spec's node, and the design parameters wait for spec 002's design-parameter work."

- A CEL variable is a message or a scalar, never a list or a map ([CEL scopes](cel.md)). So a top-level list is wrapped in a message that holds it as `items`, and a top-level map in one that holds it as `entries`, as `ProvisionalChecks` holds `version.provisional_checks`. A rule reads `gates.items`, `decisions.items`, `unconfirmed_decisions.items`, `commitments.items` and `stale.items`, and `stage_order.entries` and, in `checks_by_iteration`, the map `gates.entries`. The field names didn't change in version `0.5.0`, only their shapes (`docs/contract/versioning.md`).

- Every model is sealed, and every node has one shape (ADR-0020, "Structural scopes"). The engine builds each activation from the validated record, the decision records, the evidence assessment and the policy. It derives a fact such as `approved` or `current`, and the record doesn't store it.
- A late fact is a fact whose producer lands after Phase 2: the light reviews, the critique verdicts and the concept handoff. The engine always binds `light_review` and `critique`, as `{}` until their producers land, and each of their fields is optional. A scope variable carries no presence of its own, so the shipped flow guards each field with `has()`, such as `has(critique.mechanical)`. `record.concept.handoff` is an optional field. An absent fact fails a requirement and never passes it (FR-060).
- `DispatchActivation.obligation` is a `$ref` to the record's obligation, not a copy. The dispatcher always binds `operation`, the route operation that `obligation.subject.operation` names. When the subject names no operation, it binds `{}`. `operation.kind` is then absent, so a dispatch list guards it with `has(operation.kind)`.
- The version facts are those of the exact version the step judges: its sealed identity, its failed checks, its outputs, its expected checks and their results. The engine checks the invariant of freeze and issue over them itself, outside CEL (FR-072). A profile's requirements may add conditions on those steps, but never remove one.
- `version.provisional_checks` holds the fast checks a staged gate's provisional step requires: those the pinned `checks_by_iteration` list selects for the version's facts at the `provisional` iteration, with the gate's stage (FR-014). It holds only the step's pre-advance prerequisites; a check that runs after the stage advances is never in it. The shipped profiles refuse the step unless each is among `version.fast_checks`, passed and current. The list is wrapped in a message, so `has(version.provisional_checks)` tells a set not yet derived from an empty one, and the step is refused while it is absent.
- Activations have no `when` slot (ledger 001-M4). Superseded by flow/activation 0.6.0 (bead `bhn-8pg19`). History: "The approval-scope selector's scope belongs to the approvals spec, so no activation covers it."
- `ReapprovalScopeActivation`, provisional, is what `reapproval_scope` sees (spec 012, FR-030 and FR-067). It has two variables. `item` is one approved item, `{kind, id, fingerprint}`, with `kind` a `$ref` to `flow/flow`'s `ApprovedItemKind` and `id` and `fingerprint` taken from its `ApprovedItem`. `change` is a message whose `items` hold the `{kind, id}` of each approved item whose fingerprint differs from its baseline, each once. The expression gives a `bool`, true when the change affects the item. The gate activation gains no `approvals`.
- `GateActivation` and `StageCheckActivation` hold `commitments`, the state of each commitment on this version (FR-068, FR-069): its `kind`, `version` and `decision` as `$ref`s to `record/product`'s commitment, the derived `current`, `stale` and `unconfirmed`, `changed_count`, and `changed`. `changed` lists the basis items that changed since the commitment, as `$ref`s to `record/product`'s `basis_item_name`. A rule reads each item as a string ([CEL scopes](cel.md)). `changed` is optional, because a repeated field has no presence, so a rule reads an absent list as empty. A producer must supply the complete list whenever `changed_count` is above 0. A rule that relies on the list being complete checks it against the count, as in `c.changed.size() == c.changed_count`. The trials come from the 2026-11-30 amendment too, and join once their record contract is on `main` (`bhn-8vwk`).
- `version.findings` holds the findings the runs gave on the version, with their dispositions (FR-070, FR-071). The lead settled the semantics on 2026-12-01:
  - The list has every finding of every result bundle on the version, a rerun's bundles included. The findings are append-only, so a rerun adds findings and never removes a fail.
  - Each entry comes from the producer's finding row in its bundle, because a finding without a disposition has no row in `design/manufacturing/findings.yaml`. Its `id`, `code`, `obligation`, `severity` and `outcome` are `$ref`s to `record/common`'s finding. Its `producer` and `status` are `$ref`s to `record/manufacturing-findings`'s `producer_bundle` and `finding_status`, and its `decision` is the `record/common` decision a disposition names. `producer` is the bundle and its manifest sha256, the key a disposition names.
  - The effective disposition is the latest one that names the same finding id and the same producer. A finding that no disposition names reads `open`.
  - An `accepted_not_verified` disposition names a result row, not a finding. It sets no finding's status, and `finding_status` refuses it. It shows only as the row's `results[].accepted_not_verified`.
  - `activity` is the owning activity, from the first route of the flow's `finding_routes` whose `prefix` starts the code. It is absent when no route matches, or when the flow has no route table, as under the legacy profile.
  - `attempts` is the count of attempts in a row on which the finding's inputs changed, an integer of at least 0 with no maximum in the contract. Finding routing and bounded escalation (`flow/routing.py`) counts it over every sealed version, from the inputs digest of each finding (`flow/finding_inputs.py`, the sha256 of its subject's sealed part or operation and of its run's own inputs, its bundle manifest's `inputs` included; a finding on any other subject reads its run's recorded inputs only, and has no digest when the run records none), and fills `activity`. A digest that can't be derived from verified sealed content, such as one of a sub-build install, of an operation whose part doesn't resolve or of an operation the sealed list doesn't hold, leaves the count absent, never counted, until a run that reads ends the attempts. A run is its check bundle and the check id the bundle's manifest records (`check`), so two checks never share a streak; a bundle whose manifest records no check id leaves the counts of its bundle absent. A partial run (`complete: false`) that gives no result for a finding's obligation leaves that finding's count absent rather than ending it. A history whose labels can't all be listed gives no count, and every listed version that doesn't read, such as one whose claim is truncated or whose manifest or folder is gone, leaves every count across it absent. A stale check bundle drops only its own run: a count that rests on it is left absent until that run ends the attempts on a version that reads, and the version's verified packets still give their counts and the owner's questions, though its `findings` stay absent. An operation's digest reads every part it names, each entry of `closes` too, and a subject that names a PN and an operation is judged on the operation. An open finding that fails or reads unknown goes to chat for the owner once its attempts reach the project's resolved `flow.escalate_after_attempts`, default 3, or at once when its count is absent; the next actions (`flow/next_actions.py`) carry the owner's question, with `needs_user` true.
  - The list is wrapped in a message, so `has(version.findings)` tells findings not yet built from a version with none, as with `light_review.findings`. A finding is a fact of the version and never a commitment's basis item (FR-068, FR-069).

`tests/test_flow_activation_contract.py` types each model with the generator's structural walk. It then resolves every member read of the prototype fixture's expressions and rule lists against those types, so the contract and the fixture can't drift.

<a id="history-gate-decisions"></a>

## History: gate decisions

Before flow/flow 0.5.0 (bead `bhn-e8i`), the "Gate decisions" section read:

> `GateDecisionRequest` is what the flow engine takes to record a human-gate decision. The engine writes the decision record itself, in the [decision](generated/record/decision.md) shape.
>
> - `status` is `approved`, or `void` for a change the user names at the human gate. A `void` needs a human channel, `app` or `chat`, and cites the provisional decision it withdraws. The interpreter records the other VOIDs itself, after a failing full check or a MAJOR light-review finding, without this request.
> - `channel` uses the decision record's channel values. A request refuses `form`, because v1 doesn't use form elicitation (ADR-0018). The record contract still accepts `form`.
> - Every channel except `auto` names who decided (`by`) and quotes their words (`quote`). Both have at least one character that isn't whitespace, `NonblankText`, because an empty answer is no answer (plan section 11) and a blank name is nobody. Whitespace there is every Unicode `White_Space` character, which includes every `Zs` character and U+0085 NEXT LINE. It also covers U+FEFF, from the ECMAScript whitespace class, and U+001C to U+001F, from Python's `str.isspace`. The pattern lists them as code points, because the regex engines read `\s` differently. An `auto` decision quotes nobody.
> - `provisional` cites the provisional decision of a `provisional+full+human` gate.
> - The request has no field for the decision that accepts unproved between-sample intervals that the full sweep left. The engine supplies that citation from the record: the decision on the same version that accepts them. The owner decided this on 2026-11-27, at the Phase 0 and 1 gate.
