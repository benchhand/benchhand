---
document_type: security-review
review_type: plan
assessment_date: 2026-12-10
codebase_analyzed: benchhand-next
total_files_analyzed: 9
total_findings: 7
overall_risk: HIGH
critical_count: 0
high_count: 5
medium_count: 2
low_count: 0
informational_count: 0
owasp_categories: []
cwe_ids: []
asvs_requirements: []
mitre_techniques: []
field_summaries:
  document_type: "Always 'security-review'. Allows indexers to skip non-review documents."
  review_type: "Which command generated this document: audit, branch, staged, plan, tasks, followup, or export."
  assessment_date: "ISO 8601 date the review was performed (YYYY-MM-DD)."
  overall_risk: "Highest severity tier with active findings (CRITICAL, HIGH, MEDIUM, LOW, INFORMATIONAL), or NONE when no active findings exist."
  critical_count: "Number of Critical findings (CVSS 9.0-10.0)."
  high_count: "Number of High findings (CVSS 7.0-8.9)."
  medium_count: "Number of Medium findings (CVSS 4.0-6.9)."
  low_count: "Number of Low findings (CVSS 0.1-3.9)."
  informational_count: "Number of Informational findings."
  owasp_categories: "OWASP Top 10 2025 categories (A01-A10) that have at least one finding."
  cwe_ids: "CWE identifiers referenced in this document."
  asvs_requirements: "ASVS v4.0 requirements mapped to findings."
  mitre_techniques: "MITRE ATT&CK techniques applicable to findings."
  finding_id: "Unique finding identifier (SEC-NNN) for cross-referencing and task linkage."
  location: "Artifact or code path and line number supporting the finding (path/to/artifact:line)."
  owasp_category: "OWASP Top 10 2025 category for this finding (AXX:2025-Name)."
  cwe: "Common Weakness Enumeration identifier with short name (CWE-NNN: Name)."
  cvss_score: "CVSS v3.1 base score (0.0-10.0). 9.0+=Critical, 7.0-8.9=High, 4.0-6.9=Medium, 0.1-3.9=Low."
  security_task: "Security task ID for backlog tracking and remediation follow-up (TASK-SEC-NNN). Supports legacy spec_kit_task as alias."
---

<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Security review: Decisions and approvals (plan and tasks)

**Verdict: Resolve the wrong-pass cases at analyze before implementation.** The project lock and record transaction protect the write, but the plan does not say how an approval stays tied to the view the user saw. The item-state rules and the provisional retry also leave room to credit work the engine could not check.

## Artifacts and boundaries

Reviewed the [spec](spec.md), [plan](plan.md), [data model](data-model.md), [research](research.md), [quickstart](quickstart.md), four requirement checklists and the live bead ledger for spec 012. Context came from the project constitution, design plan, upstream flow and rule contracts, and [ADR-0026](../../docs/adr/0026-threat-model.md). Flash-Mem and Architecture Guard were unavailable; this is a direct artifact review, not a source audit or a claim of implemented behavior.

The scope is crashes, bad inputs and ordinary concurrent edits. The boundaries are the transition request, evidence and record reads, the gate view the user sees, and publication of the decision with its effects. P0 to P3 are the owner's severity tiers; the header maps them to Critical through Low for indexing. These findings do not have CVSS scores or attack mappings.

## Open design findings

### SEC-001 (P1): The write can bind an approval to a view the user did not see

FR-033 binds the decision to an evidence digest, but FR-032 fills that digest at the decision. FR-061 prohibits confirming a removal the user wasn't shown. Neither `bhn-s500q` nor `bhn-gtik9` says what ties the user's answer to the earlier gate listing. The hash recheck in plan D1 only covers changes between the boundary's own read and write. An ordinary edit between listing and submission can therefore appear in a fresh read and be credited to the old answer. Round 2 fixed the order of freeze checks, not this interval.

Bind the answer to the gate, version, evidence and confirmation set actually shown. Recheck them inside the write boundary. If the view is stale, refuse without saving an approval and return a refreshed view for review. Test an edit after listing but before submission, including a newly removed item and a newly listed migrated approval.

### SEC-002 (P1): A selector or digest mismatch can leave the unconfirmed list falsely clear

FR-028 compares item fingerprints, FR-030 uses CEL to select affected items, and FR-033 says a changed evidence digest stops the advance and marks affected items. None says what decides when these signals disagree, or what the freeze and release consumers see when the digest differs but no item fingerprint does. `bhn-cy7` and `bhn-s500q` repeat the rules without covering either case (`checklists/approvals.md:39`, `:45`). A false or failed selector evaluation must not silently clear a known mismatch.

Specify which signal governs item state and which governs advancement. Preserve an explicit blocker when a digest mismatch has no item attribution, rather than clearing the list or marking unrelated items. Test a selector mismatch, an evaluation error and a digest-only change through the unconfirmed-items service and its consumers.

### SEC-003 (P1): An unreadable item has no valid state or write outcome

`plan.md:96` says an item that cannot be fingerprinted is changed, never approved, but the cited A-4 covers deletion. FR-024 requires a fingerprint for every scoped item; FR-059 requires one for every state but `removed`. With a present item and an unreadable relied-on file, the design cannot represent its stated outcome. `checklists/approvals.md:27` records the same gap.

Define an explicit refusal to write a fresh approval with an incomplete scope, and keep a known unreadable item unconfirmed on read. Do not omit the item or encode it as removed. Specify the finding and how the service reports this case without a fabricated fingerprint. Test recovery once the file reads again.

### SEC-004 (P1): Provisional eligibility is undefined for absent results and stale retries

FR-021 requires all fast checks to be current and passing without identifying the required set. FR-023 says to return an existing decision for the same gate and version without saying whether a stale or withdrawn provisional is still eligible. The repeat case in `bhn-xuc` does not exercise those states. An empty result list or a retry after VOID can be mistaken for a pass.

Use the staged gate's declared check set, not whatever results exist for the version. Define how to distinguish no required checks from missing results. Apply the current-check and active-decision rules before returning a prior provisional as a success. Test missing results, a changed input on retry and a retry after VOID; a genuine repeat still writes nothing.

### SEC-005 (P1): An inactive decision can be counted as a confirmation

FR-046 reads `confirms` on decisions of either kind but does not say which statuses still count. `data-model.md:66` treats any `confirms` entry as enough; `bhn-h9tl1` tests either kind but does not test a withdrawn gate approval or a rejected or superseded design decision. FR-056 requires an approving decision for `removes`, but a historical removal of an item with the same kind and id does not necessarily confirm a later removal after re-approval. Both omissions can incorrectly clear a freeze blocker.

Apply an explicit effective-approval rule to confirmations and tie a confirmed removal to the approval it supersedes. Test that a VOID or rejected decision does not confirm, and that an item re-approved after reintroduction must have its later removal confirmed again.

### SEC-006 (P2): Retitle recovery lacks a cross-document acceptance test

Plan D1 includes the rename, index and linked documents in a single transaction. FR-007, SC-002 and `bhn-pu2` check only the decisions directory; `checklists/data.md:48` also leaves this open. The existing transaction is the right control, but the retitle test only covers successful link rewrites.

Extend the retitle acceptance to cover an interrupted publish and an ordinary edit to a linked note after preparation, using the existing transaction and recovery fixtures. Check that recovery gives matching file names, links and index without overwriting the editor's change, or refuses with the transaction's conflict finding. Do not add a second journal or lock.

### SEC-007 (P2): The migration-trace requirement and update test conflict

FR-053 and plan D5 say every non-migrate write with the trace is refused. `bhn-tac25` instead accepts a write that preserves the trace already on disk. The former rule blocks an ordinary retitle of a migrated decision. The task covers preserving the trace only. Dropping it could silently remove the confirmation requirement.

Align FR-053 with the settled preservation test and define what happens when an update attempts to replace or remove the trace. Test that an ordinary retitle preserves the pending confirmation status. Keep this a store-level consistency rule, with no proof of who wrote the file.

## Controls to keep and cut candidates

- Keep the lock-free renderer and the shared bounded project lock with one record transaction per write (FR-005, plan D1). The existing contention test is the right check for duplicate or skipped decision ids.
- Keep optional stored fields for compatibility, strict new requests, bounded record reads, and the separate empty-scope case (FR-001 to FR-002, FR-057, `plan.md:78`).
- No in-scope FR requires tamper-proofing. FR-045 explicitly permits direct edits. FR-033 and FR-052 bind a decision to the evidence or policy change it concerns; neither needs to prove who edited a file. FR-053 can stay as an ordinary writer validation rule, not a provenance check.

## Follow-up

Analyze owns the design fixes and task coverage. No separate security tasks or external memory entries were created.
