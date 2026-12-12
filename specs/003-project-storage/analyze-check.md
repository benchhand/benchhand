<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Analyze check: 003-project-storage

_Dated record of an earlier review. [ADR-0026](../../docs/adr/0026-threat-model.md) and the S2 spec cut supersede any lease, fence, pin, no-follow, private-mode (0600, 0700, umask), redaction or URL-userinfo-warning mechanism named below, and the spec, research and data model govern. The text stays as history._

Reviewer: GPT-6.2-sol, read-only (run `8810f26b`). The analyze fix pass applies the high and medium findings; lows go to the spec's review-low bead.

**Blocked.** The live graph matches the committed graph, but publication, collection, and recovery still have unresolved correctness gaps. Review only; no files or beads changed.

| ID | Severity | Where | Problem | Fix |
|---|---|---|---|---|
| C1 / T2 / S4 | High | `spec.md:453,609,642`; `research.md:156,465`; T042 | Recovery writes before checking main line and collisions. After commit, cancellation or disk-full cannot both leave the version unpublished and preserve it. Recovery also re-derives carried checks from staging and SQLite rather than persisting what was committed. | Check policy before recovery writes; define pre- and post-commit outcomes, persist recovery intent, and test retry after post-commit failure or DB loss. |
| C4 / T2 | High | `research.md:131-167,442`; T041 | Renaming `results/` does not stop a writer that already holds its directory handle. T041 only tests a fresh path lookup. | Make result admission and cutoff mutually exclusive; test a writer paused with an open handle. |
| S1 | High | `spec.md:635`; `research.md:442`; plan B3/B8 | The exhaustive safe-root list excludes required git metadata, managed files, logs, and state. Opening a root with no-follow only on its last component does not protect its ancestors. | Define explicit roots and exceptions, anchor the root walk, and test consumer adoption. |
| S2 / T3 | High | `research.md:139`; `spec.md:628`; T022/T028 | A rename and SQLite insert are described as one step. The cutoff can see a published result without its row, and the design doesn't state who is trusted to write the row. | Define the trust boundary and ordering; test a writer interrupted between the two operations. |
| S3 / T8 | High | `research.md:75-98`; T019 | A collector can scan before a copy reference lands, then check link count after publication drops the last pin. A durable reference can be missed. | Coordinate scanning, pin release, and deletion; force that exact ordering with SQLite unavailable. |
| S9 | Medium | `research.md:32-39`; T017 | The fallback marker coordinates participating publishers only; an empty target created after the existence check can still be replaced. | Use atomic no-replace or refuse where unavailable; test the fallback race. |
| S8 / T8 | Medium | `research.md:176`; `spec.md:560`; T012/T027 | A takeover can occur after the last renewal but before publication. The seal test only covers takeover before renewal. | Define how publication excludes a stale acquisition; test that interval. |
| S7 / T12 | Medium | `research.md:237-247`; T023 | `gitdir:` may select any readable directory with `HEAD`. File and size limits do not define the allowed target scope, and T023 doesn't test an out-of-scope target with valid metadata. | Define the supported worktree boundary and add that refusal case. |
| S5 / T12 | Medium | `spec.md:647`; T011 | FR-065 and T011 protect the log directory but do not cover log-file modes or credential/control-character handling in storage and job log output. | Specify and test those log guarantees separately from 011 audit. |
| T4 | High | T037/T043 | Both check audit on refusal, but neither asserts the expected provenance on refusal or provider reporting. | Assert the chain's expected stamp and provider behavior on each relevant outcome. |
| T5 / T10 | Medium | Graph T037/T043/T020; `analyze.md:56` | Gates close over their phases, but later work has no prerequisite on the previous owner stop. Analyze also claims a `staging_state()` swap that T019 explicitly removes; `bhn-l9w` tests caller ID, not a producer switch. | Enforce or document the owner-stop mechanism; align analyze and live criteria with the no-swap design. |
| Deferrals | Medium | `spec.md:472`; `plan.md:330-338`; `analyze.md:108-141` | FR-025 says “phase open,” but spec 48 (`bhn-n7f1`) already owns it in Phase 4. FR-004/014/037 name future work without recording the owning beads' acceptance obligations. | Name Phase 4 and spec 48; record the release and docset handoffs with specs 36/37. T020's producer-link deferral and M13's merge-time docs deferral have owners. |

**Checklist sample (8):** C2 → FR-027/029, C5 → FR-066, C6 → FR-050, and C7 → FR-059 pass. C1 → FR-060 and S1 → FR-063 are partial. S3 → FR-034/035 and S9 → FR-008 state the right guarantees, but the proposed implementations do not satisfy them.

**Graph:** 42 graph nodes + 4 enrolled beads = 46 open live children; 4 closed children excluded. All 224 edges and all graph-node acceptance criteria match live. T040 waits on 40 Phase 2 tasks including the jobs swap; T044 waits on both Phase 3 bodies and T040; T045 waits on all 45 other open children including the borrowed-root swap. `bd dep cycles`: none.

**Owner questions:** Approve whether a version becomes usable before its claim and checks land, and what a caller sees if a seal fails after that point. Confirm whether SQLite loss may force check reruns, and what worktree and resource limits should refuse otherwise valid work. These are user-visible decisions in FR-060/062/064 and R8, not wording changes.
