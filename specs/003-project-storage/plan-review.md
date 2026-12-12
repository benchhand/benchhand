<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Plan-level review: Project storage (checklist, critique and security)

_Dated record of an earlier review. [ADR-0026](../../docs/adr/0026-threat-model.md) and the S2 spec cut supersede any lease, fence, pin, no-follow, private-mode (0600, 0700, umask), redaction or URL-userinfo-warning mechanism named below, and the spec, research and data model govern. The text stays as history._

### Requirements checklists

| Checklist | Pass | Fail |
|---|---:|---:|
| API and contract | 5 | 3 |
| Security | 3 | 9 |
| Storage lifecycle | 5 | 5 |
| **Total** | **13** | **17** |

- **API and contract passes:** descriptor completeness (FR-050). Shared middleware ownership (FR-051-053). Refusal shape and findings order (FR-052). Staged build identity and canonical digest (FR-015, FR-054). Legacy manifest compatibility (FR-005, FR-007, FR-013). Failures: C3, C6, C7.
- **Security passes:** byte hashing rather than file metadata (FR-009); no credit for scratch and no pass for absent bytes (FR-011, FR-012, FR-037); decisions never use audit (FR-044, FR-053). Failures: S1-S9.
- **Storage lifecycle passes:** zone and legacy boundaries (FR-001-005). Consistent junk rules (FR-017-018). No-freeze baseline (FR-021). Disposable database and recovery (FR-039-043). Changed-record refusal and rebuild action (FR-019). Failures: C1, C2, C4, C5, C8.

### Findings

Paths below are relative to `specs/003-project-storage/`. Security findings concern the proposed design, not confirmed vulnerabilities.

| ID | Severity | Evidence | Finding | Fix |
|---|---|---|---|---|
| C1 | High | `research.md:121`, `spec.md:397` | The version, label claim, and carried checks publish separately, contradicting the promised failure behavior. An interruption can expose a version without its claim or checks. | Define the commit point, when readers may use the version, and recovery or retry after interruption at each publish boundary. |
| C2 | High | `spec.md:353`, `spec.md:424`, `research.md:215` | A seal snapshots the whole authored record, but default clone rules can omit model source and supplied files. Checkout text conversion can also invalidate byte hashes. | Separate required authored snapshot members from optional generated binaries. Align managed rules and clone criteria, including byte-preserving checkout. |
| S1 | High | `spec.md:331`, `data-model.md:47`, `research.md:127` | The no-symlink rule covers only the way to a bundle. It leaves member paths, snapshot reads and concurrent path replacement during writes and cleanup open. CWE-22, CWE-59, CWE-367. | Define allowed roots, relative paths, and regular-file rules. Require root-relative operations that cannot follow substituted paths, including for legacy reads. |
| S2 | High | `spec.md:383`, `spec.md:392`, `research.md:130` | The plan does not expressly rehash staged outputs as sealed or establish which writers may produce evidence. Matching hashes alone do not establish the producer. CWE-345, CWE-367. | Hash the bytes being published, bind staged checks to trusted writers and verified inputs through restart, and deny credit when trust cannot be established. Do not use audit as the trust source. |
| S3 | High | `spec.md:447`, `research.md:74` | Collection can race a writer before its first durable reference, or miss a copy-based reference created after scanning. CWE-362, CWE-367. | Protect objects from `put` through durable publication, including copy fallback and operation without SQLite. Add a collector-versus-publisher race case. |
| C3 | Medium | `data-model.md:67`, `data-model.md:120` | `version.parts` promises outputs per part, but the manifests do not associate outputs with parts. | Specify the persisted association or a deterministic rule, including legacy versions and assembly-wide outputs. |
| C4 | Medium | `research.md:125`, `data-model.md:71`, `spec.md:401` | Completion timestamps can tie; build selection and the cutoff for late check results are inconsistent or unspecified. | Define a total order and explicit selection and carry-forward cutoffs. Apply the same order to cleanup and specify what late writers receive. |
| C5 | Medium | `plan.md:268`, `quickstart.md:184` | The Phase 2 gate requires the setup operation that records the main line, but only the Phase 3 CLI is named. | Name the Phase 2 library entry point and use it in the gate run; keep the CLI in Phase 3. |
| C6 | Medium | `plan.md:271`, `data-model.md:136`, 011 FR-011-012 | The descriptor may land before its declared input key. The `sync-or-job` choice lacks a pre-work rule. | Deliver the final descriptor with its typed key and define the pre-work choice using 011's threshold and 004's replay rules. |
| C7 | Medium | `data-model.md:55`, `data-model.md:87`, `research.md:151` | The plan does not explicitly give claims, carried results, tool payloads, and approvals the same version manifest byte domain. | Define one raw `manifest.json` digest for those bindings, distinct from the canonical staged build digest. Apply settled ledger item 005-M4. |
| C8 | Medium | `plan.md:263`, `plan.md:351`, `quickstart.md:153` | Settled storage decisions are still marked open or missing from their planned interfaces; deprecated migration is still in the quickstart. | Apply the 003 ledger without reopening it: remove migrate work, name the early audit path and table/unavailable interfaces, and update the staging, digest, and stage-check references. |
| S4 | Medium | `spec.md:401`, `research.md:78`, `research.md:244` | Retained staging and unbounded scans can exhaust resources; disk-full and cancellation behavior are unspecified. CWE-400, CWE-703. | Set parsing and scan budgets and require named, safe refusals under pressure without deleting live or cited artifacts. |
| S5 | Medium | `spec.md:468`, `spec.md:479`, `data-model.md:168` | State markers hold absolute paths, and 011 audit rules do not cover job logs or storage findings. CWE-117, CWE-532, CWE-732. | Require private storage permissions, redacted host paths, escaped control characters, and exclusion of credential-bearing values. Leave audit rules with 011. |
| S6 | Medium | `research.md:223`, `spec.md:334` | Recognizing an LFS pointer by its opening text can classify incorrect bytes as merely absent. CWE-345. | Require a valid pointer whose object ID matches the manifest hash; report malformed or mismatched pointers as integrity findings. |
| S7 | Medium | `research.md:171`, `spec.md:408` | Following a worktree `gitdir` crosses a path boundary without a defined read scope or fail-closed behavior. CWE-73. | Restrict and bound metadata reads; distinguish malformed or unreadable repositories from non-git projects. Retain the no-subprocess design. |
| S8 | Medium | `research.md:271`, `spec.md:492` | A prior holder can resume after lease takeover, including renewing or clearing the replacement lease. CWE-362. | Tie renew and release to one acquisition, define when a stale holder must stop, and keep correctness independent of leases and SQLite. |
| S9 | Medium | `spec.md:325`, `research.md:35` | POSIX rename can replace an existing empty target, which the plan's non-empty target argument does not cover. CWE-367, CWE-703. | Require race-safe refusal for empty or invalid existing targets and document recovery. |

**Validation:** Draft prose passed `slopvac lint` with repository configuration, with zero errors; draft `typos` also passed. Repository `mise x -- typos`, `mise x -- reuse lint`, and `git diff --check` passed on the unchanged worktree. `just check` was not run per the brief.

**Next step:** Persist the review in an authorized session, add its commit to the bead notes, and leave the task-level passes pending the tasks step.
