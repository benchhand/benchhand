<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Plan critique: Selection, change impact and re-checks

**Verdict: Proceed with updates.** Resolve the three P1 findings in analyze before implementation. The plan addresses observed prototype failures without adding an approval engine or another fingerprint model. The selection fact and the impact report need stronger contracts before flow and approvals rely on them.

Reviewed the spec, plan, data model, research, quickstart, four checklists, and 22 implementation and swap beads. The governing principles are the constitution's IV (flow is data), V (results are honest), and VI (the record is the truth).

## Product lens

### C2 (P1): Confirmation can mark an ineligible choice current

FR-008 and FR-009 exclude conditional candidates from a final choice, but FR-049 says only that confirmation refuses an “ineligible” candidate. It does not tie eligibility to the candidate's report status or say how the decision's target is resolved. FR-046 and FR-044 make a successful confirmation clear the currency requirement at `layout_freeze`. A matching report digest alone does not make a candidate eligible.

**Fix:** Require the decision to identify a candidate in the matching decision entry, and require that candidate to be eligible as a final primary in the recomputed report. Test a correct digest with a conditional, eliminated, or wrong-part candidate; each refusal leaves both writes untouched. See `checklists/rules.md:29` and `bhn-u4uad`.

### C4 (P2): The refresh outcome is unclear after a successful advance

US1 scenario 4 gives the advance a finding, but `plan.md:304` runs the refresh after the transition commits. A failed refresh cannot undo the completed advance. US1 scenario 1 also says a new project gets an assessment, whereas research R3 deliberately does not create a missing `selection.yaml` (`checklists/data.md:35-43`).

**Fix:** Specify the returned outcome for a committed advance with a failed refresh, how to retry the refresh without advancing again, and whether the new-project scenario assumes authored candidates. Add flow tests for an absent selection and for a refused refresh after a successful commit.

### C5 (P2): Recorded assessment digests can hide an input change

FR-022 requires “not compared” when either side has no digest, but neither it nor `bhn-wn9bm` says whether a side with a digest supplies its recorded assessment digest or a digest of that side's actual inputs. FR-003 deliberately preserves the old recorded digest when a confirmed choice reopens. Comparing that value with the earlier recorded value can show “unchanged” after an input edit.

**Fix:** Define when a comparison is available and which bytes it compares. Keep assessment currency separate from input change; test two sides with equal recorded digests and different inputs, plus a side without a recorded digest.

## Engineering lens

### C1 (P1): The selection digest omits an input

FR-001 covers every input read by selection, but research R2 and `bhn-rlo1d` list record fields without the occurrence bindings that B2 reads through the inventory (FR-025, `research.md:94-99`). Testing only the enumerated paths proves that the list is hashed, not that it is complete. A changed occurrence-to-part binding can change which requirement or evidence applies while `layout_freeze` still sees `current: true` under FR-044.

**Fix:** Derive the digest scope from the typed selection inputs, including the inputs that determine occurrence resolution and matched evidence where selection reads them. Add a paired test: change only an occurrence binding, show the assessment changes, and show the old assessment is no longer current. Keep the colour and confirmation invariance tests.

### C6 (P2): Standalone tests do not prove that consumers are wired

The build order lets B3 and B6 run against substitutes, and D3 expects the Phase 3 design-decision tool to call B3 (`plan.md:208-214`, `plan.md:346-354`). The review-gate bead `bhn-ygmab` waits for the standalone tasks but not the three swap beads. The swap for spec 001's refresh hook, `bhn-58gb`, is likewise not a blocker of that gate. This makes it possible to run the gate before the SC-001 end-to-end path exists.

**Fix:** Make the closing gate depend on the integration it claims to verify, particularly `bhn-58gb` for SC-001. Assign each remaining swap an explicit Phase 2 or Phase 3 acceptance point. Keep the independent service tests separate from consumer-wiring checks.

### C7 (P2): The descriptors leave two result boundaries open

The contracts table does not name the `recheck.stamp` result payload, and FR-037's “exit 1” does not say how the service returns a refusal in FR-042's envelope (`checklists/api.md:26-38`). A CLI exit is not an MCP result contract.

**Fix:** Name the generated success payload or no-payload result for `recheck.stamp`. Specify the service and tool envelopes for a single refused recheck and map them to exit status only at a CLI boundary. Add contract examples for successful and refused calls.

## Both lenses

### C3 (P1): A truncated change set can look complete to approvals

The affected-items rule reads the change set (FR-027). FR-026 and FR-028 also require complete inputs for the earliest required recheck and affected-parts closure. The data model exposes `truncated`, and `bhn-wn9bm` caps each list, but neither that bead nor B5 specifies that the downstream computations run before truncation or that the approval consumer refuses an incomplete change set (`data-model.md:42-54`, `checklists/rules.md:63`). If the affected item is beyond the cap, its approval can appear unaffected.

**Fix:** Derive the recheck threshold and affected parts from the full change set. Give the approval consumer the complete change set or an explicit incomplete result that it must not treat as unchanged. Reserve truncation for presentation; test an affected item beyond the displayed limit.

## Readiness

| Lens | P0 | P1 | P2 | P3 |
| --- | ---: | ---: | ---: | ---: |
| Product | 0 | 1 | 2 | 0 |
| Engineering | 0 | 1 | 2 | 0 |
| Both | 0 | 1 | 0 | 0 |
| Total | 0 | 3 | 4 | 0 |

Keep the Phase 2 services, the existing approval owner, and Phase 3 tool binding. The oracle ports and record-copy run provide a useful release check. Add the acceptance cases above to catch wrong passes that the prototype ports alone cannot detect. No spec, plan, or task changes were made in this review.
