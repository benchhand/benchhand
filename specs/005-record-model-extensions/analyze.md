<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Analyze: Record model extensions

_Dated record of an earlier review. [ADR-0026](../../docs/adr/0026-threat-model.md) and the S2 spec cut supersede any no-follow resolution, separate writer lock or URL-userinfo warning named below (FreeCAD pins are unaffected), and the spec, research and data model govern. The text stays as history._

**Date**: 2026-11-28 | **Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Molecule**: `bhn-mol-st6`,
implement step `bhn-mol-t0l`, analyze step `bhn-mol-z3c`

This pass applies the plan review ([critique.md](critique.md), [security-review.md](security-review.md), the four
`checklists/`), the task review ([task-review.md](task-review.md)) and this spec's section of the cross-spec ledger
to the spec, the plan, the data model and the task graph. Every finding is fixed or deferred with its phase. None
is rejected. No checklist item fails.

Fix pass 2 applies the analyze check ([analyze-check.md](analyze-check.md), GPT-6.2-sol, verdict blocked). Its
findings are under [Analyze check, fix pass 2](#analyze-check-fix-pass-2). Its owner calls are the owner
questions below, and what other specs must change is under [For other specs](#for-other-specs).

## Decisions taken here

Each is a technical, ownership or wording call, recorded so the lead can review it.

| # | Decision | Why |
| --- | --- | --- |
| D1 | The FDM print settings and cosmetic faces (`bhn-mntz.1`, `bhn-mntz.2`) are a 005 block in Phase 2, **B12**: the record fields and two record rules. They are not a Phase 4 record change that ships with spec 7. | The owner put the fields in 005 and gave their full list, so no consumer is needed to fix the shape. Phase 2 is where the design plan puts record contract additions (`docs/design-plan.md:566`). It matches the owner's annotation-set precedent: Phase 2 publishes the contract and the record rules, and Phase 4 builds the consumers (clarification Q1). The fields extend models that already exist: the FDM `operation`, its `orientation` and `supports`, and `critical_surface`, whose `cosmetic` role the profile already names (`contracts/record/product.tsp:287`). Every change is additive, so a field spec 7 adds later is a minor bump. With spec 7, the record shape would belong to a stage spec, and specs 9 and 36 would have nothing to cite until it is written. |
| D2 | A wrong-dimension unit that validated before is the one stated exception to FR-046. It stays a minor bump, and each versioning entry names it. The Python validator is the authority. The generated Ajv validators treat `x-dimension` as an annotation. | Such a value was already wrong in meaning. No release tag exists yet (research R7). No UI validates record documents in Phase 2, so an Ajv keyword waits for one (FR-060, FR-086). |
| D3 | A bought part's envelope is the `model.py` in its part folder, seen as a file and never run. A STEP counts only with no artifact, or a matching one. | It is the record's existing evidence of envelope geometry, and the core may not run it (constitution III). FR-085 and the data model's decision table. |
| D4 | Measured calibration: `samples` and a source kind other than `supplier`, `estimate`, `calculation` and `guideline`. The later date wins in a tier. A tie of one date is UNKNOWN. | A re-calibration supersedes the earlier one. A same-day tie has no honest winner (FR-022). |
| D5 | Comparison outcomes are `less`, `equal`, `greater`, `overlap` and UNKNOWN. The tolerance is `1e-12 + 1e-12 * abs(value)`, and an overflow is a named UNKNOWN. | Critique C4. The absolute term makes the round trip defined at 0 and for small `deg_C` values (FR-056, SC-011). |
| D6 | The storage question asks spec 003's `storage.sealed_binaries`. `flow.profile.storage_results_in_git` leaves `required`, and neither boolean is written. Removing them waits for a 2.0.0 product contract. | Ledger 003-M4 under ruling 6 (no breaking change before the consumer moves) and ruling 5 (no migrate apply) (FR-087). |
| D7 | Annotation edits carry `id`, `op` (`add`, `replace`, `remove`) and a key per entry kind. | Critique C7 (FR-084). |
| D8 | `RecordTransaction` takes a writer lock and journals earlier bytes under `.benchhand/record-txn/`, recovered at the next open. | Security S2. In-memory rollback can't survive a killed process (FR-081; plan M17 and Complexity Tracking). |
| D9 | Work bounds: the shared reader's file limits (4 MiB, depth 64, 100 aliases, from spec 003 or 007, whichever lands first), 10 000 annotation references, 2 000 part files. | Security S6. The largest record file in `reference/examples` is 13 KB, so the bounds leave three orders of magnitude (FR-083). |
| D10 | New URL fields refuse userinfo (`Common.public_url`, `HttpsUrl`). An existing `Common.url` with userinfo got a warning, and the published pattern stays. *Security cut S19 removed the warning, `record.url_credentials` (owner, item 62).* | Security S5 without narrowing a published scalar (FR-082). |
| D11 | The moved model keeps the name `Common.Quantity.quantity`. | It is the `$defs` name `record/common` already publishes, so the alias is a bare `$ref` of the same name (plan M15). Spec 008's `bhn-0jw2` has a note. |
| D12 | Spec 002 adds the field for its condition-and-message rules across parameters (lead decision 002-Q2) to `record/part`. This spec adds `parameters` only, and FR-068 gives canonical values. | The rule shape is the CEL pipeline's (plan M16). |
| D13 | A bought part counts as a pass only when its basis is cleared and it has no error finding. Naming a STEP `artifact` makes its bytes required evidence. A STEP that names none is never checked for bytes. | Check C2: without a pass rule, a changed STEP beside an envelope gave both no error and an error. The decision table is now normative in the spec (FR-012, FR-014, FR-015, FR-085). |
| D14 | A support trade-off names one contact region (`supports.tradeoffs[].region`), so two regions on one cosmetic face need two. | Check C8: FR-075 already required each region to be named, and a per-face key let one trade-off clear every later contact on that face. Owner question 4. |
| D15 | A multi-file read compares a generation counter and the journal's presence before and after. It reads once more on a change, and gives `record.read_inconsistent` on a second change. | Check S2: a reader takes no lock and needs no write access, so a read-only copy still reads (FR-081). |
| D16 | The profile input holds no free text, so a submitted credential is a schema refusal at its pointer. The finding count follows from the work bounds, with no cap of its own. | Check S5 and S6: every answer is an enum, a boolean or a number (`contracts/record/product.tsp:225` to `:300`). A cap would need spec 008's omitted-items finding, while one finding per code and location already bounds the count (FR-082, FR-083). |
| D17 | The generated TypeScript keyword for `x-dimension` belongs to spec 38, the preview host. | Check C1. Phase 5 brings `ui/` (`docs/design-plan.md:593`), and spec 38 is its host. Assumption: it is the first spec whose UI reads record documents (FR-086). |
| D18 | The Phase 3 gate's fallback is an opt-in test in `bhn-6bia`'s module, run on the copy through the same chain. | Check T2: spec 011 names `Chain.call` but no call-context constructor yet, so a `python -c` call would not be executable as written. |

## Findings and their dispositions

Counts: 53 rows. 47 are fixed, 4 are fixed with a deferred part (C1, S4, security CHK006, T10), 1 is a lead-approved
exception (T4), 1 needs no 005 change (`bhn-b4an.1`), and none are rejected.

No review has a low finding, so there is no `review-low` bead. The critique has 2 high and 6 medium findings (C1 to
C8), the security review 2 high, 4 medium and 0 low (S1 to S6, `low_count: 0`), and the task review 7 high and 5
medium (T1 to T12). Each failed checklist item maps to one of those.

### Plan review: critique

| Source | Disposition |
| --- | --- |
| C1 | Fixed: spec FR-044, FR-046, FR-060, FR-086, SC-009, Edge Cases; plan Contracts. Tasks `bhn-gi0j` (prior-valid fixture and both verdicts), `bhn-o2v1` (versioning entries) and `bhn-qmve` (whole-change check). The Ajv keyword is deferred until a UI validates record documents itself (Phase 5 at the earliest). |
| C2 | Fixed: spec FR-012, FR-013, FR-085, SC-003; data-model decision table; research R8 note; quickstart 4. Task `bhn-uoc5`. |
| C3 | Fixed: spec FR-018, FR-022; data-model Supplier calibration; research R9 note. Tasks `bhn-ajhh` and `bhn-e8he`. |
| C4 | Fixed: spec FR-056, SC-011; data-model Conversion and comparison; research R6 note. Task `bhn-zgcd`. |
| C5 | Fixed: spec FR-010 ("MUST NOT"); B9 was already split into five tasks. The question-text test is in `bhn-zxpb`, and the shipped prose stays with spec 008's `bhn-635k` (related). |
| C6 | Fixed: spec A-10, FR-077, FR-078, Conformance with spec 011; plan B11, conformance row 8. Tasks `bhn-4vsj` (contract and payloads) and `bhn-6bia` (bindings and chain test). Spec 24 registers after both. |
| C7 | Fixed: spec FR-084; data-model Edit identity; research R13 note. Tasks `bhn-f4q6` and `bhn-i1n5`. |
| C8 | Fixed: spec User Story 10, FR-069 to FR-076, SC-016, Clarifications (c); plan B12; data-model FDM print settings and Cosmetic faces; quickstart 11. New tasks `bhn-4lt5` (contract) and `bhn-1hl5` (rules and reader). Decision D1. |

### Plan review: security

| Source | Disposition |
| --- | --- |
| S1 | Fixed: spec FR-030, FR-079; data-model Approval manifest hash; plan B6, M18. Tests are in `bhn-sqtk` (three reader states, `decision.manifest_integrity`, `approval_evidence`) and in `bhn-xwfx` (the real reader's absent and failed cases). Freeze, release and gate-packet use is a requirement on specs 16 and 36 (plan M18, ledger). |
| S2 | Fixed: spec FR-081, SC-017; data-model Record transaction; plan Complexity Tracking. New task `bhn-t442`: overlapping writers, id allocation, a killed process and recovery, an unrecoverable journal, and reader visibility. |
| S3 | Fixed: spec FR-080; data-model Record transaction. Tests are in `bhn-jgir` (write containment, a FIFO and a swapped folder), `bhn-t442` (restore containment) and `bhn-uoc5` (artifact reads). The helper is shared with spec 003's `bhn-kumu`, whichever lands first. |
| S4 | Fixed with a deferred part: spec Out of scope; plan M19; `bhn-5rqz` stays contract only. The install-time checks are deferred to Phase 4, specs 28 and 010, because nothing installs a pin before then. They are added to the ledger with named negative cases. |
| S5 | Fixed: spec FR-082; data-model Limits and safe text. Tests are in `bhn-2mse` and `bhn-5rqz` (userinfo refused), new `bhn-r92c` (a supplier URL with a seeded secret), `bhn-vpfa` (a refusal neither quoted nor persisted), `bhn-lmoa` (no free text in findings) and `bhn-6bia` (seeded secret at the tool boundary). |
| S6 | Fixed: spec FR-083; data-model Limits and safe text. Task `bhn-a6pc` has the named bounds, `record.work_limit`, and reference-count and part-count cases. It relates to `bhn-fn9s` (003) and `bhn-zbq2` (007). |

### Checklist items that failed

Each closes with the finding it cites. The re-marks are in `checklists/`.

| Source | Disposition |
| --- | --- |
| api-contract CHK002 | Fixed with C1. |
| api-contract CHK003 | Fixed with C6. |
| api-contract CHK006 | Fixed with C3. |
| api-contract CHK008 | Fixed with C4. |
| record-evidence CHK002 | Fixed with C2. |
| record-evidence CHK005 | Fixed with C3. |
| record-evidence CHK007 | Fixed with C7. |
| record-evidence CHK009 | Fixed with C5. |
| record-evidence CHK010 | Fixed with C8. |
| security CHK002 | Fixed with S1. |
| security CHK004 | Fixed with S2. |
| security CHK006 | Fixed with S3. Its S4 half is deferred to Phase 4, specs 28 and 010, and the spec now says so (Out of scope). |
| security CHK007 | Fixed with S5. |
| security CHK008 | Fixed with S6. |

### Task review

| Source | Disposition |
| --- | --- |
| T1 | Fixed: `bhn-8kwl` (breaking-check alias rule) is folded into `bhn-6g32` and closed, so the first deliverable has no prerequisite. The round trips moved to `bhn-zgcd`. |
| T2 | Fixed: `bhn-okxu` is the Phase 2 gate and waits on every Phase 2 task, the three swaps included. The new final gate `bhn-bohp` waits on every task. Both name their smoke commands against a `mktemp -d` copy of a real record. |
| T3 | Fixed: `bhn-4vsj` now holds the contract and payloads only. The new `bhn-6bia` holds the bindings and one chain test: success, refusal order, the argument budget before the body, inputs, audit, the outbound path and a seeded secret. Spec 24 is downstream. |
| T4 | `bhn-0hfs`'s three hard edges to spec 006: **lead-approved exception** (ruling 2). Fixed otherwise: `bhn-xwfx` relates to `bhn-4wby` and `bhn-iiwk` in place of the 003 epic. `bhn-0jw2` relates to `bhn-6g32`, with a note. The instructions to add hard links later are gone. `bhn-z9pz` makes transactional use of AP-1's writer a stated prerequisite with a test. |
| T5 | Fixed with C1: the fixture and both verdicts are in the tightening task `bhn-gi0j`, and `bhn-qmve` is the whole-change check against the pre-change base. |
| T6 | Fixed with S2 and S3: `bhn-jgir` is split into the typed save (`bhn-jgir`) and the transaction (`bhn-t442`). |
| T7 | Fixed with S1. |
| T8 | Fixed with C8 (decision D1). |
| T9 | Fixed: new contract task `bhn-7d42` (FR-087). `bhn-zxpb` relates to `bhn-1lo4` and `bhn-635k`, and `test_guide_text.py` is dropped. |
| T10 | Fixed with S4, S5 and S6. S4's install cases are deferred to Phase 4 (specs 28 and 010). |
| T11 | Fixed: the acceptance criteria name exact inputs and outcomes in `bhn-uoc5`, `bhn-ajhh`, `bhn-e8he`, `bhn-gi0j`, `bhn-zgcd`, `bhn-t069`, `bhn-f4q6` and `bhn-i1n5`. The derivation semantics stay in Phase 4. |
| T12 | Fixed: the SC-014 uniqueness scan is in `bhn-6g32`. `bhn-qmve` is the whole-change and generated-fixture check. `just capabilities` is named in `bhn-rdma`, `bhn-e3i7` and `bhn-4vsj`, and the timing command in `bhn-okxu`. `bhn-t65f` is split into contract and reader (`bhn-div5`). |

### Cross-spec ledger, this spec's section

| Source | Disposition |
| --- | --- |
| bhn-mntz.1, bhn-mntz.2 (owner) | Fixed: decision D1, block B12, `bhn-4lt5` and `bhn-1hl5`, related to `bhn-mntz.1`, `bhn-mntz.2`, spec 9 (`bhn-gxdg`) and spec 36 (`bhn-b4an`) as consumers. |
| 005-M1 | Fixed: spec A-10 and FR-077. Spec 007's half was done at `b3fd5e6a`. |
| 005-M6 | Fixed: the `bhn-1fn` row is dropped from the beads table, which says it stays with the Phase 4 import. |
| 005-M14 | Fixed: the FR-025 and SC-001 citations. |
| 001-M12 | Fixed: the IR-166 row names spec 008's guide. |
| 003-M4 | Fixed with T9 (decision D6). |
| 005-M3 | Fixed with T4: `bhn-0jw2` relates to `bhn-6g32`. |
| 010-M6 | Fixed: `EnvironmentLock` is named in the plan and data model, and it was already in `bhn-5rqz`. |
| 006-M3 | Fixed: `warning()` is in `bhn-uoc5`, added by whichever lands first, as before. |
| 006-M4 | Fixed: as before, in `bhn-o2v1` and `bhn-zgcd`. |
| 006-M5 | Fixed: the `blocks` edges from `bhn-0hfs` to `bhn-pjjo` (B1), `bhn-ygtv` (B2) and `bhn-1j9m` (B4) exist, and are now in `tasks.graph.json`. |
| 002-M10 (with 002-Q2) | Fixed: FR-068 gives canonical values, and `bhn-t069` tests them. Decision D12 gives the rule field to spec 002. |
| bhn-b4an.1 (Specs 29 and 36 section) | No 005 change needed: the bed size comes from the existing machine envelope in `record/manufacturing-capabilities` (`envelope`, `contracts/record/manufacturing-capabilities.tsp:183`). The machine profile stays out of scope (spec A-9). |

### Analyze check, fix pass 2

One row per finding of [analyze-check.md](analyze-check.md). Counts: 11 rows. 8 are fixed. 3 are fixed on this
spec's side, with a part that only another spec can do (S1/T7, S4/T10, T4), listed under For other specs. None is
rejected. The check has no low finding, and this spec has no `review-low` bead.

| Source | Disposition |
| --- | --- |
| C1/T5 (high) | Fixed. FR-061 limits its unchanged-validity promise to the B1 move, and names B2's rule as FR-060's exception. FR-086 and Out of scope give the TypeScript keyword to spec 38 (D17). `bhn-gi0j` notes it. |
| C2/T11 (high) | Fixed. The decision table is normative in the spec, after FR-017, with a pass column (D13). FR-012, FR-014, FR-015 and FR-085 follow it. Also updated: data-model Bought-part geometry, research R8 note and quickstart 4. `bhn-uoc5` asserts the basis, the findings and `counts_as_pass` per row, for a named artifact (required) and an unnamed one (optional), missing or changed. Re-check (fix pass 3): FR-014 now calls only a named STEP artifact frozen evidence (FR-015). The check settles the STEP before it opens `model.py`, so the counting-STEP row's "none" holds beside a symlinked or FIFO `model.py`, and `bhn-uoc5` tests that case. |
| T2/T12 (high) | Fixed. `bhn-okxu` wraps the copy's path in `Path`, since `validate(root: Path)` is at `record/validate.py:47`. `bhn-bohp` runs `benchhand debug call <tool> '<json>' --project DIR` (009 FR-011, FR-046, FR-047, at 009's analyze commit `782a66d6`). It relates to `bhn-li5a`, with an `external_dependency` note, and its fallback is `bhn-6bia`'s opt-in test (D18). |
| C6/T3 (high) | Fixed. FR-077 and plan Contracts 3 give `project.check_profile` the input `NoArguments`, the status `ok` and the verdict `fail` or `pass`. `bhn-4vsj` has the example. `bhn-6bia` asserts the verdict through the chain, and that the findings equal `check_profile(root)` in spec 008's order. A non-empty argument is refused before the body. |
| S1/T7 (high) | Fixed on this side. Plan M18 names the four consumer cases: verified counts; absent and failed don't, and failed gives `decision.manifest_integrity`; a legacy decision with no hash stays valid and doesn't count. FR-079 points to M18, and `bhn-xwfx` has a note. The cases themselves are specs 16 and 36's: no freeze, gate packet or release code exists in this spec. |
| S2/S3/T6 (high) | Fixed. FR-080 opens each file once, through one handle, and refuses a folder, FIFO or device without blocking. FR-081 and SC-017 require one committed state across a multi-file read (D15). Data-model Consistent reads and One handle per file, and research R12 note. `bhn-t442` tests a commit, a start and repeated commits during a read, and a read-only copy. `bhn-uoc5` tests a FIFO, a folder and a folder swapped during use. |
| C8/T8 (medium) | Fixed, per contact region (D14; owner question 4). Data-model `supports.tradeoffs[].region`, unique by surface and region. Also updated: User Story 10's test and scenario 4, SC-016 and quickstart 11. `bhn-4lt5` has the key and its refusals, and `bhn-1hl5` tests two regions on one face with one trade-off. |
| S4/T10 (medium) | Fixed on this side, deferred to Phase 4 because nothing installs a pin before then. Plan M19 and Out of scope give one owner per check: spec 010 (`bhn-5by1`) the lock and package checks and the no-shell rule, and spec 28 (`bhn-ynwu`) the addon commit. Only the lead can put them on those beads. |
| S5/S6/T10 (medium) | Fixed (D16). FR-082 and data-model No free text: a string answer is refused at its pointer. `bhn-vpfa` makes a seeded secret the input's one defect, as an answer and as the decision id, and `bhn-6bia` does the same through the chain. `bhn-lmoa` seeds a record string instead. FR-083 and data-model Finding count give the derived bound, and make `record.work_limit` an error. `bhn-a6pc` tests the count at the limits. |
| T9 (medium) | Fixed. FR-001 and FR-002 state the storage exceptions: the question's wording and the field it fills. `bhn-lmoa` tests each legacy boolean alone, both together, and either with `sealed_binaries`. |
| T4 (high) | Fixed on this side: plan M3 records the approved `related` edge in place of a hard dependency. `bhn-0jw2` is spec 008's bead, so its spelling goes to For other specs. |

The check's checklist sample re-marked six items as partial. They pass again with the fixes above, and each now
cites its fix: api-contract CHK002 (C1) and CHK003 (C6), record-evidence CHK002 (C2) and CHK010 (C8), and
security CHK002 (S1) and CHK004 (S2). The evidence of security CHK006 to CHK008 is updated too.

## Checklist counts

| Checklist | Before | After |
| --- | --- | --- |
| requirements.md | 16 pass, 0 fail | 16 pass, 0 fail |
| api-contract.md | 4 pass, 4 fail | 8 pass, 0 fail |
| record-evidence.md | 5 pass, 5 fail | 10 pass, 0 fail |
| security.md | 3 pass, 5 fail | 8 pass, 0 fail |
| **Total** | **28 pass, 14 fail** | **42 pass, 0 fail** |

security CHK006 passes with its S4 half stated as a Phase 4 handoff to specs 28 and 010.

Fix pass 2 changes no count. Six items the analyze check marked partial were fixed and stay pass, and their
evidence cites the fix (see the end of the fix pass 2 table).

## Coverage: every FR to a task

The tasks are named by their bead ids. `tasks.graph.json` holds the same tasks under the keys `T001` to `T038`, less `T003`
(`bhn-8kwl`, closed).

| FR | Tasks |
| --- | --- |
| FR-001 | `bhn-zxpb` |
| FR-002, FR-003 | `bhn-vpfa` |
| FR-004 | `bhn-zxpb`, `bhn-vpfa` (refusal order) |
| FR-005 | `bhn-vpfa`, `bhn-t442` (id allocation) |
| FR-006 | `bhn-t442`, `bhn-vpfa` |
| FR-007 | `bhn-jgir`, `bhn-vpfa` |
| FR-008, FR-009 | `bhn-lmoa` |
| FR-010 | `bhn-zxpb` (question text); shipped prose in spec 008's `bhn-635k` |
| FR-011 | `bhn-2mse` |
| FR-012, FR-013 | `bhn-uoc5` |
| FR-014, FR-015 | `bhn-2mse`, `bhn-uoc5` |
| FR-016, FR-017 | `bhn-uoc5` |
| FR-018 | `bhn-ajhh` |
| FR-019 to FR-022 | `bhn-e8he` |
| FR-023, FR-025, FR-026 | `bhn-t65f` |
| FR-024 | `bhn-div5` |
| FR-027, FR-028 | `bhn-x5la` |
| FR-029, FR-030 | `bhn-sqtk`, `bhn-xwfx` |
| FR-031 to FR-033 | `bhn-5rqz` |
| FR-034, FR-038 | `bhn-f4q6` |
| FR-035, FR-036, FR-039, FR-041, FR-042 | `bhn-f4q6`, `bhn-i1n5` |
| FR-037 | `bhn-i1n5` |
| FR-040 | `bhn-i1n5`, `bhn-0hfs` |
| FR-043 | every contract task, and `bhn-qmve` |
| FR-044 | `bhn-6g32`, `bhn-o2v1`, `bhn-qmve` |
| FR-045 | `bhn-qmve` |
| FR-046 | `bhn-qmve`, `bhn-okxu` |
| FR-047 | `bhn-gi0j`, and each rule task's located findings |
| FR-048 | `bhn-zxpb`, `bhn-vpfa`, `bhn-lmoa` |
| FR-049, FR-061 | `bhn-6g32` |
| FR-050, FR-059 | `bhn-6g32`, `bhn-vbm2` |
| FR-051 | `bhn-6g32`, `bhn-vbm2`, `bhn-zgcd` |
| FR-052, FR-054 | `bhn-gi0j` |
| FR-053 | `bhn-o2v1`, `bhn-gi0j` |
| FR-055, FR-056 | `bhn-zgcd` |
| FR-057 | `bhn-6g32`; spec 008's `bhn-0jw2` consumes it |
| FR-058 | `bhn-o2v1` |
| FR-060 | `bhn-gi0j`, `bhn-qmve` |
| FR-062, FR-063 | `bhn-e3i7` |
| FR-064, FR-065, FR-067, FR-068 | `bhn-t069` |
| FR-066 | `bhn-e3i7`, `bhn-t069` |
| FR-069 to FR-072, FR-074 | `bhn-4lt5` |
| FR-073 | `bhn-1hl5` |
| FR-075, FR-076 | `bhn-4lt5`, `bhn-1hl5` |
| FR-077 | `bhn-4vsj`, `bhn-6bia` |
| FR-078 | `bhn-6bia` |
| FR-079 | `bhn-sqtk`, `bhn-xwfx` |
| FR-080 | `bhn-jgir`, `bhn-t442`, `bhn-uoc5` |
| FR-081 | `bhn-t442` |
| FR-082 | `bhn-2mse`, `bhn-5rqz`, `bhn-r92c`, `bhn-vpfa`, `bhn-lmoa`, `bhn-6bia` |
| FR-083 | `bhn-a6pc` |
| FR-084 | `bhn-f4q6`, `bhn-i1n5` |
| FR-085 | `bhn-uoc5` |
| FR-086 | `bhn-gi0j` |
| FR-087 | `bhn-7d42`, `bhn-zxpb`, `bhn-vpfa`, `bhn-lmoa` |

Every SC has a task:

| SC | Tasks |
| --- | --- |
| SC-001, SC-002 | `bhn-zxpb`, `bhn-vpfa`, `bhn-lmoa` |
| SC-003 | `bhn-uoc5` |
| SC-004 | `bhn-e8he` |
| SC-005 | `bhn-t65f`, `bhn-div5` |
| SC-006 | `bhn-sqtk`, `bhn-xwfx` |
| SC-007 | `bhn-5rqz` |
| SC-008 | `bhn-i1n5` |
| SC-009 | `bhn-qmve`, `bhn-okxu` |
| SC-010 | `bhn-6g32`, `bhn-qmve` |
| SC-011 | `bhn-6g32`, `bhn-zgcd` |
| SC-012 | `bhn-gi0j` |
| SC-013 | `bhn-o2v1` |
| SC-014 | `bhn-6g32` |
| SC-015 | `bhn-t069` |
| SC-016 | `bhn-1hl5` |
| SC-017 | `bhn-t442` |

`bhn-rdma` holds spec A-13. The gates are `bhn-okxu` (Phase 2) and `bhn-bohp` (final).

## needs-011

These meet spec 011, which is in its second fix pass. They are written against 011's current FRs, and the lead
reconciles them.

- `bhn-6bia`: the argument budget refuses before the body (011 FR-069).
- `bhn-6bia`: one audit entry per call, best effort (011 FR-043, FR-068, and owner answer 011-S5). The tools are
  `sync`, so the audit job id doesn't apply.
- `bhn-6bia`: each result passes the outbound path once, with spec 008's cut on MCP only (011 FR-063; owner 008-Q3).
- FR-078 and `bhn-6bia`: input reporting through 011 FR-051.
- `bhn-4vsj`: the descriptor shape of 011's B1 (`bhn-py0d`, 011 FR-002).

The finaliser signature doesn't apply: no tool here runs a job.

Fix pass 2 adds one: `bhn-6bia` expects the chain's input validation to refuse an argument other than `{}` to
`project.check_profile` before the body runs (011 FR-067).

## For other specs

For the lead. This pass changed none of these specs' files or beads.

- **Spec 008, `bhn-0jw2`**: change `Common.Quantity.Quantity` to `Common.Quantity.quantity` in the description and
  the acceptance. The name is the `$defs` name that `record/common` already publishes (005 plan M15), and two
  spellings name one model (check T4).
- **Spec 16, `bhn-px53`**: add the gate packet and freeze cases of 005 plan M18. A `verified` hash counts. An
  `absent` state doesn't count. A `failed` state doesn't count, and `decision.manifest_integrity` blocks. A legacy
  decision with no hash stays valid and doesn't count as verified (005 FR-079; check S1/T7).
- **Spec 36, `bhn-b4an`**: add the same four cases for release (005 FR-079, plan M18; check S1/T7).
- **Spec 010, `bhn-5by1`**: add a named negative test for each of these checks. A lock is not a regular file. Lock
  bytes differ from `lock.sha256`, the `EnvironmentLock` of 005 B7, which is not a wheel hash. A package lacks a hash
  pin, or an external include pulls it in. An install step runs through a shell. Its lock-path
  containment case already covers a lock outside the provider root (005 plan M19; check S4/T10).
- **Spec 28, `bhn-ynwu`**: at its tasks step, a negative test that refuses an addon checked out at a commit other
  than `addons[].commit` (005 plan M19; check S4/T10).
- **Spec 38, `bhn-iutx`**: own the generated TypeScript `x-dimension` keyword, tested on 005's prior-valid fixture,
  a thickness of `{value: 2, units: "N"}`, so that Ajv agrees with the Python validator (005 FR-086; check C1).

## Owner questions

From the analyze check's owner calls. Each changes what a user sees. Each has a recommendation, and the spec is
written to it.

1. **Wrong-dimension units (D2).** A record that validated with a unit of the wrong dimension now gets an error from
   the Python validator, while the TypeScript validators accept it until spec 38. *Recommend: accept.* The value was
   already wrong, and no release tag exists.
2. **Bought-part outcomes (D3, D13).** A bought part whose named STEP artifact is missing or changed doesn't
   pass, even with an envelope and a source. A STEP named only by url and sha256 passes. *Recommend: accept.*
3. **Selection and comparison outcomes (D4, D5).** In a tier, the later calibration wins, and a same-day tie reads
   UNKNOWN. A comparison can read `overlap`, and an overflow reads UNKNOWN. *Recommend: accept.*
4. **Notes and trade-offs (D7, D14).** Annotation notes are add-only. A support trade-off approves one contact
   region, and two regions on one face need two. *Recommend: both.* Per region, a support region added later to an accepted face needs
   its own reason. The wording of `bhn-mntz.2`, "a recorded trade-off names it", fits either scope.
5. **New refusals and warnings (D8 to D10, D15, D16).** Users can now see `record.busy`, `record.transaction_recovered`,
   `record.transaction_unrecoverable`, `record.transaction_open`, `record.read_inconsistent`, `record.work_limit`
   and `record.path_refused`. They can also see userinfo refused in the new URL fields, `record.url_credentials` on
   existing ones (removed in security cut S19), and a string answer refused at its pointer. *Recommend: accept.* The storage layout under
   `.benchhand/` isn't a user question.
6. **Legacy approvals without a hash (FR-079, plan M18).** A decision with no `manifest_sha256` stays valid, but it
   isn't verified evidence. Can it still satisfy a freeze or release policy? *Recommend: yes, during a migration
   window, with a warning that names the decision.* The spec leaves that policy to specs 16 and 36, and the handoff
   notes on `bhn-px53` and `bhn-b4an` would gain the window and the warning.
7. **Warning-only profile checks (FR-077, FR-087).** Should `project.check_profile` return `ok` with the verdict
   `pass` when its findings are warnings only, such as `profile.storage_superseded` for a legacy storage boolean?
   *Recommend: pass, with the warnings listed.* FR-077 already gives `fail` only for an error.

## Task graph

- **Live state**: 37 open tasks under `bhn-mol-t0l`, and one closed (`bhn-8kwl`, folded into `bhn-6g32`). The graph has 153
  dependency edges (122 `blocks`, 31 `related`), counting parent-child links separately. Fix pass 2 added one:
  `bhn-bohp` relates to spec 009's `bhn-li5a`.
- **Added**: `bhn-6bia`, `bhn-7d42`, `bhn-r92c`, `bhn-bohp`, `bhn-4lt5`, `bhn-div5`, `bhn-t442` and `bhn-1hl5`.
- **Repurposed**: `bhn-qmve` is now the whole-change check.
- **Split**: `bhn-t65f` into it and `bhn-div5`; `bhn-jgir` into it and `bhn-t442`; `bhn-4vsj` into it and `bhn-6bia`.
- **Cycle check**: `bd dep cycles` after each batch reported no cycles.
- **Graph file check**: `tasks.graph.json` was regenerated from `bd list --parent bhn-mol-t0l --all --json`, using
  open tasks only, with keys kept from the original file and new keys `T031` to `T038`.
  - Each `(from, to, type)` edge, mapped back to ids, was diffed against the live dependencies: 152 against 152, and
    equal.
  - A sorted hash of every node's title, description and acceptance was compared with the live beads: equal.
  - Each task's description, acceptance and notes were compared with the text pushed: no difference.
  - One related edge is held on spec 008's bead, not ours: `bhn-0jw2` to `bhn-6g32`. It is not in this spec's file.
  - The check was repeated at the end of this pass, after the last bead edits (`bhn-gi0j`, `bhn-okxu`), by matching
    each node to its bead by title: 37 nodes against 37 open beads; description, acceptance, notes, labels,
    metadata and priority equal; 152 edges against 152. `bhn-0hfs`'s acceptance had gained a sentence from spec
    006's task review (T1, the resolver identity test), and the file now carries it.
  - Fix pass 2 changed the text of 13 beads: `bhn-uoc5`, `bhn-1hl5`, `bhn-4lt5`, `bhn-okxu`, `bhn-bohp`, `bhn-4vsj`,
    `bhn-6bia`, `bhn-t442`, `bhn-vpfa`, `bhn-a6pc`, `bhn-lmoa`, `bhn-gi0j` and `bhn-xwfx`. It also added one edge and
    one metadata key, `external_dependency` on `bhn-bohp`. The file was patched from `bd show` of each open bead,
    matched by title. A second run found no field difference across the 37 nodes, and 153 edges against 153, with
    nothing only in one of them. `bd dep cycles` reported no cycles.
  - Fix pass 3 changed `bhn-uoc5` only: its description, acceptance and notes. The file was patched the same way,
    and the re-run again found no field difference and 153 edges against 153.

## Owner decisions

Recorded from the Plannotator Inbox reply `msg_01M8JM09P9ZTKBQ7B5S5PGW0FB`, 2026-11-28. The owner approved this spec for implementation.

- Q1 wrong-dimension units fail in Python now: yes.
- Q2 a bought part whose STEP is missing or changed stops passing: yes.
- Q3 calibration and comparison outcomes: kept.
- Q4 add-only notes and per-contact-region trade-offs: both.
- Q5 the new refusals and warnings (FR-080 to FR-087) are shown: yes.
- Q6 legacy approvals without a file hash: yes, during a migration window, with a warning.
- Q7 `project.check_profile` passes with warnings listed: yes.
- Approval: approved for implementation.
