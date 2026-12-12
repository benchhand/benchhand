<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analyze: 003-project-storage

_Dated record of an earlier review. [ADR-0026](../../docs/adr/0026-threat-model.md) and the S2 spec cut supersede any lease, fence, pin, no-follow, private-mode (0600, 0700, umask), redaction or URL-userinfo-warning mechanism named below, and the spec, research and data model govern. The text stays as history._

The analyze step applied every review finding to the spec and the task graph, on 2026-11-28. The inputs were
`plan-review.md` (C1 to C8 and S1 to S9), `task-review.md` (T1 to T14), the cross-spec ledger's 003 section
and its lead and owner decisions, and the spec 011 conformance checklist. The live tasks are the children of
the implement step `bhn-mol-9jv`.

Under the owner's severity rule (2026-11-28), every high and medium finding is fixed in this pass. The low
findings are collected in one bead, `bhn-zv5a`.

Fix pass 2 applied the analyze check, `analyze-check.md` (GPT-6.2-sol, verdict blocked), on 2026-11-28. Its
findings and their dispositions are under "Analyze check, fix pass 2" below. The check raised no low
finding, so `bhn-zv5a` is unchanged.

## Findings

Paths are relative to `specs/003-project-storage/`. A task is named by its graph key and its bead.

### Plan-level review

| Source | Severity | Disposition |
|---|---|---|
| C1 | High | Fixed. spec.md FR-060 defines the publish order, with the version folder as the commit point, when a reader may use a version, and how the next seal completes an interrupted one; SC-013 counts recoveries. Task T042 `bhn-mol-9jv.3` tests a kill at every boundary. |
| C2 | High | Fixed. spec.md FR-027 un-ignores every file of each record snapshot, whatever its extension; only generated binaries follow the storage choice (FR-028). FR-029 marks the sealed folders `-text`, so checkout conversion can't change a hashed byte. T025 `bhn-lzm6` tests the managed files with `git check-ignore` and `git check-attr`. |
| C3 | Medium | Fixed. data-model.md, Staged build, adds `parts.<PN>.outputs`; an output that no part lists is assembly-wide (spec.md FR-054, FR-050). T001 `bhn-1pt9` and T032 `bhn-g52d` cover both output classes, and so does T004 `bhn-hw5u`'s payload example. |
| C4 | Medium | Fixed. spec.md FR-061 gives one total order, completion time then job id, and the cutoff for late check results; FR-058 applies the same order to cleanup. T041 `bhn-mol-9jv.2` builds the order and the cutoff before the seal consumes them. |
| C5 | Medium | Fixed. spec.md FR-066 names the Phase 2 storage setup entry point that records `storage.main_line`; the CLI stays Phase 3 (plan.md, Build order and phases). T026 `bhn-xqpt`; the Phase 2 gate T040 `bhn-nsrm` calls it. |
| C6 | Medium | Fixed. spec.md FR-050 gives `version.seal` its typed key field and the pre-work choice by spec 011's FR-011 threshold; data-model.md, `version.seal`, types the key by spec 004's `IdempotencyKey` (`bhn-vtvb`). T036 `bhn-cgqc` delivers the descriptor with its key. |
| C7 | Medium | Fixed. spec.md FR-059 defines the version digest, the sha256 of the raw `manifest.json` bytes, used by claims, carried results, tool payloads and approvals, apart from the RFC 8785 build digest (FR-054). Tasks T001, T003 `bhn-3ng5` and T028 `bhn-9fx2`. |
| C8 | Medium | Fixed. Migrate's work is removed (T1 below); plan.md names the audit path under `.benchhand/logs/`, the table registration and unavailable interface (FR-043), and the staging and digest references; quickstart.md drops deprecated apply, keeping only its refusal (FR-002). |
| S1 | High | Fixed. spec.md FR-063 sets the allowed roots, relative member paths and regular-file rule, opened from a root handle without following links, legacy reads included; FR-010 reports a link at any part of the path. T014 `bhn-kumu` is the primitive; each consumer task tests its adoption. |
| S2 | High | Fixed. spec.md FR-062: the seal hashes the bytes it writes, refuses an output changed since the staged manifest with `version.build_changed`, and carries a staged result only when the `staged_results` table shows benchhand's writer published it; no audit entry is the trust source. T022 `bhn-spyq` and T028 `bhn-9fx2`. |
| S3 | High | Fixed. spec.md FR-034 and FR-035 protect an object from `put` until a durable reference, through copy fallback and with no database. T019 `bhn-xgdg` forces the scan-before-publication interleaving with the database unavailable. |
| S4 | Medium | Fixed. spec.md FR-064 sets byte, entry and depth budgets, and named refusals on a full disk and on cancellation that delete no live or cited artifact; plan.md and research.md R17 hold the values. T021 `bhn-fn9s`. |
| S5 | Medium | Fixed. spec.md FR-065: private folder and file modes, home paths shown as `~`, control characters escaped, and no credential-bearing value in a finding, manifest, claim or row. Audit rules stay with spec 011. T011 `bhn-4upx`. |
| S6 | Medium | Fixed. spec.md FR-011 counts an entry absent only when its file is a well-formed LFS pointer whose object ID equals the manifest's sha256; any other pointer is reported as changed. T018 `bhn-iiwk`. |
| S7 | Medium | Fixed. spec.md FR-023 bounds the `.git` metadata reads to the named files, each a regular file under a size limit, and tells a malformed or unreadable repository apart from a non-git project. The read still runs no subprocess. T023 `bhn-ji8c`. |
| S8 | Medium | Fixed. spec.md FR-047 ties renew and release to one acquisition's token, so a stale holder stops before it publishes; correctness doesn't depend on a lease or the database. T012 `bhn-3smg`. |
| S9 | Medium | Fixed. spec.md FR-008 refuses to publish over any existing target, an empty folder included, and the edge cases say how to recover. T017 `bhn-q6ve`. |

### Task-level review

| Source | Severity | Disposition |
|---|---|---|
| T1 | High | Fixed. `bhn-89wu` (T007) and `bhn-ncv6` (T013) are closed. The apply refusal, the future copy rule and the no-write-under-`hw/` check moved to `bhn-aef`. spec.md FR-002, FR-045 and FR-049 no longer build anything for migrate. |
| T2 | High | Fixed. Build order and the check cutoff split out as T041 `bhn-mol-9jv.2`, which the seal T027 `bhn-4wby` waits on. Publication and recovery are T042 `bhn-mol-9jv.3`, with reader-visibility and retry tests at each FR-060 boundary, carried-check publication included. |
| T3 | High | Fixed. spec.md FR-062 defines writer trust and byte binding. T022 and T028 verify trusted results after a restart, reject a self-consistent result with no writer row, and refuse a changed output with `version.build_changed`. |
| T4 | High | Fixed. The tool body is split: T037 `bhn-90es` for `version.parts`, T043 `bhn-mol-9jv.4` for `version.seal`. T043 tests both descriptors and annotations, an over-budget call with no body effect, the stage refusal before seal work, both refusal shapes and finding order, and exactly-once finalisation of an async seal. It is `related` to 011's finaliser `bhn-zjg6`, with an `external_dependency` note. |
| T5 | High | Fixed. The Phase 2 gate T040 `bhn-nsrm` waits on every Phase 2 task, the jobs swap T009 `bhn-fz5a` included; the frozen-reader swap was closed (T10). The Phase 3 gate T044 `bhn-mol-9jv.5` waits on both tool bodies and the Phase 2 gate. The final gate, T045 `bhn-mol-9jv.6`, waits through `blocks` on every other open child, 45 of 45, the Phase 4 swap T020 included. |
| T6 | Medium | Fixed. The safe-path primitive T014 `bhn-kumu` and bounded I/O T021 `bhn-fn9s` are split from adoption, which each consumer tests. T006 `bhn-3gd1` waits on T014. Scratch classification moved to T034 `bhn-9rr9`, whose staged-result test waits on T022. T038 `bhn-exmc` waits on T021 and checks its own docs. |
| T7 | Medium | Fixed. T025 keeps the managed-file renderer and the `git check-ignore` and `git check-attr` tests. The ten real seals and the clone checks, with a supplier STEP fixture, moved to T039 `bhn-x94n`, which waits on setup T026. spec.md FR-027 and FR-029 and SC-003 tell required snapshot bytes apart from optional binaries. |
| T8 | Medium | Fixed. T019 forces each interleaving across pin, copy, publish and collect, a live staged reference included. T033 `bhn-phpm` forces the database-unavailable path in the seal race. `bhn-l9w` and T012 assert build acquire, heartbeat and release, and that a stale holder stops. |
| T9 | Medium | Fixed. Spec 003 runs its own collection (spec.md FR-068, ledger 003-M5): the seal runs it after cleanup. Spec 004's start removes stale staging without collecting. `bhn-98o`'s kill test now runs `storage.collect(layout)` (`bhn-xgdg`), and its link to `bhn-mol-zg6.1` is `related`, with no hard edge. |
| T10 | Medium | Fixed, with one part deferred. The jobs swap T009 `bhn-fz5a` is `related` to `bhn-3hdo`, and the key scalar T036 to `bhn-vtvb`. The frozen-reader swap `bhn-psgd` (T031) is closed: no stub is needed, because the frozen marker's contract is on main and spec 003 owns its reader (ledger 003-M1), now in T030 `bhn-csex`, which is `related` to `bhn-u6w`. The `staging_state()` design has no swap: collection doesn't call `staging_state()`, because the manifests, link counts, pins and the object store's fence protect every live object (T019). `bhn-l9w` takes its job id from its caller, which is an argument, not a producer switch (fix pass 2, check T10). T036's hard edge is now `related`. Deferred: T020 `bhn-t5xe` stays `related` to spec 33's epic `bhn-agwd` until spec 33's tasks step files the borrowing task (Phase 4); its criteria say to move the link then. |
| T11 | Medium | Fixed. T015 `bhn-btc7` and T018 have parameterized snapshot and post-seal cases for every junk pattern and a pre-rule-change fixture (FR-018). T027 has a multi-version seal that verifies each version and counts one stored object (SC-005). |
| T12 | Medium | Fixed. T004's payload example holds both output classes; T021 injects cancellation; T011 asserts credential omission and private database and log files; T023 tests the scope and size of worktree metadata beside the valid worktree case. |
| T13 | Low | Collected in `bhn-zv5a`. The criteria already name their pytest files and real stub ids; the bead verifies them at each task's close. |
| T14 | Low | Collected in `bhn-zv5a`. The `bhn-aef` to `bhn-eua` hard edge is removed, and the enrolled beads' related links are recorded below, under Graph file. |
| A1 | Low | Found at analyze and collected in `bhn-zv5a`. Four FRs are tested but not cited by their beads (Coverage). |

### Cross-spec ledger, 003 items

| Source | Disposition |
|---|---|
| 001-M11 | Fixed. spec.md FR-053 cites spec 001's FR-043 and FR-046. |
| 003-M3, 005-M5 | Fixed. No task waits on spec 005 for a part's `rev`; plan.md, Cross-spec interfaces, row M3. |
| 005-M4 | Fixed. spec.md FR-059, the version digest that `approval.manifest_sha256` cites. T001, T002 `bhn-1lo4` and T038. |
| 004-M6 | Fixed. spec.md FR-022 names `.benchhand/staging/<job-id>/` and `build.json` in one place. `bhn-l9w` and T038. |
| 004-M7 | Fixed. spec.md FR-043 gives table registration and the unavailable signal. T008 `bhn-n5h2`. |
| 004-M5 | Fixed. spec.md FR-003 and FR-043 sanction `.benchhand/logs/jobs/`. T005 `bhn-w6h0`. |
| 003-M11, 010-M5 | Fixed. spec.md FR-042: one helper names the user state folder and the user cache folder. T010 `bhn-e1u0`. |
| 003-M14, 003-Q4 | Fixed. spec.md FR-002: migrate's apply, `--resume` and `--undo` refuse and write nothing, and the future copy rule is documented. `bhn-aef`. |
| 003-Q2 | Fixed. spec.md FR-023 and FR-066: `design/product.yaml` `storage.main_line`, written at setup. T002 and T026. |
| 002-M5, 002-Q1 | Fixed. spec.md FR-003 places compiled rule bundles under `.benchhand/rules/`. T005 and T025. |
| 003-M13 | Deferred to merge, as the ledger says: T015 `bhn-btc7` changes the design plan and the catalogue's "project ignore rules" to the fixed junk rule set. |
| 003-M5 (004's section) | Fixed. spec.md FR-068; see T9. |
| 003-M6 (004's section) | Fixed on this side. T036 types the key by `bhn-vtvb`; spec 004 delivers the scalar. |
| 003-M4 (005's section) | Fixed on this side. T002 `bhn-1lo4` replaces the boolean with the three-value storage choice. |
| 003-Q1, 003-Q3 | Applied. spec.md FR-024 and T024 `bhn-h9md` (the losing claim is deleted in git); plan.md, Complexity Tracking (the object store). |

**Counts by disposition.** Review findings: 29 fixed (17 plan-level, 12 task-level), one with a deferred part
(T10, Phase 4, spec 33's producer task), 3 low collected in `bhn-zv5a` (T13, T14, A1), none rejected. Ledger
items: 15 applied, one deferred to merge (003-M13).

### Analyze check, fix pass 2

The check's ids are its own: C1 and S1 below are the check's rows, which cite the earlier findings of the same
name. T046 `bhn-4npe` is new in this pass: the folder fences of FR-069, which C4, S2, S3 and S8 rest on.

| Source | Severity | Disposition |
|---|---|---|
| C1 / T2 / S4 | High | Fixed. spec.md FR-060: the policy check (main line, collisions, a staged build) comes before any write, recovery included. A seal intent, `staging/<job-id>/seal.json`, records the carried set before the commit point. Before that point, a failure, full disk or cancellation leaves the version unpublished. After it, the version stands, a cancellation waits for the managed files, and a failure answers `version.seal_incomplete`. Recovery carries exactly the intent's list, with no new judgement and no database (`version.carry_lost` otherwise). FR-064 and research R6 and R17 follow; data-model.md, Seal intent; plan.md, Contracts 2. T042 `bhn-mol-9jv.3` tests each boundary with the database kept and deleted, a post-commit `ENOSPC` and its retry, and a policy refusal over an interrupted seal; T042 now waits on T003 `bhn-3ng5`, which adds `record/seal-intent`. |
| C4 / T2 | High | Fixed. spec.md FR-061 and FR-069: admission and the take exclude each other through the staged build's fence; the writer finds `results/` by name under the fence, never through an earlier handle, and the seal judges only what it listed at the take. Research R5 and R6 step 3. T041 `bhn-mol-9jv.2` tests a writer paused with an open handle across the take. |
| S1 | High | Fixed. spec.md FR-063 lists every root with its access, anchored at one project handle, so a link at `.benchhand/` or any ancestor part is refused. `.benchhand/rules/`, `work/` and `releases/` belong to their producers. The git metadata and the state folder have their own anchors, and SQLite opens by path only after the walk. Research R16; plan.md B3, B5 and B8. T014 `bhn-kumu` tests the anchor and the access table; adoption tests in T008 `bhn-n5h2`, T011 `bhn-4upx`, T023 `bhn-ji8c`, T025 `bhn-lzm6` and T026 `bhn-xqpt`. |
| S2 / T3 | High | Fixed. spec.md FR-062 names the trust boundary, benchhand's writer, not another process of the same user, and the order: under the build's fence, row first, then the rename. Research R5. T022 `bhn-spyq` tests a writer killed between the two and a forced admission-take interleaving; T028 `bhn-9fx2` tests that a row with no result credits nothing. |
| S3 / T8 | High | Fixed. spec.md FR-035 and FR-069: a writer holds the object store's fence shared from its first `put` to its pin removal, and a collection holds it exclusively from scan to last removal, or removes nothing (`storage.collect_deferred`). Research R4. T019 `bhn-xgdg` forces the scan, pin-removal and link-count order with the database unavailable; T029 `bhn-5tze` drops the seal's own share before it collects. |
| S9 | Medium | Fixed. spec.md FR-008 and research R2: no marker fallback; a file system without a no-replace rename refuses with `storage.publish_unsupported`. T017 `bhn-q6ve` injects `EINVAL` and `ENOTSUP` and races an empty folder. The refusal is in owner question 3. |
| S8 / T8 | Medium | Fixed. spec.md FR-047 and FR-069: the final renew and the publish share one fence with any takeover. Research R12 and R5. T012 `bhn-3smg` pauses a holder between its renew and its publish; T027 `bhn-4wby` and `bhn-l9w` test the seal and build sides. |
| S7 / T12 | Medium | Fixed. spec.md FR-023 and research R8: a `gitdir:` target must be a linked worktree's admin folder that names this `.git` back, or a submodule's folder; any other target refuses with `version.git_unsupported`. T023 `bhn-ji8c` tests another repository's git folder with a valid `HEAD`. The boundary is in owner question 3. |
| S5 / T12 | Medium | Fixed. spec.md FR-065: this spec's log writer creates each log file 0600 whatever the umask and writes each line by the finding rules; storage logs and spec 004's `logs/jobs/` files use it. T011 `bhn-4upx` tests both umasks, an escaped control character and a scrubbed token. Spec 004's adoption is under For other specs. |
| T4 | High | Fixed. T037 `bhn-90es` and T043 `bhn-mol-9jv.4` assert a provenance stamp on every envelope, refusals included, with no provider and no arguments digest on a validation or policy refusal, zero providers reported by the body, and byte digests for the seal (011 FR-048 and FR-051). needs-011 item 4. |
| T5 / T10 | Medium | Fixed. Owner stop: T037 and T043 now wait on the Phase 2 gate T040 `bhn-nsrm`, and T020 `bhn-t5xe` on the Phase 3 gate T044 `bhn-mol-9jv.5`, through `blocks`; each gate's criteria say it closes only on the owner's approval. The T10 row above no longer claims a `staging_state()` swap or a job-id switch. |
| Deferrals | Medium | Fixed. spec.md FR-025 names Phase 4 and spec 48 (`bhn-n7f1`); FR-004 and FR-037 name spec 36 (`bhn-b4an`); FR-014 names spec 37 (`bhn-svnu`); plan.md, Build order and phases. Their acceptance obligations are under For other specs. T020's producer link (spec 33, `bhn-agwd`) and 003-M13's merge-time doc change (T015 `bhn-btc7`) already had owners, as the check says, and are unchanged. |
| Lead addition, 003-M5 | n/a | Settled on this side: `bhn-98o` names its real caller. Collection runs automatically only from the seal (T029), and otherwise from `storage.collect(layout)` on request; no job-service start or project open runs it (spec.md FR-068, US7 scenarios 3 and 4, SC-007). `bhn-98o`'s test calls the entry point itself, with the leftover folder present and after spec 004's kind of removal, and checks that no start collects. Its title, description, criteria and `external_dependency` say so. |

**Counts, fix pass 2.** 12 check findings: 12 fixed (6 high, 6 medium), none deferred or rejected; plus the
lead's 003-M5 addition, settled. One new task, T046 `bhn-4npe`. 14 new `blocks` edges, no edge removed.

### Spec 001's flow write boundary (lead steer, after fix pass 2)

Spec 001's commit `a55a49a0` needs three things from this spec. Its consumer is `bhn-sbmn`.

| Source | Disposition |
|---|---|
| 001, the flow root | Fixed. spec.md FR-063 adds `.benchhand/flow/`, with `commits/<DR-NNN>/` and `.lock`, for spec 001 only. `design/` access adds 001's effect targets, `product.yaml`, `policy.yaml` and `decisions/`. FR-069 lets a fence lock an existing regular file, so `.lock` is an `fcntl.flock` fence. New FR-070 gives the folder to spec 001. FR-003 and research R16 follow. Tests: T014 `bhn-kumu`, T046 `bhn-4npe` and T005 `bhn-w6h0`. |
| 001, kept out | Fixed. FR-070: the managed `.gitignore` never un-ignores `flow/` (T025 `bhn-lzm6`, `git check-ignore`). Collection doesn't read it or remove anything under it (T019 `bhn-xgdg`). It lies outside `staging/`, so spec 004's cleanup never judges it; see For other specs. |
| 001, the primitive | Fixed. FR-008: the no-replace rename is a public primitive that takes two folder handles and a name, under any allowed root. T017 `bhn-q6ve` publishes `flow/commits/DR-001/` with it. |
| 001, rename-aside | No conflict with FR-061 or FR-062. Those rules cover staged results under `staging/`, their fence and their `staged_results` rows, and 001's swap touches none of them. One conflict was found and fixed: a leftover `<target>.flow-prev-<DR-NNN>` under `design/` would be hashed as a build input or sealed into the record. FR-070 has the build's input hash and the seal's snapshot refuse it with `version.flow_unsettled` (T015 `bhn-btc7`). A flow write during a seal changes `design/`, and FR-019's second hash already refuses that. |

T014, T017 and T046 are `related` to `bhn-sbmn`, with an `external_dependency` note on T017 and T046. No
`blocks` edge was added.

### Re-check of `214c601c` (GPT), lead rulings

The re-check found four blockers. The lead ruled on each, and on owner question 4. These are lead technical
decisions.

| Source | Disposition |
|---|---|
| Blocker 1, live seal against recovery | Fixed by ruling 1. spec.md FR-060 and FR-069: a seal holds its build's fence exclusively from its intent until its staging cleanup ends. Recovery takes that fence without waiting, refusing with `version.seal_busy` while it is held; a free fence means the seal is abandoned, which holds without the database. Research R6 steps 1 and 8. T042 `bhn-mol-9jv.3` races a live seal before and after its commit point; T046 `bhn-4npe` tests the non-blocking probe and `O_CLOEXEC`. |
| Blocker 2, eligibility and order | Fixed by ruling 2. FR-060: the cleanup removes the intent before the build. An abandoned intent is completed when its version folder and `manifest.json` exist. With no commit and the build gone, the seal is cleaned up and answers `version.seal_incomplete`, whose next action is a new build. A staging cleanup failure is the warning `storage.cleanup_failed`, apart from a collection failure (T029 `bhn-5tze`). The policy check no longer needs a staged build, and a build that a label claim names is never sealed twice, so a retry with no new build answers `version.recovered` (T042, T027 `bhn-4wby`). |
| Blocker 3, bytes and durability | Fixed by ruling 3. FR-060: completion hashes the version's files against its manifest, and every file of each listed check against its staged manifest. A check already at its target is accepted with the same bytes and refused with `version.check_conflict` with other bytes. The intent file and its folder are synced before the commit, and `sealed/versions/` after the publishing rename. data-model.md, Seal intent; T042 checks the syncs with a spy. |
| Blocker 4, the anchor's exceptions | Fixed by ruling 4. FR-063 and research R16: SQLite opens `state.sqlite` by path, the one named exception with its `-wal`, `-shm` and `-journal` sidecars. The service then `fstat`s the open file and refuses on a device or inode mismatch (T008 `bhn-n5h2`). FR-008 and research R2: the rename is `renameatx_np(RENAME_EXCL)` on macOS and `renameat2(RENAME_NOREPLACE)` on Linux, relative to folder handles (T017 `bhn-q6ve`). T014 `bhn-kumu` and T017 test a path replaced at open and at rename. |
| Owner question 4 | Amended by ruling 5: the object store's shared fence spans `put` through pin removal, and collection defers while any writer holds it. |

The graph file was regenerated from the live beads: 43 nodes, 241 edges, none added or removed by this
change. `bd dep cycles` found no cycle.

### Re-check of `e1dfc952` (GPT), lead rulings

| Source | Disposition |
|---|---|
| Gap 1, the SQLite boundary | Fixed by ruling 1. spec.md FR-063 and research R16: stdlib `sqlite3` takes a path, so before the open the walk checks the database's folder and `state.sqlite` with `fstatat(AT_SYMLINK_NOFOLLOW)` and records both devices and inodes. The service opens the anchored absolute path, `os.stat`s it again, and checks `PRAGMA database_list`. SQLite opens the sidecars by path inside that folder. A swap by another process of the same user after the second check is outside the constitution's single-user threat model, and both texts say so. T008 `bhn-n5h2` tests a link at `.benchhand/`, a link at `state.sqlite`, and a swap between the check and the open. |
| Gap 2, recovery identity and cleanup | Fixed by ruling 2. FR-060 and research R6 step 1: before replay, the published manifest's sha256 must equal the intent's version digest; otherwise recovery answers `version.check_conflict` and changes nothing. Step 13 and FR-060 item 6: removing claim-named builds always excludes the build holding the current intent. T042 `bhn-mol-9jv.3` and T029 `bhn-5tze` test both. |
| Gap 3, commit and durability | Fixed by ruling 3. FR-060 item 2 and R6 step 9: once the publishing rename succeeds the version is published; a failed `fsync` of `sealed/versions/` gives success with the warning `storage.durability_unconfirmed`, and recovery treats the visible version as committed. R6 step 12 and FR-060 item 6: the claim, each carried bundle and their folders are synced before the intent is discarded. T042 injects the `fsync` failure after the rename; T029 checks the syncs with a spy. |

The graph file was regenerated again: 43 nodes, 241 edges, none added or removed; T008, T029 and T042
carry the new criteria. `bd dep cycles` found no cycle.

### Spec 004's fix pass 2 (`2bb68fa8`), two lines for 003

| Source | Disposition |
|---|---|
| 004, `bhn-l9w` staging rule | Fixed. spec.md FR-022 cites 004's FR-052 for the writer-removal coordination rather than restating it. On this side, the writer creates `staging/<job-id>/` once and never recreates it, and finds it by name under the fence, failing with `staging.build_gone` when it is gone. A `.removing-<job-id>` folder is stale: never listed, never sealed, never blocking collection. FR-069 adds 004's exclusive, non-blocking use of the staged build's fence for its check and rename. Research R5 and the data-model layout follow. `bhn-l9w`'s criteria test a folder renamed under the fence mid-build. |
| 004, `bhn-98o` caller | Confirmed against 004's current text, which asks 003 to run collection after 004's removal or to name the real caller. `bhn-98o` names it: the seal is collection's one automatic caller, and `storage.collect(layout)` runs on request (FR-068). So no wait on 004's start is needed, and the link to `bhn-mol-zg6.1` stays `related`. The criteria now remove the folder by 004's FR-052 protocol, renamed to `.removing-<job-id>` under the fence, and assert that collection is not blocked with that folder present or after its deletion. 004's start still runs no collection (its FR-033, ledger 003-M5). |

The graph file is unchanged: `bhn-l9w` and `bhn-98o` are enrolled beads, not graph nodes, and no edge
changed; 43 nodes and 241 edges match the live beads. `bd dep cycles` found no cycle.

### Lead: sidecar regression

| Source | Disposition |
|---|---|
| Sidecar no-follow check | Fixed. spec.md FR-063 and research R16: before the open, each existing `state.sqlite-wal`, `-shm` and `-journal` must pass `fstatat(AT_SYMLINK_NOFOLLOW)` relative to the anchored folder handle; a link or a non-regular file refuses with `storage.state_unsafe` (data-model.md, Finding codes). T008 `bhn-n5h2` has one refusal case per sidecar placed as a link before the open; the graph file carries its criteria. |

### Spec 004's jobs fence root (`6ff18a37`)

| Source | Disposition |
|---|---|
| 004, `.benchhand/jobs/` | Fixed. spec.md FR-063 adds `.benchhand/jobs/`, owned by spec 004, which holds the per-job `fcntl.flock` fence files `<job-id>.fence` under FR-069's rules. Like `flow/` (FR-070), it stays out of git and outside garbage collection. FR-003, research R16 and the data-model layout follow. Criteria: T014 `bhn-kumu` (a link at the root or at a fence file), T019 `bhn-xgdg` (not read or removed), T025 `bhn-lzm6` (`git check-ignore`) and T005 `bhn-w6h0` (the layout); the graph file carries them. |

## Checklists

| Checklist | Before | After pass 1 | After the check's sample | After pass 2 |
|---|---|---|---|---|
| `checklists/requirements.md` | 16 pass, 0 fail | 16 pass, each re-marked with its FRs | not sampled | 16 pass |
| plan-review, API and contract | 5 pass, 3 fail (C3, C6, C7) | 8 pass (FR-054, FR-050, FR-059) | 8 pass (C6, C7 sampled) | 8 pass |
| plan-review, Security | 3 pass, 9 fail (S1 to S9) | 12 pass | 9 pass, 3 fail: S1 partial (FR-063), S3 and S9 not met (FR-034, FR-035, FR-008) | 12 pass (FR-063 anchored; FR-035 and FR-069; FR-008 without fallback) |
| plan-review, Storage lifecycle | 5 pass, 5 fail (C1, C2, C4, C5, C8) | 10 pass | 9 pass, 1 fail: C1 partial (FR-060) | 10 pass (FR-060 with the intent and policy order) |
| **Total** | **29 pass, 17 fail** | **46 pass, 0 fail** | **42 pass, 4 fail** | **46 pass, 0 fail** |

No checklist item fails, so none needs a deferral.

## Coverage

Each FR and SC maps to the tasks whose criteria test it. Keys are graph keys; enrolled beads keep their ids.

| Requirement | Tasks |
|---|---|
| FR-001 | T005, `bhn-aef` |
| FR-002 | T006, `bhn-aef` |
| FR-003 | T005 |
| FR-004 | T005 for the path. Deferred to Phase 4, spec 36 (`bhn-b4an`): release packaging writes `releases/<REV>/` (plan.md, Build order and phases). |
| FR-005 | T006 |
| FR-006 | T001, T005 |
| FR-007 | T001, T017 |
| FR-008 | T017, T033 |
| FR-009 | T015, T018 |
| FR-010 | T018 (`bhn-iiwk` tests it, uncited: A1) |
| FR-011 | T018 |
| FR-012 | T034 |
| FR-013 | T006, T034 |
| FR-014 | T005 and T035 for the layout. Deferred to Phase 4, spec 37 (`bhn-svnu`): the docset producer publishes through B5. |
| FR-015 | T001, T025, T027 |
| FR-016 | T003, T024, T027 |
| FR-017 | T015 |
| FR-018 | T015, T018 |
| FR-019 | T027, `bhn-dap` |
| FR-020 | T018, T039 |
| FR-021 | T030 |
| FR-022 | `bhn-l9w`, `bhn-98o` |
| FR-023 | T002, T023, T027 |
| FR-024 | T003, T024, T027, T030 |
| FR-025 | T005 for the path. Deferred to Phase 4, spec 48 (`bhn-n7f1`), which builds the scratch workspaces (plan.md, Build order and phases). |
| FR-026 | T025 |
| FR-027 | T025 |
| FR-028 | T002 |
| FR-029 | T025 |
| FR-030 | T027 |
| FR-031 | T025 |
| FR-032 | T016, T025 |
| FR-033 | T016 (`bhn-5852` tests the copy fallback, uncited: A1) |
| FR-034 | T016, T019 |
| FR-035 | T019, T046 |
| FR-036 | T016 |
| FR-037 | T030. The release-side call is deferred to Phase 4, spec 36 (`bhn-b4an`). |
| FR-038 | T020 (Phase 4 swap) |
| FR-039 | T008 |
| FR-040 | T008 (`bhn-n5h2` tests the deleted database, uncited: A1) |
| FR-041 | T008 (`bhn-n5h2` tests the reset, uncited: A1) |
| FR-042 | T010 |
| FR-043 | T008, T009 |
| FR-044 | T005, T039 |
| FR-045 | `bhn-l9w` |
| FR-046 | T012 |
| FR-047 | T012, T027, `bhn-l9w` |
| FR-048 | T012, T017, T033, T043 |
| FR-049 | T027 |
| FR-050 | T004, T032, T035, T036, T037, T043 |
| FR-051 | T032, T037, T043 |
| FR-052 | T037 |
| FR-053 | T027, T028, T037, T043 |
| FR-054 | T001, T032, `bhn-l9w` |
| FR-055 | T001, T022, T034 |
| FR-056 | T028 |
| FR-057 | T028 |
| FR-058 | T029, T041 |
| FR-059 | T001, T003, T024, T027, T028 |
| FR-060 | T003, T024, T027, T029, T038, T042, T043 |
| FR-061 | T022, T027, T041, `bhn-l9w` |
| FR-062 | T008, T022, T027, T028 |
| FR-063 | T014, with adoption in T008, T011, T023, T025 and T026 |
| FR-064 | T021, T029 |
| FR-065 | T011 |
| FR-066 | T026 |
| FR-067 | T017 |
| FR-068 | T019, T029, `bhn-98o` |
| FR-069 | T046, with adoption in T012, T019, T022, T027, T041 and `bhn-l9w` |
| FR-070 | T005, T014, T015, T017, T019, T025, T046 |
| SC-001, SC-002 | T039 |
| SC-003 | T025, T039 |
| SC-004 | T015, T018 |
| SC-005 | T016, T027 |
| SC-006 | T008, T039 |
| SC-007 | `bhn-98o` |
| SC-008 | T033 |
| SC-009 | T024 |
| SC-010 | T019 |
| SC-011 | T028 |
| SC-012 | T029 |
| SC-013 | T042 |

## needs-011

Spec 011 is in its second fix pass. These points are written against 011's current FRs; the lead reconciles
them.

1. **The no-follow walk.** spec.md FR-063 opens every member from a root handle without following links
   (T014 `bhn-kumu`). Spec 011's FR-065 (`bhn-u5hi`) applies the same walk to the files a tool reports. Should
   one module serve both? See plan.md, Spec 011 conformance, row 8, and research.md R16.
2. **The wire-size bound.** A large `version.parts` payload is cut by spec 008's builder through the chain,
   never by the body (T037 `bhn-90es`). 011's bound is changing.
3. **The finaliser signature and the audit job id.** An async `version.seal` is finalised exactly once
   through 011's finaliser `bhn-zjg6` (011 FR-062), and its audit entries carry the job id (T043
   `bhn-mol-9jv.4`). Both are changing in 011's pass.
4. **Provenance on every outcome** (fix pass 2, check T4). T037 and T043 assert 011's current FR-048 (a stamp
   on every result, refusals, `pending` and a job's final result included), its edge case that a refused call's
   stamp names no provider and no arguments digest, and FR-051 (the body reports its inputs and providers, and
   a seal's digests hash bytes). If 011's pass changes the stamp's shape or these rules, the two criteria follow.

## For other specs

Lines for the lead. No other spec's files or beads were edited.

- **Spec 004** (`bhn-mol-zg6`): settled on 003's side, as 004's analyze.md asked about `bhn-98o`. The job-service
  start doesn't run collection, and `bhn-98o` doesn't need it to; the seal is collection's automatic caller
  (003 FR-068). No change to 004 is needed for this.
- **Spec 004**: its job files under `.benchhand/logs/jobs/` should be created through 003's log writer (003
  FR-065, T011 `bhn-4upx`), so they're mode 0600 whatever the umask, with control characters escaped and no
  credential-bearing value in a line. Why: the analyze check's S5 asks that job log output have the same
  guarantees as storage's. The change is one acceptance line on 004's job-file writer task.
- **Spec 004**: the staged build's fence (003 FR-069) is how a result admission and the seal's take exclude
  each other. 004 writes the marker-writer coordination rule on its side (lead note, 003 S2 and T11); it
  should name 003 FR-061, FR-062 and FR-069 as the rule's 003 half.
- **Spec 36** (`bhn-b4an`, Phase 4): when its tasks are filed, a task's criteria should write
  `releases/<REV>/` through 003's bundle publish (FR-004, FR-008) and call 003's presence check before a
  release, refusing on an absent artifact (FR-037). Why: the analyze check's Deferrals finding asked that the
  deferred obligations be recorded with their owner.
- **Spec 37** (`bhn-svnu`, Phase 4): the docset producer's criteria should publish
  `sealed/docsets/<V>/<S>/` through 003's bundle publish, with PDFs and PNGs in the object store and the
  docset outside the acceptance digest (FR-014). Why: as for spec 36.
- **Spec 48** (`bhn-n7f1`, Phase 4): a work unit builds in `.benchhand/work/<unit>/`, records its reserved
  record-ID block there and never seals a version (FR-025); it reaches the folder through 003's project anchor
  (FR-063). Why: FR-025 said only "a phase still open", and the check asked for the phase and the owner.
- **Spec 011**: see needs-011 item 4. No new cross-spec edge.
- **Spec 001** (`bhn-sbmn`): 003 FR-070 refuses a build or seal over a leftover `*.flow-prev-*` file with
  `version.flow_unsettled`, whose next action is a flow call. 001's recovery should settle such a file on any
  flow call, and its criteria should name that next action.
- **Spec 004** (`bhn-mol-zg6.1`): its start-time cleanup judges only `staging/<job-id>/` folders, so it never
  touches `.benchhand/flow/` (003 FR-070). A test line on 004's side would pin that down.

## Owner questions

Fix pass 1 found none. The analyze check raised the first three, and fix pass 2 found the fourth. The spec text
follows each recommendation, and would change if the owner answers otherwise.

1. **A version is usable before its claim and its checks land** (FR-060). Recommendation: yes. The version
   folder is the commit point and is immutable; a missing claim or check is "not assessed", never pass. A
   seal that fails after that point answers `version.seal_incomplete`, naming the version, which stands, and
   the steps left; the next seal completes them.
2. **Losing the state database before a seal costs check reruns** (FR-062). Recommendation: yes. A staged
   result whose writer row is gone isn't carried, so its check runs again; there is never a false credit.
   After the commit point the seal intent carries the committed checks without the database.
3. **Refusing otherwise valid work.** Recommendation: refuse, with a named finding, in each case below. The
   fallback in each case would weaken immutability or the main-line rule.
   - A file system without a no-replace rename (`storage.publish_unsupported`, FR-008), or without the
     advisory lock (`storage.fence_unsupported`, FR-069).
   - A `gitdir:` target that is neither a linked worktree nor a submodule (`version.git_unsupported`,
     FR-023).
   - A manifest or walk past research R17's budgets (`storage.budget_exceeded`, FR-064). Its numbers are
     unvalidated estimates, to be measured in Phase 2.
4. **Folder locks beside the owner's "no lock files" rule** (FR-049, FR-069). The fixes for C4, S2, S3 and
   S8, and the live-seal check, use an advisory lock on a folder that already exists. Most are held for one
   step. Two last longer: a seal holds its build's fence from its intent to the end of its staging cleanup,
   and the object store's shared fence spans each writer's `put` through its pin removal, with collection
   deferring while any writer holds it. No lock creates a file, and the lease stays the run guard that names
   its holder. Recommendation: accept them as compatible with FR-049. (Amended by the lead's ruling 5 on the
   re-check of `214c601c`.)

## Graph file

`tasks.graph.json` holds the 43 open children created at the tasks step and since, keyed T001 to T046
(T007, T013 and T031 are dropped; T046 `bhn-4npe` is new in fix pass 2), and their 241 edges. After the
spec 001 steer it was regenerated again, adding three `related` edges to `bhn-sbmn` and removing none. Fix pass 2
regenerated it from the live beads (`bd list --parent bhn-mol-9jv --all --json`, read after every bead was
released): each node's title, description, criteria, priority, labels and metadata are copied from its open
child, with the `parent_id` `bhn-mol-9jv` and the spec id `003-project-storage`. The graph's 241 edges are
the 227 live non-parent edges from those nodes, plus the 14 from the enrolled beads below, written with
`from_id`. Against the committed graph, 14 edges were added and none removed; the regeneration built every
edge from the live dependencies, so each graph edge exists live and each live non-parent edge from an open
child is in the graph. The 47 open children are the 43 nodes and the 4 enrolled beads. The gates were checked
the same way: T045 waits on all 46 others, T040 on every Phase 2 task, every Phase 3 task on T040, and every
Phase 4 task on T044.

Closed children kept out of the graph: `bhn-mol-9jv.1` (a duplicate of `bhn-l9w`), `bhn-89wu` and `bhn-ncv6`
(migrate, T1) and `bhn-psgd` (T10).

**Enrolled beads.** These were enrolled at the tasks step and aren't graph nodes. Their edges are in the graph
file under `from_id`, and this table is their enrollment record (T14):

| Bead | Blocks on | Related |
|---|---|---|
| `bhn-aef` | `bhn-w6h0` | none |
| `bhn-dap` | `bhn-l9w` | none |
| `bhn-l9w` | `bhn-1pt9`, `bhn-3smg`, `bhn-btc7`, `bhn-fn9s`, `bhn-q6ve`, `bhn-4npe` | `bhn-mol-zg6.1`, `bhn-9rut`, `bhn-xh0h` |
| `bhn-98o` | `bhn-l9w`, `bhn-xgdg` | `bhn-mol-zg6.1` |

`bhn-mol-zg6.1` belongs to spec 004; its links from `bhn-l9w` and `bhn-98o` are advisory. `bd dep cycles` found
no cycle, after fix pass 2 as before.

## Low findings

`bhn-zv5a`, "003 low review findings", priority 3, labels `spec-003` and `review-low`, holds one acceptance
line each for T13, T14 and A1, and is `related` to the tasks they touch. The analyze check raised no low
finding, so fix pass 2 added nothing to it.

## Owner decisions

Recorded from the Plannotator Inbox reply `msg_01M8JM09P9ZTKBQ7B5S5PGW0FB`, 2026-11-28. The owner approved this spec for implementation.

- Q1 a version usable before its claim and checks land: yes.
- Q2 state database lost before commit means checks rerun: accepted.
- Q3 refuse, naming the reason, for unsupported rename or locking, unsupported `gitdir:` layouts and work past the limits: chosen.
- Q4 advisory locks on existing folders are compatible with the no-lock-files rule: yes.
- Approval: approved for implementation, including the `.benchhand/jobs/` root note.
