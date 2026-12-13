<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: Selection, change impact and re-checks

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-12-03

The shapes are written in TypeSpec under `contracts/` (ADR-0017); this file lists their fields and rules, and the
contract tasks write them. Each new contract starts at `0.1.0`, provisional.

## Wire entities, which have contracts

### Selection assessment (`record/selection-assessment`, new)

The payload of `selection.assess`. It is computed from the record and never stored.

| Field | Type | Rule |
| --- | --- | --- |
| `input_sha256` | `Common.sha256` | the digest of `DIGEST_SCOPE` the assessment read (FR-001, FR-067) |
| `report_sha256` | `Common.sha256` | `fingerprints.digest` of the report payload with this field left out, attached after hashing; `confirm()` takes it as the reviewed digest (FR-049, FR-050) |
| `recorded` | `{status, input_sha256?, decision?, current}` | the recorded assessment and whether its digest equals `input_sha256` |
| `use_case` | `{ready, missing[], open_questions[]}` | each missing fact names its question and whether it could change the choice or safety (FR-008); a fact no question tracks has no flags to read, so both are true (FR-066) |
| `decisions` | list of `{part, candidates[], recommendation}` | one decision per part (FR-007) |
| `candidates[]` | `{id, route, material, evaluations[], status}` | `status` is `final`, `conditional` or `eliminated` (FR-009) |
| `evaluations[]` | `{requirement, outcome, reason?, criterion?, value?, uncertainty?, source?}` | reuses `record/manufacturing-selection`'s evaluation item; `outcome` is pass, fail, unknown or not_applicable, and each unknown has its reason |
| `recommendation` | `{primary?, conditional, reason, families_not_considered[]}` | conditional while the use case is incomplete (FR-008, FR-017) |
| `findings` | list of spec 008's `Finding` | in spec 008's order |

Order: decisions by part number, candidates by id, evaluations by requirement id (FR-018).

### Change impact (`record/change-impact`, new)

The payload of `flow.impact`. It is computed and never stored.

| Field | Type | Rule |
| --- | --- | --- |
| `since` | `{version?, manifest_sha256?}` | the earlier side; absent for an in-process comparison |
| `status` | `"unchanged"`, `"impact"` or `"incomplete"` | `unchanged` only when both sides were read in full and no domain, addition, removal or selection input changed; `incomplete` when a side couldn't be read (FR-020, FR-057, FR-070). Superseded by FR-070 (bead bhn-h0b4.speckit.analyze). History: "`"unchanged"` or `"impact"`" |
| `incomplete` | list of `{input, subjects[]}` | each unread input by project-relative path, with the subject keys it might affect; empty unless `status` is `incomplete` (FR-070) |
| `recheck` | `{status, stages[]}` | `status` is `complete` or `incomplete`; `stages` is the window a gate treats as not passed (FR-070). An unreadable selection side, earlier or current, puts every stage whose gate reads the selection in the window (FR-076) |
| `changed` | map of subject key to a list of domains | the change set (FR-027); keys are `fingerprints.subject_key` values (FR-057) |
| `additions` | list of subject keys | new parts, joints, interfaces and requirements (FR-027) |
| `removals` | list of subject keys | subjects only on the earlier side (FR-057) |
| `stale_obligations` | map of obligation id to a list of domains | FR-020 |
| `stale_evidence` | map of evidence id to a list of domains or `["unrecorded"]` | FR-020 |
| `carry_forward` | list of `{evidence, note}` | candidates only, never accepted (FR-021) |
| `selection` | `{compared, changed?}` | each side's `input_digest()` of its own inputs, never a recorded digest; `compared: false` when either side has no selection record or its inputs can't be read; an unreadable side also makes `status` `incomplete` (FR-022, FR-070) |
| `proposed_recheck_from` | `Common.stage`, optional | never later than the recorded `recheck_from`; edge cases in FR-058 |
| `affected_parts` | list of `Common.pn` | after freeze only: the changed parts and their dependents (FR-028) |
| `truncated` | map of list name to the count left out | payload only: each list is sorted by its key and cut at `IMPACT_MAX_ENTRIES`; the in-process result is never cut (FR-056, FR-061). Superseded by FR-056 and FR-061 (bead bhn-h0b4.speckit.analyze; C3, SEC-005). History: "set when a list passes `impact.max_entries` (FR-041)" |
| `findings` | list of spec 008's `Finding` | inventory problems, unresolved references, refused guideline files, and `recheck.comparison_incomplete` for an incomplete comparison (FR-025, FR-031, FR-059, FR-070) |

*Superseded by FR-041 and FR-061 (bead bhn-h0b4.speckit.analyze; SEC-005): no `ImpactSettings` and no `impact` table; the bounds are fixed
constants.* History: **`ImpactSettings`**, in the same file, the `impact` table: `max_entries` and
`max_changed_inputs`, each a positive integer with its default from the settings model (ADR-0024).

### Recheck stamp (`record/recheck-stamp`, new)

One document of tool state at `.benchhand/recheck.json`, outside the record (D2; spec FR-045). It is written under
the project lock (`.benchhand/lock`; superseded by ADR-0026: spec 001's flow lock) to a temporary file, then renamed over `recheck.json` in one step.

| Field | Type | Rule |
| --- | --- | --- |
| `stage` | `Common.stage` | the stage the stamp was made at |
| `gate` | `Common.gate_id` | the gate that approved the stage |
| `decision` | `Common.decision` | the gate decision; the stamp binds to it, never to a date (RULE-35) |
| `transition` | `{from, to}`, optional | added when list item 16's gate decision states its transition |
| `version` and `manifest_sha256` | `Common.version`, `Common.sha256` | the built version the evidence judged |
| `manifest` | map of project-relative path to `{blob, sha256}`: `blob` is the Git object id in the repository's own hash algorithm, and `sha256` is `Common.sha256` of the file's raw bytes (FR-079) | each tracked record file of the stamped snapshot (FR-060); at most `RECHECK_MAX_MANIFEST_ENTRIES`, and a larger tree is refused (FR-048, FR-061). Verify compares `blob` values only (FR-079). Superseded by FR-079 (bead bhn-h0b4.speckit.analyze). History: the type was "map of project-relative path to `Common.sha256`", and a `record_sha256` row, "the digest of `manifest` (FR-048)", came before this one |
| `expected_sha256` | `Common.sha256` | spec 007's expected-obligation digest |
| `assessment_sha256` | `Common.sha256` | the digest of spec 007's evidence assessment the stamp checked |

### Recheck verdict (`recheck/verify`, new payload)

`{mode, required, status, changed_inputs[], changed_inputs_omitted, findings}`. `mode` is `staged` or `committed`. `status` is
`pass`, `not_required` or `fail`. `changed_inputs` lists project-relative paths sorted by path, cut at
`RECHECK_MAX_CHANGED_INPUTS` (FR-061), and
`changed_inputs_omitted` counts the paths left out (FR-038, FR-052). The cut shortens the finding only, and verify
still returns its verdict (FR-072). Superseded by FR-061 (bead bhn-h0b4.speckit.analyze). History: the cap was
`impact.max_changed_inputs`. The envelope's verdict is `pass` for `pass`
and `not_required`, and `fail` for `fail` (FR-064).

`recheck.stamp` returns the written `record/recheck-stamp` as its payload (FR-064).

### Tool arguments (new)

| Tool | Arguments |
| --- | --- |
| `selection.assess` | none (`NoArguments`) |
| `flow.impact` | `since_version`, a `Common.version` |
| `recheck.stamp` | none: it stamps the staged record |
| `recheck.verify` | `committed`, a boolean, default false |

### Changes to contracts other specs own

- `Flow.Activation.SelectionFacts` gains `current?: boolean` (spec 001, minor), not `Presence` (FR-074). It is
  absent when no assessment is recorded or the current digest can't be computed (FR-069), and `layout_freeze`
  guards it with `has()`. Superseded by FR-069 (bead bhn-h0b4.speckit.analyze). History: "It is absent when no
  assessment is recorded".
- `Config.Benchhand.BenchhandConfig` doesn't change. Superseded by FR-041 (bead bhn-h0b4.speckit.analyze; SEC-005). History: it gains
  `impact?: ImpactSettings` (spec 009, minor).
- `Flow.Flow.FlowStage` gains `recheck_domains?`, a list of dependency domains (spec 001, minor; D1).
- The gate decision gains its transition (list item 16), which the stamp copies.

## In-process entities, which are not wire shapes

| Entity | Holds | Notes |
| --- | --- | --- |
| `DIGEST_SCOPE` | the record paths the selection rules read, including the occurrence bindings its resolver reads (FR-053), and the metadata left out by name: `status`, `recommendation` and `assessment` (FR-067) | one constant; a test checks both lists. The rules-layer test shows a field outside it leaves `input_sha256` and the rule outputs unchanged. The display-layer test shows the named metadata changes only `recorded`, `selection.choice_eliminated`, `selection.assessment_stale` and `report_sha256`, and a recorded digest changed from matching to mismatching leaves `input_sha256` unchanged and adds `selection.assessment_stale` (FR-067, FR-075). Superseded by FR-067 (bead bhn-h0b4.speckit.analyze). History: "the record paths the selection reads"; "a second shows a field outside it leaves the report unchanged". Superseded by FR-075 (bead bhn-h0b4.speckit.analyze). History: "changes only `recorded`, `selection.choice_eliminated` and `report_sha256`" |
| `RefreshPlan` | `unchanged`, `assessed` with the new `assessment` and `status`, `reopened` with its finding, or `absent` | from `SelectionRefresh.plan(record)`; `apply(plan)` writes it |
| `OccurrenceResolution` | the part, the occurrence, or the unresolved reference's finding | over spec 006's `Inventory` |
| `RecordSide` | a `Record`, its geometry map and its guideline catalog | a sealed version or the current record |
| `StageTable` | for each stage, the domains that reopen it | read from each stage's `recheck_domains` in the new profile revision (D1, FR-078). Superseded by FR-078 (bead bhn-h0b4.speckit.analyze). History: "in `flow.yaml`" |

## State of the selection

```text
(no selection.yaml) --agent authors candidates--> not_assessed
not_assessed --refresh--> assessed
assessed --refresh, inputs changed--> assessed (new digest)
assessed --confirm(decision, reviewed digest)--> confirmed
confirmed --refresh, inputs unchanged--> confirmed
confirmed --refresh, inputs changed--> confirmed, reported reopened; current = false
confirmed (reopened) --confirm(digest reviewed before the change)--> unchanged; selection.confirm_stale
confirmed (reopened) --selection.assess, user reviews the fresh report--> confirmed (reopened), fresh digest reviewed
confirmed (reopened) --confirm(new decision citing the old, fresh reviewed digest)--> confirmed; current = true
any --confirm, digest mismatch, candidate ineligible or recommendation conditional--> unchanged; selection.confirm_stale or selection.confirm_ineligible
any --refresh refused--> unchanged; current computed as usual, absent only when the digest can't be computed
```

Superseded by FR-068 and FR-069 (bead bhn-h0b4.speckit.analyze): the reopened path takes a fresh assessment and
review before the confirmation, and a refused refresh is shown. History:

```text
confirmed (reopened) --confirm(new decision citing the old, reviewed digest)--> confirmed; current = true
any --confirm, digest mismatch or candidate ineligible--> unchanged; selection.confirm_stale or selection.confirm_ineligible
```

A confirmed selection keeps its status through every refresh, and `current` is false while it is reopened.
