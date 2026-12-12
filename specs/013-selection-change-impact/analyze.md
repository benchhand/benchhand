<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analyze: Selection, change impact and re-checks

The analyze pass for 2026-12-10. It applies the plan critique (C), the resilience review (S), the four checklists (CHK) and the four needs-analyze items the tasks step left. The run has `human_approvals=no`, so the lead's analyze worker decided each point; the decisions a reviewer would have asked about are notes on `bhn-h0b4.speckit.analyze`.

The low bead is `bhn-h0b4.speckit.implement.1`. This pass adds one P3 to it, the hand-edited eliminated choice (see FR-054 below). It defers no P2.

## Findings

| Source | Severity | Disposition |
| --- | --- | --- |
| C1 | P1 | Fixed: new FR-053; research R2; data-model `DIGEST_SCOPE`. Tests: `bhn-rlo1d` (only an occurrence binding changed: new digest, old assessment not current), `bhn-299p8` (the report changes only when a `DIGEST_SCOPE` field changes) |
| C2 | P1 | Fixed: new FR-054. Tests: `bhn-u4uad` (right digest with a conditional, an eliminated, an unlisted and another part's candidate, each refused with both writes absent), `bhn-sy3dc` (`selection.choice_eliminated`) |
| C3 | P1 | Fixed: new FR-056; data-model `truncated`. Tests: `bhn-wn9bm` (an affected item past the payload cut is in the in-process result, and the payload names the cut), `bhn-7894a` (threshold and affected parts from the whole set) |
| C4 | P2 | Fixed: new FR-055; US1 scenarios 1 and 4. Test: `bhn-66wh0` (absent selection, refused refresh after a committed advance, then a successful repeat). The engine's side is under [For other specs](#for-other-specs) |
| C5 | P2 | Fixed: FR-022 superseded; data-model `selection`. Test: `bhn-wn9bm` (equal recorded digests over different inputs: changed; a side without a selection record: not compared) |
| C6 | P2 | Fixed: `bhn-ygmab` now blocks on `bhn-58gb`, and its acceptance runs SC-001 through it. The other three swaps (`bhn-bhx6m`, `bhn-gtgvi`, `bhn-3l97n`) wait on later work of specs 003, 001 and 012; the phase doc lists each as open with its slice |
| C7 | P2 | Fixed: FR-037 superseded, new FR-064; data-model verdict and stamp payload; quickstart §6. Tests: `bhn-b4tpr` (a success and a refusal or error example per tool), `bhn-ribeo`, `bhn-0to62` |
| SEC-001 | P1 | Fixed: new FR-060; research R11. Test: `bhn-92fko` (stage a change and move HEAD between capture and read with real git; the read gives the captured tree only) |
| SEC-002 | P1 | Fixed: new FR-062. Tests: `bhn-0to62` (a packet of an earlier snapshot at the same stage is refused; an edit made and undone during the assessment leaves the result unchanged). Superseded by FR-071 (bead bhn-h0b4.speckit.analyze). History: "an unstaged passing edit is refused; ... a change during the assessment is refused" |
| SEC-003 | P1 | Fixed: FR-048 superseded, new FR-061. Tests: `bhn-92fko` (a large blob, a count overflow and a timed-out read, each refused with the child ended), `bhn-0to62` and `bhn-ribeo` (no stamp and no verdict on `recheck.read_limit`) |
| SEC-004 | P1 | Fixed: FR-036 points to new FR-063. Test: `bhn-ribeo` (a raise that would exempt the staged change, a valid lowering, a first commit and a malformed baseline) |
| SEC-005 | P2 | Fixed: FR-041, FR-052 superseded; FR-061; data-model, plan and research R13. Test: `bhn-qoj4n` (each constant defined once, no `impact` table) |
| SEC-006 | P2 | Fixed: FR-034 superseded, FR-060. Test: `bhn-ribeo` (a new untracked record file fails staged mode and leaves committed mode's verdict unchanged) |
| api CHK003 | Fail | Fixed: FR-064; data-model. `bhn-b4tpr` |
| api CHK004 | Fail | Fixed: FR-064 (`impact.version_unknown`). `bhn-eerex` |
| api CHK005 | Fail | Fixed: FR-065; FR-005 superseded (`error`, not `major`). `bhn-rlo1d` |
| api CHK006 | Fail | Fixed: FR-037, FR-064. `bhn-ribeo` |
| api CHK010 | Fail | Fixed: FR-057; US3 scenario 4. `bhn-wn9bm` |
| api CHK014 | Fail | Fixed: FR-057. `bhn-7894a` |
| data CHK004 | Fail | Fixed: FR-055. `bhn-66wh0` already tests the lock span |
| data CHK005 | Fail | Fixed: FR-055. `bhn-66wh0` |
| data CHK006 | Fail | Fixed: FR-055; US1 scenario 1. `bhn-66wh0` |
| data CHK013 | Fail | Fixed: FR-060. `bhn-92fko`, `bhn-ribeo` |
| data CHK015 | Fail | Fixed: FR-048, FR-061. `bhn-0to62` |
| data CHK017 | Fail | Fixed: FR-041, FR-061. `bhn-qoj4n` |
| rules CHK003 | Fail | Fixed: FR-054. `bhn-sy3dc` |
| rules CHK004 | Fail | Fixed: FR-054. `bhn-u4uad` |
| rules CHK007 | Fail | Fixed: FR-066. `bhn-299p8` |
| rules CHK008 | Fail | Fixed: FR-066. `bhn-bo0sr` |
| rules CHK014 | Fail | Fixed: FR-057; data-model `removals`. `bhn-wn9bm`, `bhn-qoj4n` |
| rules CHK015 | Fail | Fixed: FR-056. `bhn-wn9bm` |
| rules CHK016 | Fail | Fixed: FR-058. `bhn-7894a` |
| rules CHK019 | Fail | Fixed: FR-059. `bhn-0jy6i` |
| rules CHK022 | Fail | Fixed: FR-062. `bhn-0to62` |
| rules CHK023 | Fail | Fixed: FR-063. `bhn-ribeo` |
| rules CHK024 | Fail | Fixed: FR-063. `bhn-ribeo` |
| rules CHK027 | Fail | Fixed: SC-004 adds IR-083. `bhn-58gb`'s acceptance already runs its test |
| Needs-analyze: the three impact limits | | Fixed: fixed constants, not registry keys (FR-041, FR-061). ADR-0026 decision 3 and the ADR-0024 amendment of 2026-12-06 turned work caps into constants, and none of these keys ever shipped, so none is retired |
| Needs-analyze: who adds the `impact` table | | Fixed: nobody. `contracts/config/benchhand.tsp` doesn't change (FR-041; plan, Contracts) |
| Needs-analyze: the manifest bound's name and overflow | | Fixed: `RECHECK_MAX_MANIFEST_ENTRIES`, 20,000; a larger tree is refused with `recheck.read_limit`, with no partial manifest (FR-048, FR-061) |
| Needs-analyze: `SelectionFacts.current` and `FlowStage.recheck_domains` | | The lead filed both under spec 001: `bhn-mol-g7o.13` and `bhn-mol-g7o.14`. `bhn-rlo1d` relates to `.13`, which needs no wait: B1 lands on its own. `bhn-7894a` relates to `.14` and uses a test flow. The swap `bhn-gtgvi` related to `.13` by mistake; it now blocks on `.14`, its real producer. The slice and the missing 001 wiring are under For other specs |

Counts: 41 rows fixed, none deferred or rejected. The rows hold 3 P1 and 4 P2 critique findings, 4 P1 and 2 P2 resilience findings, 24 failed checklist items and 4 needs-analyze items. One P3 goes to the low bead.

## Decisions taken here

- **Limits are constants** (FR-061). The payload cut `IMPACT_MAX_ENTRIES` is 1,000 per list, and verify's changed-path list keeps 100 paths. A snapshot holds at most 20,000 record files, 64 MiB for one file and 1 GiB in all, and its Git work has a 30 s deadline. Each is an estimate that `bhn-ygmab` measures.
- **One snapshot by object id** (FR-060). Staged mode uses `git write-tree`, which only adds tree objects, so the index is one tree and no read sees a later `git add`. The alternative, reading `:<path>` and checking the index again, still mixes two states between the checks.
- **The stamp's assessment reads the pinned index blobs** (FR-071), so an unstaged edit can't change what it stamps. Spec 007's assessment then reads a pinned blob source (For other specs). Superseded by FR-071 (bead bhn-h0b4.speckit.analyze). History: "**The stamp refuses unstaged record edits** (FR-062) rather than making spec 007's assessment read the index. This spec then needs no change to spec 007."
- **Committed mode reads HEAD's tree only** (FR-060). Stray files are a staged-mode check.
- **The baseline is HEAD for staged and HEAD's first parent for committed** (FR-063), as the prototype's "later than HEAD's" message implies. A first commit has no raise to check, and a malformed baseline fails closed.
- **A stamp at the gate just passed is accepted** (FR-063), as `test_a_stamp_at_the_gate_just_passed_is_accepted_after_the_stage_advanced` shows. Two or more stages behind is refused.
- **Eligibility is status `final` under the named part, with a recommendation that isn't conditional** (FR-054, FR-068). A user may confirm any `final` candidate, not only the recommended primary. Superseded by FR-068 (bead bhn-h0b4.speckit.analyze). History: "**Eligibility is status `final` under the named part** (FR-054)."
- **Malformed input is `status: error`** (FR-064), because spec 008 FR-035 says so. A state refusal (packet, unstaged decision, unknown version) is `refused`.
- **Every code is severity `error`** (FR-065). Each blocks a gate or refuses a write; nothing here is advisory.
- **The change set gains removals** (FR-057). They count toward the threshold with the domains the earlier side recorded, and additions count toward none (US4 scenario 4).
- **A refused guideline file leaves the comparison `incomplete`** (FR-070). Impact proves no `source` change, withholds carry-forward for every part whose route resolves to the file's profile, and marks the stages that read `source` as a window a gate treats as not passed. Superseded by FR-070 (bead bhn-h0b4.speckit.analyze). History: "**A refused guideline file stales every guideline-scoped part's `source` domain** (FR-059), since its scope is unknown."
- **The selection comparison hashes each side's inputs** (FR-022), as the prototype's caller does. Currency stays FR-044's fact.

## Checklists

| | Before | After |
| --- | --- | --- |
| Pass | 41 | 65 |
| Fail | 24 | 0 |

The counts cover `api.md`, `data.md` and `rules.md`. `requirements.md` (16 items) stays all pass.

## Coverage of the new FRs

| FRs | Tasks |
| --- | --- |
| FR-005 (severity), FR-053 | `bhn-rlo1d`, `bhn-299p8` |
| FR-054 | `bhn-u4uad`, `bhn-sy3dc` |
| FR-055 | `bhn-66wh0`; spec 001's `bhn-58gb` |
| FR-022, FR-056, FR-057 | `bhn-wn9bm`, `bhn-qoj4n`, `bhn-7894a` |
| FR-058 | `bhn-7894a` |
| FR-059 | `bhn-0jy6i` |
| FR-060, FR-061 | `bhn-92fko`, `bhn-qoj4n`, `bhn-0to62`, `bhn-ribeo` |
| FR-062 | `bhn-0to62` |
| FR-034, FR-036, FR-063 | `bhn-ribeo` |
| FR-037, FR-064 | `bhn-b4tpr`, `bhn-eerex`, `bhn-0to62`, `bhn-ribeo` |
| FR-065 | each task above for its own codes |
| FR-066 | `bhn-299p8`, `bhn-bo0sr` |
| FR-067 | `bhn-rlo1d`, `bhn-299p8` |
| FR-068, FR-069 | `bhn-u4uad`, `bhn-66wh0` |
| FR-070 | `bhn-wn9bm`, `bhn-0jy6i`, `bhn-7894a`; spec 001's `bhn-mol-g7o.15` |
| FR-071 | `bhn-0to62` |
| FR-072, FR-073 | `bhn-92fko`, `bhn-ribeo` |
| FR-074 | spec 001's `bhn-mol-g7o.13`, `bhn-mol-g7o.14`, `bhn-mol-g7o.15` |
| FR-075 | `bhn-299p8` |
| FR-076 | `bhn-wn9bm`, `bhn-7894a`; spec 001's `bhn-mol-g7o.15` |
| FR-077 | `bhn-92fko`, `bhn-ribeo` |
| FR-078 | `bhn-gtgvi`; spec 001's `bhn-mol-g7o.14` |
| FR-079 | `bhn-u7y1l`, `bhn-92fko`, `bhn-0to62`, `bhn-ribeo` |

## Review r1 (PR #332)

The GPT review blocked with nine P1 findings. The lead ruled each one, and those rulings are final. The fixes
add FR-067 to FR-074. They also mark the text each FR replaces as `Superseded by FR-0xx (bead
bhn-h0b4.speckit.analyze).`, with the old text under `History:`. Security stays at resilience: ordinary saves,
branch switches, empty files and oversized inputs.

| Finding | Ruling | FR or row changed |
| --- | --- | --- |
| 1. FR-053 hashes every value the assessment reads, but the report reads excluded metadata | Two digest layers. The digest covers the inputs the rules read, and display metadata (`status`, `recommendation`, `assessment`, the eliminated-choice finding) is left out by name. Each layer has its own test | new FR-067; FR-053; research R2; data-model `DIGEST_SCOPE`, `input_sha256` |
| 2. Confirmation checks the candidate but not the conditional recommendation | Confirmation needs a `final` candidate and a recommendation that isn't conditional, and any FR-008 or FR-066 condition refuses. The oracle `test_selection.py:126` to `139` becomes a no-write test | new FR-068; FR-054; plan B3 (was `plan.md:237`); analyze Decisions |
| 3. The reopened path confirms with a digest FR-049 refuses; the currency of a refused refresh is unstated | A fresh assessment and review come before confirmation, and the old digest gets `selection.confirm_stale`. A refused refresh leaves the record as it was, and currency is computed as usual. It is absent only when the digest can't be computed | spec: new FR-069, with FR-044, FR-046, FR-055 and US1 scenarios 3 and 4. data-model: the state diagram and `SelectionFacts`. quickstart §3. For other specs: `bhn-58gb` |
| 4. FR-059 states an unknown change as fact, and FR-057 can say `unchanged` over an unread side | With an unread side, the comparison is `incomplete` and lists its subjects. It proves no domain change. Carry-forward is held back for each part whose route resolves to the unread guideline's profile. A selection input lists its decision-bearing parts and holds back nothing. The `recheck` window fails closed with `recheck.comparison_incomplete`, and verify gains no `incomplete` status | spec: new FR-070, with FR-022, FR-057, FR-059 and FR-062 to FR-065 and Edge Cases. data-model: change impact. plan: principle V, B5 and the List item 16 row. quickstart §4. analyze: Decisions |
| 5. SEC-002: the evidence assessor reads a moving working tree | The assessor reads the pinned index blobs by object id, and both working-tree checks go. `recheck.unstaged_changes` and `recheck.snapshot_changed` are dropped, and a stray file refuses with `recheck.stray_file` | spec: new FR-071, with FR-062, FR-064 and FR-065. plan: B6 and the Spec 007 row. research R11. analyze: Decisions and For other specs |
| 6. SEC-003: no bound while Git lists; a 0-byte blob; display cap vs no verdict | The entry cap holds during enumeration and the stray-file scan, which stop at cap + 1. A size-0 blob is empty without a read. "No verdict" covers work limits only | new FR-072; FR-061; plan B6; data-model verdict |
| 7. SEC-001/004: HEAD and index can pair two branches, and an unborn HEAD is ambiguous | Read HEAD, the index, then HEAD again, and a move gives `recheck.snapshot_moved`. An unborn HEAD has no baseline, and a broken ref is refused under FR-060. Four tests | spec: new FR-073, with FR-060 and FR-063 to FR-065. plan B6. research R11. quickstart §6 |
| 8. No single handoff to spec 001 | `SelectionFacts.current` is an optional boolean, and absent fails closed. `recheck_domains` (`bhn-mol-g7o.14`) is a prerequisite. The engine work is `bhn-mol-g7o.15`. The guard goes in a new profile revision | new FR-074; plan Contracts rows and Spec 001 interface row; data-model `SelectionFacts`; For other specs |
| 9. Plan rows prescribe superseded work; markers lack bead or `History:` | Supersede the constitution row's settings table and its spec 009 request. B5 and the approvals interface list removals, and B5 gets a removed-subject case. Each marker gets its bead and `History:` | plan principle II, `plan.md:168` to `170`, B4 (`250` to `251`), B5, B6, List item 16 and Spec 009 rows, Review round 1; research R13 (`185` to `193`); data-model `truncated`, verdict, config markers |

## Review r2 (PR #332)

The GPT review of round two blocked again. Round-one findings 1, 4, 7 and 8 stayed open, it found one new P1,
and it asked for two P2 corrections. Findings 2, 3 and 6 are closed. The lead ruled each open point, and those
rulings are final. The fixes add FR-075 to FR-079 and mark the text each FR replaces as in round one.

| Finding | Ruling | FR or row changed |
| --- | --- | --- |
| 1. FR-067's display-layer test forbids `selection.assessment_stale`, but the oracle adds it when the recorded digest stops matching | The display-layer test allows the stale finding. Changing only the recorded digest from matching to mismatching leaves `input_sha256` unchanged and adds `selection.assessment_stale`, as `test_selection.py:282` to `294` checks. The input digest still leaves the metadata out | spec: new FR-075, with FR-067. data-model: `DIGEST_SCOPE`. Bead `bhn-299p8` |
| 4. FR-070 exempts a selection-only incomplete comparison, but with the earlier side unread the currency fact can still be true | An unreadable selection side fails closed. The `recheck` window covers every stage whose gate reads the selection (in the hybrid fixture, the stage `layout_freeze` gates) and carries `recheck.comparison_incomplete`. Carry-forward doesn't change, and no `source` change is invented. The exemption is gone. Asked by the worker, the lead ruled that either side opens the window, with one test per side | spec: new FR-076, with FR-070. data-model: change impact `recheck`. plan: B5. quickstart §4. Beads `bhn-wn9bm`, `bhn-7894a` and `bhn-mol-g7o.15` |
| 5 (P2). The handoff says the lead files the Spec 007 bead | The bead is `bhn-mol-opew.5` | analyze: For other specs, Spec 007 (was `analyze.md:132`). plan: the Spec 007 row (was `plan.md:308`) |
| 7. A committed verify on an unborn branch takes the no-baseline path, but it has no tree to judge | A committed verify on an unborn HEAD refuses with `recheck.no_target` and gives no verdict, so it never counts as passing. A first commit has a judged tree and no parent, and takes FR-063's no-baseline path. Staged mode on an unborn HEAD takes that path as before. Tests: the committed-unborn refusal and a first-commit verify | spec: new FR-077, with FR-063, FR-064, FR-065 and FR-073. plan: B6. research: R11. quickstart §6. Beads `bhn-ribeo` and `bhn-92fko` |
| 8. `plan.md:194` and `213` put `recheck_domains` and the B5 swap in the shipped legacy `flow.yaml` | Both go in the new profile revision. The legacy `flow.yaml` stays pinned and unchanged | spec: new FR-078, with FR-074. plan: the Contracts row (was `194`), B5 (was `213`), the Spec 001 interface row, principle IV and D1. research: R7. data-model: `StageTable`. Beads `bhn-gtgvi` and `bhn-mol-g7o.14` |
| 9 (P2). The superseded limit-registry sentence of plan Review round 1 (`plan.md:388` to `391`) sits outside `History:` | It moves under `History:` | plan Review round 1 |
| New. Verify compares Git blob ids, but the stamp stores only SHA-256 digests | Each manifest entry stores `blob`, the object id as Git reports it in the repository's own hash algorithm, and keeps `sha256` of the raw bytes for evidence and display. Verify compares `blob` values only and keeps its statuses, with no `incomplete`. Asked by the worker what `record_sha256` hashes, the lead dropped the field, because a display-only digest that verify never compares could mislead. Tests run in a SHA-1 repository, and in a SHA-256 one unless Git lacks that format | spec: new FR-079, with FR-035, FR-048 and Key Entities. data-model: the stamp's `manifest`, with the `record_sha256` row removed. plan: the `recheck-stamp.tsp` row, B6 and D2. research: R11. quickstart §6. Beads `bhn-u7y1l`, `bhn-0to62`, `bhn-ribeo` and `bhn-92fko` |

## For other specs

- **Spec 001, `bhn-58gb`** (FR-055, FR-069): the refresh runs after the advance commits. The engine adds the refresh's plan and findings to the committed advance's result and never undoes the advance. A refused refresh leaves the record as it was, and the currency fact is computed as usual. It is absent only when the digest can't be computed, and then `layout_freeze` fails closed. Superseded by FR-069 (bead bhn-h0b4.speckit.analyze). History: "A refused refresh leaves `current` false, so `layout_freeze` fails closed."
- **Spec 001, `bhn-mol-g7o.13` and `bhn-mol-g7o.14`**: both carry `rc.5` and `rc.9` and no cut edge. `bhn-gtgvi` (`rc.6`) now blocks on `.14`, so `.14` must land in `rc.6` or earlier, or `bhn-gtgvi` moves to `.14`'s slice. `.13`'s description names `bhn-7894a` and `bhn-gtgvi` as consumers; they read `.14`. `current` is an optional boolean, not `Presence`; absent means unavailable, and `layout_freeze` fails closed (FR-074). `.14`'s `FlowStage.recheck_domains` is a prerequisite. `.14` fills each stage's domains in the new profile revision, not in the legacy `flow.yaml` (FR-078). Superseded by FR-074 (bead bhn-h0b4.speckit.analyze). History: "Its `current: Presence` differs from plan.md's `current: boolean`; spec 001 picks one."
- **Spec 001, `bhn-mol-g7o.15`**: the engine work. It covers the flow data change that makes `layout_freeze` require `has(record.selection.current) && record.selection.current` (plan.md, Contracts), in a new profile revision. The pinned legacy profile doesn't change (FR-074; 001 FR-002, FR-075). It also covers the engine applying `proposed_recheck_from` at the next transition, lowering only, with a decision record (FR-043), and a gate over an incomplete comparison's `recheck` window not passing (FR-070). That window includes the one an unreadable selection side opens, earlier or current (FR-076). Superseded by FR-076 (bead bhn-h0b4.speckit.analyze). History: its notes say "A selection-only incomplete opens no window". `bhn-mol-g7o.13` covers the fact read only. Its description's item 2 says the engine never applies the re-entry on its own, which differs from FR-043. Superseded by FR-074 (bead bhn-h0b4.speckit.analyze). History: "**Spec 001, no task yet**", and the guard went into `flow.yaml` and `hybrid.yaml` in place.
- **Spec 007** (FR-071): the evidence assessment the stamp binds reads a pinned blob source rather than `root: Path` (`record/evidence/reader.py`). The request is bead `bhn-mol-opew.5`. Superseded by analyze r2 (bead bhn-h0b4.speckit.analyze). History: "This is a request; the lead files the 007 bead."
- **List item 16 (spec 012)**: the change set keys are `fingerprints.subject_key` values, and removals are listed (FR-057). The in-process `ChangeImpact` is never cut, and a payload with a non-empty `truncated` is incomplete (FR-056). A `status: incomplete` comparison lists the subjects it couldn't read, and none of them is proved unaffected (FR-070).
