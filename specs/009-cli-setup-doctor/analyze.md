<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analyze: CLI, setup and doctor

**Spec:** [CLI, setup and doctor](spec.md) | **Date:** 2026-11-28 | **Molecule:** `bhn-mol-6pqx`, implement step
`bhn-mol-rk7c`

This pass applied the plan-level review ([critique](critique.md), [security review](security-review.md) and
the four checklists), the [task-level review](task-review.md) and the cross-spec ledger's 009 section. It
follows the owner's severity rule: every high and medium finding is fixed, and the one low finding is in bead
`bhn-obnl`. A second pass then applied the [analyze check](analyze-check.md) (section "Analyze check" below),
and spec 002's request from its own check (T4/T8).

## Findings

| Source | Severity | Disposition |
| --- | --- | --- |
| C1 build graph | High | Fixed. plan.md, Build order: each table is its own task with `related` leaves only, and the wheel smoke test moved to Distribution. Beads: `bhn-ikuf` links `bhn-rd74` and `bhn-j2yg`, not spec 010's epic; `bhn-j02u` moved under spec 42 (T1). The analyze check reopened the wheel move and the `bhn-j2yg` wait: see C1/T1 and C1/S1/T4 below. |
| C2 doctor fold and FreeCAD | High | Fixed. spec.md FR-022 (required checks only; all skipped is `unknown`), FR-028 (FreeCAD optional, warns naming `benchhand setup`), user stories and quickstart. Beads: `bhn-wh1k` `test_fold`, `bhn-mfw8`. |
| C3 exit mapping | Medium | Fixed. FR-006 (`infra.` first finding exits 2, no exit code field), FR-045. Bead `bhn-je3` links spec 010's `bhn-mh02`. |
| C4 debug job handle | Medium | Fixed. FR-048, research R10, plan B8. New bead `bhn-mol-rk7c.2` (the terminal result); `bhn-ne1a` compares a job's final result. |
| C5 pre-dispatch output and parity | Medium | Fixed. FR-064 (the output table), FR-007 (a location with no file or line), SC-007 (compared fields). Beads `bhn-x2rw`, `bhn-ne1a`. |
| C6 setup no-change and audit | Medium | Fixed. FR-032, FR-033 (the CLI retry), FR-070 (one entry per chained call), SC-012. Beads `bhn-wqqi`, `bhn-mol-rk7c.3`. |
| C7 provenance coverage | Medium | Fixed. FR-058. Stamp tests in `bhn-5z9q`, `bhn-95yf`, `bhn-wqqi`, `bhn-iby0`, `bhn-tkym`, `bhn-grp9` and `bhn-mol-rk7c.1`. |
| C8 task ownership | Medium | Fixed. plan.md, FRs by block; the warm contract in B11 only; B12 split by owner; FR-053. `bhn-vuf2` narrowed to the name rule; `bhn-f2gy` runs the Debian step. |
| C9 config and compile drift | Medium | Fixed. FR-063 (each file validated on its own), FR-043 and FR-056 (`RuleListCompile`). Beads `bhn-un52` (masked invalid value), `bhn-hge6`. |
| S1 project authority | High | Fixed. FR-061. Tests in `bhn-ikuf`: `test_project_only_manifest_location_not_handed_to_discovery`, `test_authorized_location_outside_root_refused`. |
| S2 consent binding | High | Fixed. FR-067. `bhn-yvp5` `test_plan_digest_binds` on the prompt and `--yes` paths; `bhn-eopi` carries the digest field. |
| S3 raw input in diagnostics | High | Fixed. FR-065, FR-007. `test_seeded_secret_absent` (`bhn-x2rw`), `test_doctor_secret_absent` (`bhn-cegg`), `test_debug_arguments_secret_absent` (`bhn-li5a`), `test_compile_diagnostic_hides_seeded_secret` (`bhn-iby0`). |
| S4 contained install | Medium | Fixed. FR-068. `bhn-unr7` cites spec 28's producer tests and runs `test_setup_freecad_download.py` in Phase 4. |
| S5 compiler paths and binary | Medium | Fixed. FR-069, FR-044. `bhn-iby0` `test_link_leaving_root_refused`, `test_untrusted_binary_refused`. |
| S6 probe budget | Medium | Fixed. FR-066, FR-023, SC-003. `bhn-cegg` `test_probe_allowlist`, `test_probe_timeout`, `test_probe_output_cap`; `bhn-1024` observes child processes. |
| S7 work limits | Medium | Fixed. FR-068, FR-069. `bhn-iby0` `test_list_count_limit`, `test_list_size_limit`, `test_compile_timeout_finding`; `bhn-unr7` cites spec 28's limit tests. |
| CHK, 13 failing items | Medium | Fixed. Each now passes, citing its FR (Checklists below). |
| T1 wheel swap holds a gate | High | Fixed. `bhn-j02u` moved under spec 42 (`bhn-x4uy`), Phase 7, linked `related` to `bhn-tkym`; no gate waits on it. The analyze check brought the Phase 3 smoke test back: see C1/T1 below. |
| T2 two owners of the mount | High | Fixed. `bhn-vuf2` keeps only FR-053's rule and its doctor finding, `related` to spec 010's `bhn-07u5`; `bhn-grp9` lands first because it doesn't need the finding. |
| T3 fake download step | High | Fixed. `bhn-unr7` runs the real spec 28 step over a controlled transport, then doctor. |
| T4 epic links | Medium | Fixed. Leaves: `bhn-c9p` (`bhn-hge6`), `bhn-9143` (`bhn-iby0`, `bhn-tkym`), `bhn-mh02` (`bhn-je3`), `bhn-rd74` and `bhn-j2yg` (`bhn-ikuf`), `bhn-zpcr`, `bhn-utti`, `bhn-itzf`, `bhn-wav`, `bhn-07u5`; `bhn-y6x2` links spec 24. `bhn-un52`'s link to `bhn-e1u0` is removed: the loader uses `platformdirs` for the configuration folder, and the helper covers state and cache folders. |
| T5 missing local waits | Medium | Fixed. `bhn-ne1a` waits on `bhn-xl9n`; `bhn-dgsa` waits on `bhn-x2a0` and `bhn-nxyx`. |
| T6 viewer, host and launcher swaps | Medium | Fixed in part, rest deferred. `bhn-ne1a` now verifies the real launcher, `env.doctor` registration and the shared binding. The viewer-cache and host checks are deferred to specs 39 and 41, Phase 6 for the host, which own those producers: their epics `bhn-u6x1` and `bhn-udyv` carry a handoff note naming the swap test. |
| T7 descriptor, budget and finaliser checks | Medium | Fixed. `bhn-ne1a` (generated annotations, over-budget refusal on both surfaces), `bhn-95yf` (`test_doctor_over_budget_refused`), `bhn-mol-rk7c.2` (stamped, audited job result through `bhn-zjg6`). `needs-011`. |
| T8 exit and stream rows | Medium | Fixed. `bhn-je3` covers every FR-006 row, first and later `infra.` findings, `bhn-mh02`'s boundary test and the two IR-085 regressions. `bhn-x2rw` `test_output_table` covers every FR-064 row. |
| T9 security gaps | Medium | Fixed. See S1, S3, S6 and S7. |
| T10 input reporting | Medium | Fixed. See C7; `bhn-grp9` and `bhn-mol-rk7c.1` link `bhn-itzf`. |
| T11 admin audit and plan binding | Medium | Fixed. `bhn-mol-rk7c.3` `test_admin_audit_matrix`; `bhn-yvp5` `test_plan_digest_binds`; `bhn-mol-rk7c.1` audits warm. |
| T12 shared FR gaps | Medium | Fixed. `bhn-mol-rk7c.3` covers the write allowlist, the help and fix inventory, the flag definitions and FR-061's lack of overrides. `bhn-8cz7` restores managed files. `bhn-xooa` shows a recorded decision, the default and the rigor. `bhn-y6x2` confines `docset preview`. |
| T13 fold verdicts and IR-164 | Medium | Fixed. `bhn-wh1k` `test_fold` with expected verdicts; `bhn-tkym` cites `bhn-9143` for SC-008; `bhn-he29` names the IR-164 cases. |
| T14 mixed tasks | Medium | Fixed. `bhn-6u5n` is the `env/warm` contract; `bhn-mol-rk7c.1` is the body and `doctor --warm`. `bhn-li5a` is synchronous dispatch; `bhn-mol-rk7c.2` handles jobs, and `bhn-ne1a` waits on it. |
| T15 vague criteria | Low | Deferred to `bhn-obnl`, a child of the spec epic `bhn-3muc`. The analyze check pinned its timing: see Gates/T15 below. |
| Ruling 1, gates per phase | n/a | Fixed. New gates `bhn-mol-rk7c.4` (Phase 2) and `bhn-mol-rk7c.5` (Phase 3); `bhn-nzsx` is the final Phase 4 gate and waits on every task. Each names its smoke command on a mktemp copy. |
| Ledger 004-M8 | n/a | Fixed. FR-062; `bhn-nxyx`. |
| Ledger 010-M4, 009-M3/Q1, 009-M14/Q2 | n/a | Fixed. FR-006, FR-045; `bhn-je3`. |
| Ledger 009-M4 | n/a | Fixed. FR-053; `bhn-vuf2`. |
| Ledger 009-M8/Q3 | n/a | Fixed. FR-048; `bhn-mol-rk7c.2`. |
| Ledger 002-M7 | n/a | Fixed. FR-043, FR-056; `bhn-hge6`. |

Counts: 38 rows. 36 are fixed, one is fixed in part with the rest deferred to the producer specs (T6), and
one low finding is in `bhn-obnl` (T15). None was rejected.

## Analyze check

The [analyze check](analyze-check.md) (GPT-6.2-sol) found the pass blocked. This second pass applies each high
and medium finding, and spec 002's request.

| Check finding | Severity | Disposition |
| --- | --- | --- |
| C1, T1 wheel timing | High | Fixed, by the lead's ruling: the approved plan builds and tests the wheel in Phase 3, and Phase 7 only publishes it, so no owner question. New Phase 3 task `bhn-mol-rk7c.6` builds the `benchhand-celcheck` wheel in CI and runs the install smoke test from it once per target; the Phase 3 gate `bhn-mol-rk7c.5` waits on it. spec.md FR-044 and Assumptions, research R9 ("The wheel in Phase 3"), plan.md B7. Publishing and the container-image run stay with spec 42's `bhn-j02u` (For other specs). |
| C1, S1, T4 Phase 3 settings task waits on Phase 4 | High | Fixed. `bhn-ikuf`'s tests are local to the loader's handoff, and its `related` edge to `bhn-j2yg` is removed. New Phase 4 swap `bhn-mol-rk7c.7` runs the authority rule at launch through spec 010's real discovery, with a location swapped to a link after loading. FR-061 splits the loader's part from discovery's; plan.md B12. The producer test belongs to spec 010 (For other specs). |
| C2, T13 FreeCAD cases overlap | High | Fixed. FR-028 lists six exclusive cases in order: unbuilt, none found, present but removed or unlisted, unlisted with `--allow-unsupported`, deprecated, supported. A present FreeCAD that isn't supported fails the check, never warns. `bhn-mfw8` `test_freecad_cases` takes one case each. |
| S2, T11 consent binding | High | Fixed. FR-067 binds the project root by its resolved path, and the approved plan shows the root, each destination, the branch and each download's URL and SHA-256. data-model.md adds `project_root`, `destination`, `branch` and the download's URL and SHA-256; research R8. `bhn-yvp5` (`test_plan_digest_binds` over a replaced root and each field, `test_plan_display_shows_effects`), `bhn-eopi` (the fields), `bhn-wqqi` (`--yes` prints the plan first). |
| T3, S4 download producer tests | High / Medium | Fixed on this side. FR-068 resolves the destination again at publication and keeps a working install through an interrupted run. `bhn-unr7` names the eleven spec 28 tests it cites and adds `test_publish_destination_link_refused`, `test_interrupted_publication_keeps_install` and `test_fetch_limit_isolated`. Spec 28 is not written, so its tasks must carry those names (For other specs). |
| C3, T8 Phase 3 gate waits on a Phase 4 test | Medium | Fixed. `bhn-je3` tests the `infra.` rule on a Phase 3 fixture (`test_infra_fixture_exits_2`), and its edge to `bhn-mh02` is removed. New Phase 4 swap `bhn-mol-rk7c.8` checks spec 010's real provider-start failure exits 2. plan.md B2 and B12. |
| C5, T8 stream rules disagree | Medium | Fixed. FR-064 holds for both modes; FR-008 and research R5 defer to it and state its exceptions: a usage error prints nothing on stdout, and an edge failure before dispatch prints only on stderr without `--json`. |
| C6, T11 and T12 audit and fix inventory | Medium | Fixed. FR-070's per-call, writable-log condition in `bhn-xooa` (`test_policy_audit_per_call`), `bhn-tkym` (`test_compile_audit_per_call`) and `bhn-wqqi`. `bhn-mol-rk7c.3` tests every fix against an approved inventory that includes R7's manual steps. |
| C7, T10 missing provenance | Medium | Fixed in part, rest deferred. The environment profile manifest in `bhn-iby0` and `bhn-tkym`; setup's managed-file sources in `bhn-wqqi`; spec 28's supported list in `bhn-mfw8` (`test_freecad_check_stamp`) and `bhn-unr7` (`test_setup_download_stamp`). The host swap is spec 41's, Phase 6, so its stamp test goes to spec 41's handoff (For other specs). |
| C8, T4, T14 B3 inventory and spec 24 handoff | Medium | Fixed on this side. plan.md B3 holds the three Phase 3 contracts; `env/warm` is B11's. `bhn-ne1a`'s `external_dependency` names the four spec 24 producer items it needs. Spec 24 is not written, so its tasks must carry them (For other specs). |
| S6, S7, T9 observation and budgets | Medium | Fixed. research R13 and `bhn-1024` trace the whole process tree under `strace -f`, with transient writes and every send caught, and injected probes that prove the observer. FR-068 names the download bounds; FR-069 bounds the walk (10,000 entries, 32 levels, no directory link) and the list count, and defers the per-list source, the 10-second compile and the tool output to spec 002's FR-048. That drops this spec's 1 MiB list bound, which spec 002's 256 KiB bound already overrides. `bhn-iby0` names a test per bound. The numbers are unvalidated estimates (Owner questions). |
| Gates, T15 gate chain and low timing | Medium / Low | Fixed. `bhn-mol-rk7c.5` waits on `bhn-mol-rk7c.4` through `blocks` and says so in its criteria. T15: `bhn-obnl` is under the spec epic `bhn-3muc`, as corrected above; it carries `phase=2` and a timing line, and `bhn-x2a0`, `bhn-nxyx`, `bhn-n48f` and `bhn-xl9n` wait on it through `blocks`. |
| Checklist sample, five partial | Medium | Fixed. api-contract CHK006, cli-operations CHK002 and CHK008, security CHK003 and CHK006 are re-marked pass, each citing the fix above. |
| Spec 002's check, T4/T8 | Medium | Fixed on this side. FR-043 says no CLI command compiles a project's own lists: the host compiles them into `.benchhand/rules/`, and `rules compile` refuses a `design/rules/` root with `rules.compile.project_list`. Owner decision Q6 later removed that refusal. FR-044 takes the lead's lookup ruling for 002: the installed wheel first, a repository build only when selected with `BENCHHAND_CELCHECK` or a dev setting. `bhn-iby0` and `bhn-tkym` separate the provider's bundles beside its lists (002 FR-013) from the host's project compile, and select the repository build explicitly. |

Counts: 14 rows. 10 are fixed, and 4 are fixed on this side with the other spec's part listed under For other
specs (T3/S4, C7, C8, spec 002's T4/T8). The low part of Gates/T15 is in `bhn-obnl`. None was rejected.

## For other specs

- **Spec 002** (`bhn-r94l`). The lead's 002 rulings that this spec now relies on: (1) 009 FR-043 says no CLI
  command compiles a project's own lists, and `rules compile` refuses a root under `design/rules/` with
  `rules.compile.project_list`; 002 FR-041 and its Phase note can cite that. Superseded by owner decision Q6
  below: the command now runs the host's compile on a project's lists. (2) 009 FR-044 follows the tool
  lookup ruling, with explicit selection through `BENCHHAND_CELCHECK`. (3) 009 FR-069 now defers each list's
  bound to 002 FR-048, whose 256 KiB source bound replaces 009's 1 MiB. (4) 002's "distribution ships the
  wheel" should read: 009 builds and smoke-tests the wheel in Phase 3 CI (`bhn-mol-rk7c.6`), and spec 42
  publishes it in Phase 7.
- **Spec 42** (`bhn-x4uy`). `bhn-j02u` overlaps 009's new Phase 3 task `bhn-mol-rk7c.6`. Narrow it to the
  published wheel and to the same smoke test in the container image, both in Phase 7, as the lead's C1/T1
  ruling places them.
- **Spec 010** (`bhn-cy83`). `bhn-j2yg`'s criteria test unauthorized registration, but not authorized
  locations at launch. Add a producer test that resolves each authorized location again at launch and
  refuses one that leaves its root through `..` or a link swapped in after loading. 009's `bhn-mol-rk7c.7`
  checks the rule end to end. `bhn-mh02` should name the `infra.` code of a provider-start failure, which
  009's `bhn-mol-rk7c.8` asserts.
- **Spec 28** (`bhn-ynwu`, not written). Its download tasks must carry the producer tests that `bhn-unr7`
  names (`test_select_platform_version` to `test_interrupted_publish_keeps_install`), FR-068's publication
  rules, and its default bounds as unvalidated estimates: 30 minutes, 2 GiB fetched, 8 GiB and 200,000
  entries extracted.
- **Spec 24** (`bhn-3ca0`, not written). A handoff bead like `bhn-3ca0.1` should name the four producer items
  that `bhn-ne1a` needs: the server entry that `benchhand mcp` hands to, a scripted MCP client fixture,
  `env.doctor` registered from its descriptor, and the in-process binding that `debug call` and the
  read-only subcommands use (ledger 009-M13).
- **Spec 41** (`bhn-udyv`). The host-check swap note on the epic should also name a stamp test: the host
  check reports each host configuration file it reads under its named root (009 FR-058; check C7).

## Checklists

| Checklist | Before: pass / fail | After: pass / fail |
| --- | --- | --- |
| requirements.md | 16 / 0 | 16 / 0 |
| api-contract.md | 5 / 3 | 8 / 0 |
| cli-operations.md | 5 / 4 | 9 / 0 |
| security.md | 2 / 6 | 8 / 0 |
| Total | 28 / 13 | 41 / 0 |

No item fails, so none needs a deferral. The analyze check's sample of eight found five partial: api-contract
CHK006, cli-operations CHK002 and CHK008, security CHK003 and CHK006. Each is re-marked pass in its checklist,
citing this pass's fix, so the totals stay 41 / 0.

## Coverage

Every FR maps to at least one task. Producer-owned parts name the spec that owns them.

| FR | Tasks |
| --- | --- |
| FR-001 | `bhn-dj6m`, `bhn-rs52` |
| FR-002 | `bhn-mol-rk7c.3` |
| FR-003 | `bhn-n48f`, `bhn-ne1a`; `serve` and `install` under specs 38 and 41 |
| FR-004 | `bhn-dj6m` |
| FR-005, FR-006 | `bhn-je3`, `bhn-mol-rk7c.8` |
| FR-007 | `bhn-x2rw`, `bhn-un52` |
| FR-008, FR-009 | `bhn-x2rw` |
| FR-010 | `bhn-mol-rk7c.3`, `bhn-cegg` |
| FR-011, FR-013 to FR-015 | `bhn-5z9q` |
| FR-012 | `bhn-dj6m`, `bhn-mol-rk7c.3` |
| FR-016 | `bhn-mol-rk7c.3` |
| FR-017 | `bhn-2dm` |
| FR-018 | `bhn-dj6m` |
| FR-019 | `bhn-cegg`, `bhn-grp9`, `bhn-f2gy`, `bhn-mfw8`, `bhn-he29`; viewer and host checks under specs 39 and 41 |
| FR-020, FR-021 | `bhn-wh1k`, `bhn-cegg` |
| FR-022 | `bhn-wh1k` |
| FR-023 | `bhn-1024` |
| FR-024 | `bhn-6u5n`, `bhn-mol-rk7c.1` |
| FR-025 | `bhn-cegg`, `bhn-he29` |
| FR-026 | `bhn-95yf` |
| FR-027 | `bhn-5gaq` |
| FR-028, FR-029 | `bhn-mfw8` |
| FR-030 | `bhn-cegg` |
| FR-031 | `bhn-95yf` |
| FR-032, FR-033 | `bhn-yvp5`, `bhn-wqqi` |
| FR-034 | `bhn-unr7` |
| FR-035 | `bhn-yvp5`, `bhn-unr7` |
| FR-036 | `bhn-grp9` |
| FR-037 | `bhn-f2gy` |
| FR-038 | `bhn-wqqi` |
| FR-039 | `bhn-8cz7` |
| FR-040 to FR-042 | `bhn-xooa` |
| FR-043 to FR-045 | `bhn-iby0`, `bhn-tkym`, `bhn-mol-rk7c.6` |
| FR-046, FR-047 | `bhn-li5a` |
| FR-048 | `bhn-mol-rk7c.2`, `bhn-ne1a` |
| FR-049 to FR-051 | `bhn-y6x2` |
| FR-052 | spec 010's `bhn-07u5` |
| FR-053 | `bhn-vuf2` |
| FR-054 to FR-057 | `bhn-5gaq`, `bhn-eopi`, `bhn-hge6`, `bhn-6u5n` |
| FR-058 | `bhn-5z9q`, `bhn-95yf`, `bhn-wqqi`, `bhn-iby0`, `bhn-tkym`, `bhn-grp9`, `bhn-mol-rk7c.1` |
| FR-059 | `bhn-x2rw` |
| FR-060 | `bhn-rs52` |
| FR-061 | `bhn-un52`, `bhn-ikuf`, `bhn-mol-rk7c.7` |
| FR-062 | `bhn-qp88`, `bhn-x2a0`, `bhn-nxyx`, `bhn-ikuf` |
| FR-063 | `bhn-un52` |
| FR-064 | `bhn-x2rw` |
| FR-065 | `bhn-x2rw`, `bhn-cegg` |
| FR-066 | `bhn-cegg`, `bhn-1024` |
| FR-067 | `bhn-eopi`, `bhn-yvp5`, `bhn-wqqi` |
| FR-068 | `bhn-unr7` |
| FR-069 | `bhn-iby0` |
| FR-070 | `bhn-mol-rk7c.3`, `bhn-wqqi`, `bhn-xooa`, `bhn-tkym`, `bhn-mol-rk7c.1` |

## The task graph

The implement step has 43 children: the 38 task beads that remain after `bhn-j02u` left for spec 42, and five
new beads, `bhn-mol-rk7c.1` to `bhn-mol-rk7c.5`. The three gates wait through `blocks` on their phase's tasks;
`bhn-nzsx` waits on all 42 others. `tasks.graph.json` was regenerated from `bd list --parent bhn-mol-rk7c
--json`: 40 nodes, with the three enrolled beads `bhn-je3`, `bhn-x2rw` and `bhn-2dm` named by id, and 211
edges. A script then compared its nodes and edges with the live beads, and found no difference. `bd dep cycles`
reports no cycle. The low-findings bead `bhn-obnl` is a child of the spec epic `bhn-3muc`, not of the implement
step, so the graph leaves it out.

After the second pass the implement step has 46 children: the three new beads `bhn-mol-rk7c.6` (Phase 3) and
`bhn-mol-rk7c.7` and `.8` (Phase 4) join. The Phase 3 gate also waits on `bhn-mol-rk7c.4` and `.6`, and
`bhn-nzsx` waits on all 45 others. Four tasks wait on `bhn-obnl`. `tasks.graph.json` was regenerated from the
live beads: 43 nodes, with the three enrolled beads named by id, and 225 edges. A script compared its nodes and
edges with `bd list --parent bhn-mol-rk7c --json` and found no difference. The edge changes against the first
pass are exactly the 16 added and 2 removed edges this pass made. `bd dep cycles` reports no cycle.

## needs-011

Spec 011's second fix pass is changing these. The tasks follow 011's current FRs, and the lead reconciles them.

- The finaliser signature: `bhn-mol-rk7c.2` finalises a job's result through `bhn-zjg6`.
- The wire-size bound and argument budget: the over-budget refusals in `bhn-95yf` and `bhn-ne1a`.
- The audit job id: `bhn-mol-rk7c.2` asserts the job's audit entry carries it.

## Owner questions

The first pass recorded none here, and the analyze check showed that was wrong: these calls change what a user
sees or can do. Each is written into the spec as recommended, and each needs the owner's confirmation.

1. **Doctor readiness** (FR-022, FR-028). The report folds required checks only, and all skipped is
   `unknown`. A FreeCAD that is present but removed or unlisted fails its check; none found only warns. FreeCAD
   is optional, so neither changes the report's status. Recommendation: confirm.
2. **CLI streams and the setup retry** (FR-064, FR-008, FR-033). A usage error prints nothing on stdout, even
   with `--json`. An edge failure before dispatch prints an envelope only with `--json`. Without a terminal,
   `setup` refuses and names `benchhand setup --yes`. Recommendation: confirm; scripts get one rule per row.
3. **Resource caps** (FR-066, FR-068, FR-069). Probes get 5 seconds and 64 KiB. `rules compile` walks at most
   10,000 entries and 32 levels, and compiles at most 256 lists. The FreeCAD download gets 30 minutes, 2 GiB
   fetched, and 8 GiB and 200,000 entries extracted. All are unvalidated estimates with no setting in the first
   version. Recommendation: confirm as defaults. Measure them at the Phase 3 review and when spec 28's download
   lands in Phase 4.
4. **Setup re-review** (FR-067). A plan that changed between review and apply, including a replaced project
   folder, is refused with `setup.plan_changed` and the new plan, even with `--yes`; the user runs setup again.
   The plan shows the root, destinations, branch, and each download's URL and SHA-256. Recommendation: confirm;
   the refusal is the safeguard.
5. **Provider authorization** (FR-061). A project's `benchhand.toml` selects among the providers the user
   authorized. It never registers a manifest location: the user adds that to the user's file. Recommendation: confirm; the alternative lets a
   cloned project start code.
6. **`rules compile` on a project's lists** (FR-043). It refuses a `design/rules/` root with
   `rules.compile.project_list` rather than compiling into `.benchhand/rules/`. Recommendation: confirm, so a
   project list has one compile path, the host's.

The Phase 3 wheel smoke test is not a question: the lead ruled that it stays in Phase 3, as the approved plan
places it.

## Owner decisions

Recorded from the Plannotator Inbox reply `msg_01M8JM09P9ZTKBQ7B5S5PGW0FB`, 2026-11-28. The owner approved this spec for implementation.

- Q1 doctor readiness rules: confirmed.
- Q2 CLI output rules: confirmed.
- Q3 resource caps: confirmed; under the owner's later answers they become tuneable (see 004 Q1).
- Q4 `setup.plan_changed` refusal: confirmed.
- Q5 a project's `benchhand.toml` only chooses among authorized providers: confirmed.
- Q6 `benchhand rules compile` on a project's `design/rules/`: **changed by the owner**: the CLI compiles project lists too, through the host's compile path (spec 002). The `rules.compile.project_list` refusal is removed. Applied in FR-002, FR-043, FR-069, SC-008, User Story 6 (scenario 5), data-model `RulesCompileInput`, research R9, plan and quickstart. Beads `bhn-iby0` and `bhn-tkym` test that the command's bundles and MACs equal a host load's, byte for byte.
- Approval: approved for implementation.
- Owner direction for every spec's limits: tuneable, configurable per project and through the CLI, and re-verified later. 009 owns the registry (design read-back pending in `msg_01M8JM24A8XJTV534E64ERQK26`).

### Owner decisions: applied (2026-11-29)

Recorded from the Plannotator Inbox reply `msg_01M8KDKC7846J17BX5HXGJJ69C`, which confirmed the registry design
and added `benchhand provider trust`.

- Tunable limits: [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md) records the design and the
  library choice (`tomllib` and pydantic to read, `tomlkit` to write, `platformdirs` for the user file;
  pydantic-settings rejected for losing provenance). Applied in FR-061, FR-071 to FR-077, SC-013, data-model
  (configuration rules, `Limit list`, `LimitEntry`, `LimitValue`), plan (B13, contracts 6), research R6 and
  R16, and quickstart scenario 2a. Bead `bhn-3muc.1` re-verifies the values.
- Lead, 2026-11-29, confirmed by the supervisor: the ceiling binds every layer, the user's file and
  `config set` included (FR-073). The first rule for a project's values, `project_settable`, was replaced
  under the review rulings below.
- `benchhand provider trust <location>`: FR-001, FR-002, FR-054, FR-078, SC-014, data-model `Provider trust`,
  plan (B14, contracts 7), research R17 and quickstart scenario 11. Spec 010 owns the manifest identity read
  and the fix line (its FR-045 and FR-074).
- Task beads: B13 and B14 under the implement step `bhn-mol-rk7c`, listed in `tasks.graph.json` as T047 to
  T056 (`bhn-5gsb`, `bhn-9ljy`, `bhn-ut5o`, `bhn-j4lx`, `bhn-rftr`, `bhn-4fhw`, `bhn-do6n`, `bhn-ektj`,
  `bhn-tmul`, `bhn-kfd6`).
- For the owner: the starting ceilings follow one rule, 16 times the default and 256 for a depth, which the
  owner hasn't seen yet (ADR-0024, decision 7).

### Review of the owner-decisions branch: applied (2026-11-29)

An independent review found the branch not ready. The lead ruled on each high and medium finding:

- **High, trust named a path, not the bytes reviewed.** `provider trust` now writes a pinned entry, the
  location and the SHA-256 the user saw. Launch and `doctor` refuse a manifest whose bytes differ with
  `provider.trust_stale`, whose fix runs the command again. Applied in FR-078, SC-014, data-model
  (`ProviderTrustResult`), research R17 and quickstart 11, and spec 010's FR-045, FR-046 and FR-074. Beads
  `bhn-kfd6` and `bhn-w043` each test a change to the manifest after confirmation, then a launch.
- **High, a project could raise safety caps.** `project_may_raise` replaces `project_settable`. A project's
  file may lower any limit and may raise only the entries marked, all of them retention or text lengths.
  Applied in ADR-0024 decisions 2 and 5, FR-071, FR-074, FR-075, data-model, research R16, quickstart 2a, and
  every spec's limits table. None of this spec's limits may be raised by a project.
- **Medium, MCP.** An MCP caller can't pass a limit per call. A `--limit` on the user's own `benchhand mcp`
  launch applies to that server. ADR-0024 decision 3 and FR-072.
- **Medium, the YAML alias bound.** Specs 005 and 007 each keep their approved value as their own entry,
  `record.yaml_aliases` (100) and `evidence.yaml_aliases` (1,000), and the shared reader takes the bound
  from its caller.
- **Medium, the trust command's dependency.** `bhn-kfd6` uses spec 010's manifest identity read, `bhn-w043`,
  in another spec. By the ledger rule it has a `related` edge to it and the `external_dependency` note
  "spec 010 (bhn-cy83): manifest identity read and pin check bhn-w043 (010 FR-074)".
- **Low, tomlkit layout.** tomlkit can move an array-of-tables subtable that a file writes out of order when
  it rewrites the file (ADR-0024, decision 1). Under the owner's rule for low findings it isn't fixed here.
  It is one acceptance line in `bhn-obnl`, for the writer `bhn-j4lx`, which now waits on that bead.
