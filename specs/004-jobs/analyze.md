<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Analyze: 004-jobs

_Dated record of an earlier review. [ADR-0026](../../docs/adr/0026-threat-model.md) and the S2 spec cut supersede any redaction, private-mode (0600, 0700, umask) or staged-build-fence mechanism named below (the job fence of FR-014 stands), and the spec, research and data model govern. The text stays as history._

The analyze pass for 2026-11-28. It applies the plan-level critique and security review, the checklists, the task-level review (`task-review.md`), the ledger's 004 section, and spec 011's changes A1 to A5 and A8 (spec 011 plan, "Changes listed for other specs' analyze"). Spec 011 is settled, so its items are fixes here, not `needs-011` items.

Every high and medium finding is fixed. The three low findings sit in one bead, `bhn-mol-zg6.8` (lead ruling 0).

A second fix pass followed the analyze check ([analyze-check.md](analyze-check.md), GPT-6.2-sol, verdict "blocked"). Its findings and their dispositions are in [Fix pass 2](#fix-pass-2-the-analyze-check). The first pass's table below stays as the record; where pass 2 changed a disposition, its row says so.

## Findings

| Source | Sev. | Disposition |
| --- | --- | --- |
| C1 | High | Fixed: spec FR-028; data-model.md row rules and keyed-start diagram; research R2, R5 (`claim_key` apart from the request key); tasks `bhn-7bs9`, `bhn-55v`, `bhn-10c0` (failed replacement launch) |
| C2 | High | Fixed: new FR-050; data-model.md diagram; `bhn-10c0` |
| C3 | High | Fixed: FR-032 (fresh key for a repeatable kind, otherwise the start's recovery action); data-model.md `JobStart`, `JobKinds`, `jobs.result_missing`; `bhn-mol-zg6.4`, `bhn-hnix` |
| C4 | Medium | Fixed: FR-049 (`succeeded`, `failed` and `cancelled` are served; `jobs.not_finalised` for the rest); data-model.md `StartOutcome`; `bhn-rgjg`, `bhn-mol-zg6.3`, `bhn-mol-zg6.4`, spec 24 handoff `bhn-3ca0.1` |
| C5 | Medium | Fixed: FR-007; research R14; `bhn-7bs9`, `bhn-mol-zg6.5` |
| C6 | Medium | Fixed: SC-001, SC-007; `bhn-5qa`, `bhn-mol-zg6.5`, `bhn-55v` |
| C7 | Medium | Fixed: plan B3, B4 waits (011's digest is in its B1, related; the staging text cites spec 003's statement); graph: `bhn-mol-zg6.1` waits on `bhn-sehm`, `bhn-5qa` relates to `bhn-9rut` |
| C8 | Medium | Fixed: FR-046 ownership; FR-049 (spec 011 A4); `bhn-1i5p`, `bhn-3rzy` |
| C9 | Medium | Fixed: FR-033, FR-035, FR-037, FR-038, SC-006; `bhn-mol-zg6.1` |
| C10 | Low | Low bead `bhn-mol-zg6.8` |
| C11 | Low | Low bead `bhn-mol-zg6.8` |
| S1 | High | Fixed: new FR-051 and FR-032, data-model.md (`resultSha256`, `jobs.result_changed`), research R9, tasks `bhn-mol-zg6.3` and `bhn-mol-zg6.4` |
| S2 | High | Fixed: new FR-052; research R8; `bhn-mol-zg6.1` (changed-identity test) |
| S3 | High | Fixed: new FR-053; `bhn-g0wh` (progress, worker output, key policy) |
| S4 | Medium | Fixed: new FR-054; data-model.md `JobKinds`, `jobs.executable_not_approved`; `bhn-hnix` |
| S5 | Medium | Fixed: new FR-055; data-model.md Job settings (defaults and outcomes); `bhn-vtvb` (fields), `bhn-bfou` (admission, writer), `bhn-mol-zg6.6` (storage) |
| S6 | Medium | Fixed: FR-025; data-model.md `jobs.journal_unavailable`; `bhn-55v` |
| T1 | High | Fixed: plan Contracts, three steps 1.1.0, 2.0.0, 3.0.0; FR-043; `bhn-vtvb` is additive, `bhn-5qa` carries the removal |
| T2 | High | Fixed on the 004 side: the graph file is regenerated from the live beads; `bhn-mol-zg6.1` relates to `bhn-l9w` and `bhn-98o` with notes. Cross-spec line for `bhn-98o` under For other specs |
| T3 | High | Fixed: `bhn-f2xh` is the Phase 2 gate and waits on both Phase 2 swaps; new Phase 4 gate `bhn-mol-zg6.7` waits on `bhn-07n7` and `bhn-f2xh` |
| T4 | High | Fixed: data-model.md per-tool input anchors; `bhn-1i5p` |
| T5 | High | Fixed: `bhn-dpom` is the protocol only (FR-057), and `bhn-mol-zg6.3` the reap-time consumer; `bhn-3rzy` tests the descriptor and the completion audit |
| T6 | High | Fixed: `bhn-3ca0.1` under the spec 24 epic, related from `bhn-rgjg` and `bhn-mol-zg6.4` |
| T7 | High | Fixed: `bhn-10c0` names `test_job_start_transaction.py` with overlapping services |
| T8 | Medium | Fixed: `bhn-5qa` (row fields, digest equality), `bhn-55v` (reason names the key, replay across services) |
| T9 | Medium | Fixed: `bhn-55v` waits on `bhn-f2f5` and holds the keyed re-run; `bhn-sehm` writes the signature, so `bhn-dpom` doesn't touch `jobs.md`; `bhn-3hdo` waits on `bhn-5qa`, relates to `bhn-n5h2` |
| T10 | Medium | Fixed: `bhn-rgjg` (fresh-service status, SC-009 on `job_status`), `bhn-mol-zg6.4` (absent results, both branches) |
| T11 | Medium | Fixed: `bhn-mol-zg6.1` |
| T12 | Medium | Fixed: `bhn-g0wh`, `bhn-hnix`; `bhn-bfou` split into the settings (`bhn-vtvb`), admission and writer (`bhn-bfou`) and storage (`bhn-mol-zg6.6`) |
| T13 | Medium | Fixed: `bhn-rgjg` split (`bhn-mol-zg6.4`); `bhn-5qa` split (`bhn-mol-zg6.5`); `bhn-1i5p` waits on `bhn-vtvb`, not on `bhn-rgjg` |
| T14 | Low | Low bead `bhn-mol-zg6.8` |
| Checklists, 16 fails | (none) | Fixed, each re-marked with its FR (counts below) |
| Ledger 003-M5 | (none) | Fixed: FR-033, FR-038; research R8 |
| Ledger 003-M6 | (none) | Fixed: already in `bhn-vtvb` |
| Ledger 004-M11, M12 | (none) | Fixed: the edge case on old run files; SC-011 |
| Ledger 004-Q1 to Q5 | (none) | Fixed: Q1 in the edge case and plan, Q2 in FR-056, Q3 in FR-054, Q4 in FR-049. FR-020 stands for Q5, which spec 011 applied |
| Ledger 010-M1 | (none) | Fixed: new FR-056; data-model.md `JobWork` |
| Ledger 010-M2 | (none) | Fixed: already in `bhn-vkwi` |
| 011 A1, A2, A3 | (none) | Fixed: new FR-057; data-model.md `FinishedJob`, `ResultFinaliser`; research R10; `bhn-dpom` drops the retired signature |
| 011 A4 | (none) | Fixed: FR-049 |
| 011 A5 | (none) | Fixed: new FR-059; `bhn-mol-zg6.4` |
| 011 A8 | (none) | Fixed: new FR-058; data-model.md bounds; `bhn-mol-zg6.2` (2.0.0, after `bhn-vtvb`; `bhn-ozek` waits on it, a lead-approved exception) |

Counts: 58 fixed (9 C, 6 S, 13 T, 16 CHK, 14 ledger and 011 rows), 3 low in the bead, none deferred, none rejected. The analyze check reopened 11 of them as partial; pass 2 below fixes each.

## Fix pass 2: the analyze check

| Check finding | Sev. | Disposition |
| --- | --- | --- |
| A8 | High | Fixed: this spec owns the budget. FR-058 and data-model.md (Job handle) define `JOB_HANDLE_MAX_BYTES`, 11,264 bytes, in `benchhand_core.jobs.limits`; `bhn-mol-zg6.2` defines it and imports nothing from spec 011, so the build order runs 004 then 011's `bhn-ozek`. The size proof covers `JobHandle` only, as FR-058 and 011 A8 do. The exit range is pinned at both ends (-255, 255 pass; -256, 256 fail), and a `JobWork` that isn't a POSIX process reports 0 or 1. Spec 011 side under [For other specs](#for-other-specs) |
| C1/C2/T7 | High | Fixed in five places. Research R2: `claim_key` is set and cleared, not copied. FR-024: the claim stays where it was, not "free". FR-028 and the keyed-start diagram: clear the old claim, then insert the new row with it, then spawn, update, commit. FR-050: a failed reread gives `jobs.start_undetermined`, the group ended, the job held `failed`, the final write queued as an update only. The finding code is added. `bhn-10c0` tests each branch and the retry after it, and checks the old row's kept result by its file and digest. `bhn-mol-zg6.4` checks through `job_result` that the old job's result is still served. `bhn-7bs9` states the claim rule |
| C3 | High | Fixed: FR-032 and data-model.md: the entry gains `recoveryAction` (`ReRunCall` or null), recorded at start, so a fresh service answers without `JobStart`. `ReRunCall` becomes a contract model. `bhn-vtvb` adds both in 1.1.0, `bhn-5qa` checks the start row holds it, and `bhn-mol-zg6.4` tests the non-repeatable branch with a fresh service |
| S2/T11 | High / Medium | Fixed on the 004 side: FR-052 states the coordination rule shared with spec 003's staging writer, citing spec 003 FR-061, FR-062 and FR-069. The service takes the staged build's fence exclusive without waiting, rechecks the folder and the missing `build.json` under it, and renames the folder to `.removing-<jobId>` while it holds the fence. A busy or unsupported fence keeps the folder. The writer writes `build.json` under the same fence and finds its folder by name after taking it, so the two can't overlap. A leftover `.removing-` folder goes at the next start. Research R8. `bhn-mol-zg6.1` tests the fence and the overlap with a synthetic writer. `bhn-sehm` writes the rule into `docs/contract/jobs.md`. Spec 003's side is under For other specs |
| S3/T12 | High / Medium | Fixed: FR-053 and research R9 define the worker-output boundary. The host creates the raw output file at 0600 and reads it once at reap. It redacts every resolved secret in every string, keys included, and passes only the redacted value. Then it deletes the raw file, and the next start deletes an interrupted job's file. `bhn-g0wh` tests the canary in the raw output, its deletion and the kill path. It now waits on `bhn-mol-zg6.3`, which builds `FinishedJob` at reap |
| T2/C9 | High / Medium | Cross-spec, spec 003's bead: `bhn-98o` should call collection after this spec's removal. Line under For other specs. The 004 side stands: FR-033, FR-037 and `bhn-mol-zg6.1`'s end-to-end criterion |
| C4/C8/T5/T6 | High / Medium | Fixed: the keyed-start diagram splits succeeded replay (`ok`, a `jobs.result` next action) from queued or running (`pending`). Plan B5 and research R10 place spec 011's finaliser in its B3, Phase 2, swapped in by `bhn-3rzy` in process. Spec 24's Phase 3 tool bodies pass `call.job_finaliser()`. `KeepOutput` returns RFC 8785 JSON of `{status, output}`, not an envelope (`bhn-dpom`). `bhn-3rzy` asserts the completion audit entry's job id. It also asserts that lookups, before and after a restart, call the finaliser zero more times |
| C5/C6/C7 | Medium | Fixed: FR-007 separates a durable failure, contention (a lock keeps the journal on) and an admission refusal (the journal untouched). The edge case on a locked database and research R14 agree. SC-007 holds within FR-055's admission limits. Plan B2 names the digest (`bhn-9rut`, related) as the first writer's need, and `bhn-5qa` already relates to it. `bhn-bfou` checks the journal stays available after a refusal and after a busy writer |
| S4/T12 | Medium | Fixed: FR-054 and data-model.md (`JobKinds`, `JobWork`, `jobs.provider_not_approved`): a `JobWork` kind's registration names its approved provider ids, and which providers the host starts stays spec 010's rule. `bhn-hnix` tests both branches and now waits on `bhn-16jl`, which adds the provider id to `JobWork` |
| S5/T12 | Medium | Fixed: FR-055, FR-049, data-model.md Job settings and research R15. The row and age limits apply after each final write too. An oversized worker output fails the job, which is still finalised. An oversized finalised result is durable: `resultSha256` set and `resultPath` null mean `jobs.result_too_large` after a restart. `writer_hold_ms` is a trigger, and the claim is held through the cleanup. Tests: `bhn-mol-zg6.6` (now waits on `bhn-mol-zg6.4`), `bhn-bfou` and `bhn-mol-zg6.4` |
| S6/T8 | Medium | Fixed: `bhn-55v` asserts the restore advice: the same keyed start, whose description names the database path and the reason. It also asserts the `jobs.status` action when this session holds a job with the key, and the keyless start only as a named choice. `bhn-3rzy` compares the journal row's `inputsDigest` with the audit entry's `arguments_sha256` from the same call |
| 011 check: exit range | (none) | Fixed with A8: both endpoints pinned in `bhn-mol-zg6.2`; non-POSIX producers in FR-058 and `bhn-16jl` |
| Checklist sample | (none) | Fixed: A-1 now says this spec declares the descriptors (API CHK002); the other six items follow the fixes above. Each is re-marked with its pass-2 citation |
| Graph: ADR edge | (none) | Fixed: the text below now says the edge `bhn-5qa` → `bhn-eua` is in `tasks.graph.json`, not live-only |
| Owner calls | (none) | Settled by the lead as LD1 and LD2 below. One user-visible effect stays an owner question, Q1 |
| Lead gap: the worker's fence | High | Fixed by the lead's ruling: the worker itself holds the job's fence. FR-011, FR-014, FR-016, FR-050 and the edge case, data-model.md (`JobFence`, the keyed-start diagram), research R3, R5 and R6. Before the spawn, the owner takes `.benchhand/jobs/<jobId>.fence`, never spec 003's staged-build fence (a later lead adjustment: the worker would block its own result admissions, 003 C4), and passes the descriptor to the worker without `O_CLOEXEC`. A transfer (`interrupted`, a claim move, a replacement, a staging removal) needs that fence exclusive, taken without waiting; process identity only shapes what is shown. `bhn-10c0` tests an owner killed between the spawn and the `running` write; `bhn-f2f5` tests the judgement |
| Re-check blocker: FR-050 | High | Fixed by the lead's ruling, spawn only after the commit is confirmed. FR-024, FR-028, FR-050 and FR-055, the edge case, data-model.md (status, settings, finding codes, the keyed-start diagram), research R3 and R5, and plan Complexity Tracking all apply it. A failed or ambiguous commit spawns nothing and answers `jobs.start_undetermined`. A retry spawns a confirmed `queued` row once or starts fresh. A launch failure after the commit writes `jobs.launch_failed`, and `writer_hold_ms` bounds a transaction with no spawn in it. Beads: `bhn-10c0` tests the rolled-back ambiguous commit with an overlapping retry from a second service, and the committed one spawned once on retry; `bhn-7bs9`, `bhn-bfou` and `bhn-5qa` follow the order |
| Lead steer: `.benchhand/flow/` | (none) | Fixed: FR-036 and research R8 cite spec 003 FR-070; `bhn-mol-zg6.1` tests that the cleanup never touches `.benchhand/flow/` |
| Lead steer: 003's log writer and fences | (none) | Fixed: FR-053 and research R9 write job files through spec 003's log writer (its FR-065); FR-052 fences the rename (its FR-069). `bhn-g0wh` relates to `bhn-4upx`, and `bhn-mol-zg6.1` relates to `bhn-4npe` |

Pass 2 counts: 11 check findings fixed (one, T2/C9, on the 004 side with a line for spec 003), 4 review notes fixed, none deferred, none rejected. The check raised no new low finding.

## Checklists

| File | Before (pass / fail) | After |
| --- | --- | --- |
| `api-contract.md` | 5 / 5 | 10 / 0 |
| `job-lifecycle.md` | 5 / 5 | 10 / 0 |
| `security.md` | 2 / 6 | 8 / 0 |
| `requirements.md` | 16 / 0 | 16 / 0 |

Pass 2 changed no count. It re-marked seven items with a pass-2 citation: API CHK002 and CHK007, lifecycle CHK005 and CHK006, security CHK003, CHK004 and CHK007. The check had marked them partial.

## Coverage

| FR | Tasks |
| --- | --- |
| FR-001, FR-002, FR-005, FR-006, FR-031, FR-045 | `bhn-5qa` |
| FR-003, FR-004 | `bhn-7bs9`, `bhn-5qa`, `bhn-10c0` |
| FR-007, FR-008, FR-009 | `bhn-7bs9`, `bhn-mol-zg6.5` |
| FR-010 | `bhn-7bs9`, `bhn-3hdo` |
| FR-011 to FR-018 | `bhn-f2f5` (FR-016, FR-018 also `bhn-7bs9`; FR-017 also `bhn-rgjg`) |
| FR-019, FR-044 | `bhn-vtvb`, `bhn-55v` |
| FR-020 | `bhn-5qa`, `bhn-sehm` |
| FR-021, FR-022, FR-025, FR-027 | `bhn-55v` |
| FR-023, FR-028 | `bhn-7bs9`, `bhn-55v` |
| FR-024, FR-050 | `bhn-10c0`, `bhn-bfou` (the hold trigger) |
| FR-026 | `bhn-vtvb`, `bhn-1i5p` |
| FR-029, FR-030 | `bhn-rgjg`, `bhn-3ca0.1` (Phase 3) |
| FR-032 | `bhn-vtvb` (`recoveryAction`), `bhn-5qa`, `bhn-rgjg`, `bhn-mol-zg6.4` |
| FR-033 to FR-037, FR-052 | `bhn-mol-zg6.1`; FR-052's shared rule also `bhn-sehm` |
| FR-038 | `bhn-sehm`, `bhn-mol-zg6.1` |
| FR-039 to FR-042 | `bhn-kzf4`, `bhn-07n7` (Phase 4) |
| FR-043 | `bhn-vtvb`, `bhn-mol-zg6.2`, `bhn-5qa` |
| FR-046 | `bhn-1i5p`, `bhn-rgjg`, `bhn-3ca0.1` |
| FR-047 | `bhn-rgjg`, `bhn-hinx` |
| FR-048 | `bhn-hnix` |
| FR-054 | `bhn-hnix`, `bhn-16jl` (the provider id) |
| FR-049 | `bhn-mol-zg6.4`, `bhn-3rzy`, `bhn-mol-zg6.6` (the oversized result) |
| FR-051 | `bhn-mol-zg6.3`, `bhn-mol-zg6.4` |
| FR-053 | `bhn-g0wh` |
| FR-055 | `bhn-vtvb`, `bhn-bfou`, `bhn-mol-zg6.6`, `bhn-mol-zg6.4` |
| FR-056 | `bhn-16jl`, `bhn-vkwi` |
| FR-057 | `bhn-dpom`, `bhn-mol-zg6.3`, `bhn-3rzy` |
| FR-058 | `bhn-mol-zg6.2`, `bhn-16jl` (exit status of non-POSIX work) |
| FR-059 | `bhn-mol-zg6.4` |

Every SC has a task:

| SC | Tasks |
| --- | --- |
| SC-001, SC-010 | `bhn-5qa` |
| SC-002, SC-003 | `bhn-55v` |
| SC-004, SC-005 | `bhn-f2f5` |
| SC-006 | `bhn-mol-zg6.1` |
| SC-007 | `bhn-mol-zg6.5`, `bhn-55v` |
| SC-008 | `bhn-kzf4` |
| SC-009 | `bhn-rgjg` |
| SC-011 | `bhn-hnix`, `bhn-mol-zg6.4` |

## The graph

- Review gates: `bhn-f2xh` (Phase 2) waits on all 26 Phase 2 tasks, the swaps `bhn-3hdo` and `bhn-3rzy` and the low bead included. `bhn-mol-zg6.7` (Phase 4) waits on `bhn-07n7` and `bhn-f2xh`.
- Cross-spec `blocks` edges: only `bhn-zjg6` → `bhn-dpom` and `bhn-ozek` → `bhn-mol-zg6.2`, both lead-approved exceptions. With pass 2, `bhn-mol-zg6.2` no longer reads anything from `bhn-ozek`, so the edge runs one way in the build order too. The edge `bhn-5qa` → `bhn-eua` (a closed ADR bead) is live and in `tasks.graph.json`; its removal is T14 in the low bead.
- Pass 2 added three `blocks` edges, each a dependency the new criteria create: `bhn-g0wh` → `bhn-mol-zg6.3` (the redacted output reaches `FinishedJob` at reap), `bhn-hnix` → `bhn-16jl` (the provider id on `JobWork`), `bhn-mol-zg6.6` → `bhn-mol-zg6.4` (the durable oversize answer is `job_result`'s).
- The lead's steer added two `related` edges to spec 003, each with an `external_dependency` note: `bhn-mol-zg6.1` to the fences task `bhn-4npe` (FR-069), and `bhn-g0wh` to the log writer task `bhn-4upx` (FR-065).
- `bd dep cycles`: none.
- `tasks.graph.json` is regenerated from the live beads, not hand-edited. Its nodes are `bd list --parent bhn-mol-zg6 --all --json` (29). Its edges are each node's non-parent dependencies plus every inbound edge from `bd dep list <id> --direction up` (118, one of them the inbound related edge `bhn-kr3j` → `bhn-1i5p` that spec 008 added). Nodes use the live id as their key.

## needs-011

- `bhn-3rzy` expects the completion audit entry to carry the job id from `FinishedJob.job_id` (the audit job id of spec 011's second pass).
- `bhn-3rzy` compares the journal's `inputsDigest` with the same call's audit `arguments_sha256`. That holds only while spec 011 leaves the descriptor's key field out of the digest (lead decision 004-Q5).
- The `JOB_HANDLE_MAX_BYTES` item of pass 1 is gone: this spec now defines the constant (A8), and spec 011's side is a line below.

## For other specs

- **Spec 003, FR-063**: add `.benchhand/jobs/` to FR-063's roots, owned by 004.
- **Spec 010, provider-request work `bhn-cy83`** (FR-014 here): a `JobWork` that isn't a spawned process must keep the job's fence held for as long as its request can still run, so the fence's release means the work has ended.
- **Spec 011, T025 `bhn-ozek`**: import `JOB_HANDLE_MAX_BYTES` from `benchhand_core.jobs.limits`, defined by this spec's `bhn-mol-zg6.2` at 11,264 bytes, and don't define it in spec 011. Its "estimate of 11 KiB" becomes this spec's value. The existing `blocks` edge on `bhn-mol-zg6.2` stays, and now matches the build order: 004 publishes the budget first, so no task waits on the other both ways (A8). Its largest-handle generator can reuse the rule of `tests/test_contracts_job_handle_bounds.py`. The exit range is -255 to 255, both ends included.
- **Spec 003, staging writer `bhn-l9w`** (S2, T11): the coordination rule is FR-052 here, and `docs/contract/jobs.md` states it (`bhn-sehm`). The writer works only inside a running job and writes `build.json` last by rename, holding the staged build's fence exclusive (FR-069). After taking the fence it finds its staging folder by name, as FR-061 has the staged-result writer do, so a build whose folder the service removed fails; the test should show it. Spec 003's collection and its use of `staging_state()` treat a `.removing-<jobId>` folder as `stale`. The rule is shared, so spec 003 should cite it, not restate it. The fence itself is `bhn-4npe`, and the log writer that job files use is `bhn-4upx` (FR-065); both are related from this spec's tasks.
- **Spec 003, `bhn-98o`** (T2, C9): its test runs `storage.collect(layout)` with the leftover folder still present, so it doesn't prove collection after this spec's removal, which the staging task claims. Spec 003 should either run its collection after a fresh job-service start has removed the folder, or name its real caller, and assert the agreed outcome. That wait on `bhn-mol-zg6.1` would be related, or a lead-approved `blocks`. This spec's start still runs no collection (FR-033, ledger 003-M5). The lead's brief settles it on the 003 side.
- **Spec 010, provider-request work `bhn-cy83`** (S4): its `JobWork` names its provider id through the protocol (`bhn-16jl`), and its kind registration lists the provider ids it may use (FR-054). It reports exit status 0 or 1 (FR-058).
- **Spec 24, handoff `bhn-3ca0.1`**: its tool bodies take `call.job_finaliser()` from spec 011's `CallState` and pass it in each `JobStart`. The Phase 2 swap `bhn-3rzy` already runs the real finaliser in process. By LD2 its Phase 3 registration covers `jobs.status`, `jobs.result` and `jobs.cancel`, and `jobs.start` registers in Phase 4. Not edited here: the bead sits under spec 24's epic.

## Lead decisions

- **LD1, the job limits' defaults** (was OQ1; data-model.md, Job settings; FR-055): the lead kept 20,000 finished rows, 8 running jobs per service, 64 KiB of canonical arguments, 16 MiB logs, 8 MiB results, a 5 s writer wait and a 2 s writer hold as defaults, settable through `JobSettings` in `benchhand.toml` (spec 009). They are unmeasured estimates, measured at the Phase 2 review gate (`bhn-f2xh`).
- **LD2, when `jobs.start` appears** (was OQ2; C10): `jobs.start` lands in Phase 4 with the first registered kind. `jobs.status`, `jobs.result` and `jobs.cancel` stay Phase 3. The data-model.md descriptor table and plan.md say so, and the C10 line of `bhn-mol-zg6.8` now applies it.
- **LD3, the fence holder** (FR-014, FR-050; research R3; `JobFence`): the holder is benchhand's own job runner, and it outlives its group. The worker process is the runner, and it stays outside the job's process group (the lead's correction): it holds `.benchhand/jobs/<jobId>.fence` and spawns the job's first process with `start_new_session=True`, so that process leads a new group P. On every exit path it sends `os.killpg(P, SIGTERM)`, SIGKILL after the grace period, reaps its children with `waitpid`, and waits until `os.killpg(P, 0)` raises `ProcessLookupError` before it releases the fence. On Linux it sets `PR_SET_CHILD_SUBREAPER`. Named limit: a descendant that leaves P with `setsid` isn't tracked, because job and provider code are trusted under the single-user model. A runner killed with SIGKILL frees the fence while group members may remain, and a replacement may overlap them; spec 003's conflicting-write handling then decides. `bhn-10c0` tests the runner path.

## Owner questions

1. **Q1, a job whose output is over 8 MiB ends `failed`** (FR-055, data-model.md Job settings; S5). A worker output over `result_max_bytes` isn't read, so a job whose program exited 0 still answers `failed`, with an error that names the limit, and its kept result holds no output. The user sees a failure where the work itself succeeded.
   **Recommended**: keep it. The other choice, `succeeded` with no output, would report work as done whose result no caller can fetch, and constitution V asks for honest results. The error names the setting, so a user who needs more raises `result_max_bytes` and re-runs.

## Owner decisions

Recorded from the Plannotator Inbox reply `msg_01M8JM09P9ZTKBQ7B5S5PGW0FB`, 2026-11-28. The owner approved this spec for implementation.

- Q1 output over the configured limit (8 MiB default) ends `failed`: yes for now. Owner: accept for now; make the values tuneable and re-verify them later. Applied through the shared tunable-limits registry (spec 009) and the re-verification bead; the owner confirmed the registry design in `msg_01M8KDKC7846J17BX5HXGJJ69C` (ADR-0024), and research R21 lists each limit with its registry name, default and ceiling. The owner added: every tuneable must be configurable per project and through the CLI.
- Approval: approved for implementation.
