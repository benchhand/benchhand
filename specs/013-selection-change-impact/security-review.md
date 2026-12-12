<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

<!-- slopvac-disable -->
---
document_type: security-review
review_type: plan
assessment_date: 2026-12-10
codebase_analyzed: benchhand-next
total_files_analyzed: 13
total_findings: 6
overall_risk: HIGH
critical_count: 0
high_count: 4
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
  cvss_score: "CVSS v3.1 base score (0.0-10.0). 9.0+=Critical, 7.0+=High, 4.0+=Medium, 0.1+=Low."
  security_task: "Security task ID for backlog tracking and remediation follow-up (TASK-SEC-NNN). Supports legacy spec_kit_task as alias."
---
<!-- slopvac-enable -->

# Plan resilience review: Selection, change impact and re-checks

**Verdict: Proceed with updates.** Resolve four P1 findings before implementation. A stamp must assess and name one Git snapshot, and verify must not pass by using a raised threshold or by dropping work that exceeds a cap.

## Artifacts and boundaries

Reviewed `spec.md`, `plan.md`, `data-model.md`, `research.md`, `quickstart.md`, the four checklists, `AGENTS.md`, the constitution, ADR-0024 and ADR-0026, and 22 task and swap beads. Reviewed the existing Git and evidence readers as integration context. Flash-Mem and Architecture Guard were unavailable; the ADRs and the prior review recorded in `plan.md:367-372` supplied the decision history.

Per ADR-0026, this review covers crashes, bad inputs and ordinary concurrent edits. The project lock serializes benchhand writers, not an editor or `git add`. The record, Git index, HEAD and local stamp are separate state. The stamp detects a stale local check. No attacker-only findings or vulnerability scores are assigned.

## Design gaps and missing controls

### SEC-001 (P1): A check can mix two snapshots of the same tree

FR-035 names the index and HEAD as sources, but research R11 and `bhn-92fko` propose separate file reads against those moving names. An ordinary `git add` or branch change between listing and reading can combine the decision, profile and manifest from different versions. The project lock in FR-045 does not cover those Git operations. The mixed result can approve a state that never existed. Snapshot consistency remains open after the prior review.

**Fix:** Resolve HEAD to one commit and capture one index snapshot before consuming any blobs. Read the path list and every relevant input from that snapshot; refuse when capture cannot give a coherent view. Test staging a change or moving HEAD between the read steps with real Git.

### SEC-002 (P1): The evidence packet may assess different bytes

FR-033 refuses a packet from another record or stage, but `plan.md:257-264` and `bhn-0to62` do not say how the evidence assessor gets the staged inputs or proves it used the same snapshot as the manifest. The existing evidence reader can read current working-tree geometry (`record/evidence/reader.py:529`). A passing packet from that view can accompany a digest of staged bytes with the same record and stage identifiers. This remains open after FR-047 added the staged decision check.

**Fix:** Assess the pinned staged inputs, or require the packet to name the same snapshot and matching assessment inputs before any stamp is published. Define “due unknown” and “partial changed-only” against spec 007's actual result fields (`checklists/rules.md:87-88`). Test a passing working-tree edit that is not staged and a packet from an earlier snapshot at the same stage; neither can authorize the staged record.

### SEC-003 (P1): An entry cap leaves byte consumption unbounded

FR-048 bounds the manifest's entry count, but says neither what happens at the limit nor how much Git output can be read beforehand (`checklists/data.md:73-75`). The pattern cited by research R11 has an argv subprocess and timeout, but buffers output (`record/evidence/path_judge.py:60-65`). An ordinary oversized design file can exhaust memory before schema validation; many subprocesses can also multiply a per-call timeout. A manifest cut at the cap would let unlisted inputs change undetected. The prior review added the count limit only.

**Fix:** Set fixed path-count, byte and elapsed-time limits at the Git read boundary; preserve the bounded lock wait from ADR-0026. Stop reading and reap the child on overflow or timeout, and return one named refusal without a partial manifest or replacement stamp. Test a large blob, a count overflow, and a timed-out read. Truncate only the stale diagnostic after comparison, as FR-052 requires.

### SEC-004 (P1): Verify can take its exemption from the threshold being checked

Under FR-034, `recheck_from` determines when verify requires a stamp. FR-036 forbids moving it later. Neither requirement defines the prior threshold used to enforce that rule (`checklists/rules.md:91-93`, `bhn-ribeo`). If a normal edit moves it later and verify uses only the edited value, an unstamped stage can be reported as `not_required`. This is an open checklist gap.

**Fix:** Define the prior approved threshold for each mode, including first-commit and missing-baseline cases. Check attempted raises before deciding that no stamp is needed. Test a raise that would exempt the staged change, a valid lowering and an unavailable baseline.

### SEC-005 (P2): The plan still exposes work caps as settings

FR-041 and FR-048 send every bound to the limit registry; `data-model.md:57-58` and `bhn-qoj4n` still add an `ImpactSettings` table. Research R13 acknowledges ADR-0026 but keeps the earlier settings design. ADR-0026 decisions 3 and 6.8 replaced user-tunable work caps with fixed limits. The prior amendment has not reached these tasks.

**Fix:** Cut the settings-backed work caps in FR-041 and FR-048 and the corresponding `ImpactSettings` work. Keep fixed read caps and name any presentation-only limits separately. Update FR-052 to refer to the chosen display limit without making the manifest partial.

### SEC-006 (P2): A committed verdict can depend on unrelated working-tree edits

FR-034 rejects a stray untracked file, while FR-035 judges HEAD in committed mode. Research R11 calls for `git ls-files` for stray files without defining which modes consult the working tree or which record paths count (`checklists/data.md:67-69`). An ordinary new design draft can change the verdict on an unchanged commit. The earlier same-tree ruling does not resolve this exception.

**Fix:** Specify the record path scope shared by manifest creation and verification. Limit the untracked-file check to the staged workflow, or explicitly define it as a separate working-tree finding, not a claim about HEAD. Test both modes with a new untracked record file and an unchanged committed tree.

## Controls to keep

- Validate typed records and return a named refusal on malformed input (FR-014, FR-031, FR-037). Keep selection and impact read-only (FR-006, FR-030).
- Validate selection confirmation under the project lock and publish the decision and selection write in one record transaction (FR-049 to FR-051).
- Keep the stamp outside `design/` and use the existing atomic state-write helper with the durability steps in ADR-0026 decision 2 (FR-045). Keep changed-path diagnostics sorted and bounded (FR-052).
- Keep the transition binding and manifest digest (FR-032, FR-047, FR-048). They catch ordinary edits and avoid the prototype's midnight failure, so they are not tamper-proofing cut candidates. No plan requirement to prove local file or Git integrity was found.
