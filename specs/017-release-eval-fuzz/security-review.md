<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

<!-- slopvac-disable -->
---
document_type: security-review
review_type: plan
assessment_date: 2026-12-12
codebase_analyzed: benchhand-next
total_files_analyzed: 8
total_findings: 9
overall_risk: HIGH
critical_count: 0
high_count: 7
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

# Plan resilience review: Release eval and fuzzing

**Verdict: Proceed with updates.** Resolve the seven P1 findings in the existing harness, agent and CI tasks before implementation. Keep credentials in the process that needs them, keep destructive operations on disposable copies, and make a cap stop the work rather than just change the verdict. Remove per-wheel attestation from the harness; keep the download checksum and version checks.

## Artifacts and boundaries

Reviewed `spec.md`, `plan.md`, `tasks.graph.json`, the four spec 017 checklists and `docs/adr/0026-threat-model.md`. Spec 013's review supplied the format only. Flash-Mem and Architecture Guard were not consulted under the read-only scope. No code, workflow files or runtime results were inspected; these are plan findings, not confirmed leaks or failures.

The owner's 2026-12-06 cut and ADR-0026 decisions 1 to 4 govern this review: ordinary mistakes, crashes, malformed inputs and concurrent edits. The trust boundaries are the local credentialed host, its MCP and CAD children, disposable projects, retained and published evidence, and CI jobs. No special permissions, sandbox-escape testing, tamper proofs or vulnerability scores are required.

## Design gaps and missing controls

### SEC-001 (P1): Model credentials have no defined boundary at child launch or log capture

FR-005 and FR-023 require retained transcripts. B7 starts the whole agent step under `fnox exec` (`plan.md:348-350`, `tasks.graph.json:212-213`), but does not say which processes receive model credentials or what the harness may save from host stdout and stderr. The fake-key redaction test checks only the kept file. Live diagnostics and the report and findings copied to the round branch (`plan.md:368-374`) stay unchecked. `checklists/agents.md:82-84` marks this covered from the stated intent alone, with no data flow behind it.

**Fix:** Pass each host only its required credentials and launch the MCP server with an explicit non-secret environment. Save the ordered evidence from named fields, not raw host logs or session dumps; omit unknown or free-form diagnostic fields from retained or published artifacts. If a host cannot provide usable evidence that way, block that run. Test with a dummy credential across child launch, stdout/stderr, scratch evidence and publication. Do not add a generic secret scanner or masker.

### SEC-002 (P1): A pre-cut tool listing does not constrain each agent launch

FR-022 requires only benchhand tools. B7 checks one headless listing before the cut (`plan.md:249-256`, `tasks.graph.json:212-213`), but gives no refusal rule for a host that cannot enforce that configuration on a later launch or resume. A normal change to host settings can enable a shell tool or project hook; a tool listing leaves the hook state unchecked. `checklists/agents.md:50-52` marks the preflight covered, but the launch boundary remains open.

**Fix:** Apply the existing host's explicit benchhand-only configuration on every launch and resume, with built-in file and shell tools and inherited project hooks disabled. Block the host's runs if that configuration cannot be enforced. Treat host output as data: parse the expected events, send only the matching scripted reply, and build launch and resume commands as fixed argv without evaluating host text.

### SEC-003 (P1): A copied path can still point at the source checkout or record

FR-005 requires disposable copies, but R8 to R10 give F6 to F8 direct filesystem and Git operations without specifying how their destinations stay in the copy (`spec.md:356-359`, `plan.md:225-237`, `tasks.graph.json:124,146`). A copied symlink can send a truncate or chmod back to a real record. A copied Git worktree's `.git` pointer can send Git changes back to the source repository. The O7 sentinel checks selected probes after a call, which leaves these harness setup mistakes uncaught.

**Fix:** Resolve the harness's own mutation and cleanup destinations against the freshly created scratch root and refuse escapes before acting. Give F7 disposable Git metadata, clear inherited Git directory/worktree overrides, and stop upward repository discovery for its no-repository case. Keep F5's intentional outside-project targets in the scratch sentinel. Test that a fixture link back to its source is refused before the source changes.

### SEC-004 (P1): A deadline can leave CAD or host processes running

R15 kills and restarts the immediate server or debug worker. R11 gives F9 its own group cleanup, but B8's global deadline assigns `unrun` without requiring cleanup of the expired step (`plan.md:238-248,267-271,376-377`, `tasks.graph.json:234`). A timed-out server or agent can leave a CAD child running. F9's planned kills also need to stay tied to processes started by the current cycle.

**Fix:** Use the existing runner's child cleanup on success, timeout, cap breach and interruption: stop and reap the groups it launched, including a separately started job group, before restarting or deleting scratch. F9 must signal only the service and job child recorded for that cycle and check for the orphan before cleanup. If cleanup fails, stop the lane and report it instead of spawning a replacement.

### SEC-005 (P1): The Mac memory cap misses work outside the immediate child

FR-028 freezes fuzz target caps, and R15 samples **the child** on macOS (`spec.md:447-454,479-480`, `plan.md:192-200,267-271`). That can miss memory in the generator or shrinker and in CAD descendants. Simple cases, journeys and agent runs have no frozen memory cap at all, as `checklists/harness.md:67-69` already notes.

**Fix:** Give non-fuzz suites a fixed default cap and have the existing outer runner sample aggregate RSS for the active suite worker and its launched descendants on the Mac. Keep one case active at a time outside tests that intentionally exercise concurrency. On breach, clean up and leave the budget or case incomplete; do not count unobserved work as passed. Sampling is a practical guard, not a guarantee against brief spikes.

### SEC-006 (P1): A failing round can fill scratch before its time limit

FR-028 limits examples, time and memory, but not retained bytes. R1 records failing examples and shrinks them after the cell, while B8 keeps per-case output, transcripts, JUnit and reproducers (`spec.md:447-454`, `plan.md:47-51,192-200,363-374`). A repeated failure or verbose child can fill the owner's disk well before the deadline.

**Fix:** Bound bytes while reading child output and set a fixed total scratch byte limit, including retained examples and logs. Keep the failure code and bounded evidence. Stop the affected step at the limit and report `incomplete` if a required check cannot be observed. Test with a noisy fixture and a small byte limit.

### SEC-007 (P1): Nightly and candidate smoke do not specify a no-secrets job boundary

B8 runs the corpus and tests candidate code in scheduled CI and in the release workflow's smoke job (`plan.md:401-407,473`, `tasks.graph.json:234`). The agent marker stays out of those jobs, but there is no requirement to keep model, provider or release credentials out of those jobs. A bad input or failure diagnostic can expose credentials if the job passes them through or leaves checkout credentials available.

**Fix:** Keep the existing nightly and smoke jobs unprivileged: no model, provider or release secrets, only read access where needed, and no persisted checkout credentials in the test tree. Keep publishing credentials in the publish job. Select only the stated suites and upload only the intended test artifacts. Check those conditions in B8's workflow review; no new workflow is needed.

### SEC-008 (P2): Automatic corpus writes blur the scratch and repository boundary

FR-005 retains reproducers in scratch and FR-039 commits a regression with its fix. FR-030 and T003 and T004 also direct the harness to save new reproducers under `tests/fuzz/corpus/`, the path it replays in checkout-based PR runs (`spec.md:356-359,460-461,523-524`, `tasks.graph.json:58-59,80-81`). The plan does not distinguish a newly discovered input from a reviewed corpus entry when choosing where to write.

**Fix:** Make the committed corpus read-only during every run. Stage new reproducers under the active scratch root and promote only a reviewed fixture with the fix. Test that a failing replay or discovery does not create or overwrite a file in the checked-out corpus.

### SEC-009 (P2): Per-wheel attestation is outside the owner's resilience cut

FR-001, US2 scenario 1, round step 2 and T003 require attestation on every wheel (`spec.md:135-136,342-345`, `plan.md:353-354`, `tasks.graph.json:58`). `checklists/harness.md:21-25` already flags the contradiction with the spec's out-of-scope statement and ADR-0026. The requirement can block a round even when the intended candidate downloaded correctly and runs.

**Fix:** Remove the attestation prerequisite from those four places and the harness dependency list (`plan.md:44`). Keep the exact tag, fresh install, checksum comparison and version check. Refuse on a missing or mismatched checksum or the wrong version. Leave the existing release pipeline's provenance policy alone.

## Controls to keep

- Keep disposable project copies and the sibling sentinel for the explicit F5 path probes. Stop on a sentinel write; do not add tracing or treat the probe as proof about every filesystem access (`spec.md:327-330,490-493`, `plan.md:272-276`).
- Keep external call deadlines, the fixed dry-run budgets and the rule that an unobserved oracle cannot count toward coverage. Keep F9's orphan check before cleanup so the harness cannot hide a product failure (`spec.md:447-454,467-470,474-480`, `plan.md:238-248`).
- Keep the model suite off CI and judge agent runs from tool events and record state, not agent claims. Keep raw evidence out of committed summaries (`spec.md:419-425`, `plan.md:52-55,368-374`).
- Keep the manifest and version checks for ordinary candidate or result mix-ups. They do not require proof that the local tree, Git or supply chain was never modified (`spec.md:342-355`, `plan.md:357-369`).

<!--
| specs/017-release-eval-fuzz/security-review.md | plan | 2026-12-12 | HIGH | C:0 H:7 M:2 L:0 | |
-->
