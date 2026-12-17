<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analyze: CEL rules pipeline

- **Date**: 2026-11-28
- **Inputs**: `checklists/`, `critique.md` (C1 to C11), `security-review.md` (S1 to S5), `task-review.md` (T1 to
  T11), the cross-spec ledger's 002 items, and spec 011 at `9fee8f37`.
- **Severity rule**: every high and medium finding is fixed in this pass. The low findings are in one bead,
  `bhn-4lww` ("002 low review findings").
- **Analyze step**: `bhn-mol-u57`, left open for the lead's review and the approval gate `bhn-mol-qo1`.
- **Fix pass 2**: the GPT-6.2-sol analyze check (`analyze-check.md`, verdict blocked) is applied below, under
  "Analyze check".

## Findings

| Source | Severity | Disposition |
| --- | --- | --- |
| C1 | High | Fixed in the spec (FR-013, FR-020, FR-039, FR-040, US3, Key Entities, Clarifications) and the plan (B6, M5, conformance item 3, Constitution VI). Also data-model "Rules bundle", quickstart 6, tasks `bhn-c9p`, `bhn-17h`, `bhn-9143` and `bhn-jyf5`, and the new swap `bhn-mol-s83.3` |
| C2 | High | Fixed: FR-036; task `bhn-be0` |
| C3 | Medium | Fixed: FR-027, Assumptions; task `bhn-fam2` (two-variable case) |
| C4 | Medium | Fixed: FR-031 (guard positions, own-path rule, shared case file); tasks `bhn-63b`, `bhn-rzqg` |
| C5 | Medium | Fixed in the graph: `bhn-c9p` has no prerequisite; `bhn-efb0` is off the B8 path; fixture conformance (`bhn-e0w`), shipped-flow cross-check (`bhn-w1cf`) and stand-in removal (`bhn-2mqq`) are separate tasks |
| C6 | Medium | Fixed: FR-044 (002-Q2: condition-and-message pairs, canonical units, dimension check and four outcomes); plan B10; research R17; task `bhn-fale` |
| C7 | Medium | Fixed: FR-050; plan conformance item 8; data-model `RuleLoadReport`; task `bhn-jyf5` |
| C8 | Low | Fixed through T5: `bhn-b52q` runs the built loader on a record copy with a project list |
| C9 | Low | Low bead `bhn-4lww` |
| C10 | Medium | Fixed: FR-051; data-model finding codes; task `bhn-fam2` |
| C11 | Medium | Fixed: FR-030; tasks `bhn-jyf5`, `bhn-2mqq` (both merge cases) |
| S1 | High | Fixed: FR-045, FR-024; data-model judge order; tasks `bhn-4e7v`, `bhn-c9p` |
| S2 | High | Fixed: FR-046; tasks `bhn-17h`, `bhn-4e7v`, `bhn-9143` |
| S3 | High | Fixed: FR-047; research R11; task `bhn-9143`; Phase 3 swap `bhn-mol-s83.4` |
| S4 | Medium | Fixed: FR-048, which defers evaluation cost bounds and states the exposure boundary; tasks `bhn-17h`, `bhn-4e7v`, `bhn-9143` |
| S5 | Medium | Fixed: FR-049; tasks `bhn-2f3`, `bhn-9143`, `bhn-jyf5` |
| T1 | High | Fixed: `bhn-4e7v` (`test_project_untrusted_bundle`, `test_project_cache_hit`, `test_wrong_list`, `test_malformed`) |
| T2 | High | Fixed: `bhn-17h`, `bhn-4e7v`, `bhn-9143` (confinement at both boundaries, same bytes, whole publish, protected files unchanged) |
| T3 | High | Fixed: `bhn-9143`, `bhn-jyf5`, `bhn-2f3` (tool origin, launch, bounds, secrets, escaped explanations); FR-048 settles evaluation exposure |
| T4 | High | Fixed on 002's side: `bhn-9143`, `bhn-jyf5`; `related` edges `bhn-9143` to 009's `bhn-iby0` and `bhn-tkym` with an `external_dependency` note. The 009 bead text is a line under "For other specs" |
| T5 | High | Fixed: `bhn-b52q` blocks on all five swaps and the project-list swap, and names its smoke command. Phase 3 gate `bhn-mol-s83.5` waits on the Phase 3 swap. No deferral: scoped approvals are Phase 2 (`docs/design-plan.md`, Steps) |
| T6 | Medium | Fixed: `bhn-be0` waits on `bhn-eosu`, `bhn-fdu` and `bhn-2f3`, not `bhn-6dy`; `bhn-e0w` split into `bhn-e0w` (case sets), `bhn-mol-s83.1` (cel-spec suite) and `bhn-mol-s83.2` (extension proofs) |
| T7 | Medium | Fixed: edges `bhn-rzqg` after `bhn-17h`, `bhn-63b` after `bhn-fam2`, `bhn-wht9` after `bhn-fdu` and `bhn-2f3` |
| T8 | Medium | Fixed on 002's side: `bhn-fale` related to `bhn-zgcd` with its note and a part-contract assertion; `bhn-2mqq` asserts both merge cases. The 005 and 001 bead texts are lines under "For other specs" |
| T9 | Medium | Fixed: `bhn-efb0` names `related` only; `bhn-9143` notes that `bhn-jg26` is coordination; new swaps `bhn-mol-s83.3` (001 loader) and `bhn-mol-s83.4` (distribution wheel, Phase 3) |
| T10 | Medium | Fixed: enumerated cases in `bhn-qem`, `bhn-63b`, `bhn-4e7v`, `bhn-jyf5`, `bhn-6dy`, `bhn-e0w`, `bhn-2f3`, `bhn-17h`, `bhn-9143`; the FR and SC gaps it lists are covered there |
| T11 | Low | Low bead `bhn-4lww` |
| Ledger 002-M4, 002-M8, 007-M5 | Medium | Fixed: FR-027, Assumptions (records and dependencies) |
| Ledger 002-M9 | Medium | Fixed: FR-030 |
| Ledger 002-M10, 002-Q2 | Medium | Fixed: FR-044 |
| Ledger 002-Q1 | Lead decision | Applied: FR-013, FR-020, FR-039, FR-040 |

Counts: 30 fixed (25 review findings and 5 ledger items), 2 in the low bead, 0 deferred, 0 rejected.

### Decisions taken here

- **Project cache trust (S1).** The host keeps an HMAC-SHA256 of each project bundle it writes, under a per-user
  key outside every project, in benchhand's user state folder. A bundle without a MAC that verifies is
  `untrusted` and is compiled again. benchhand's and a provider's bundles are trusted through their installed
  distributions.
- **Same bytes (S2).** The host reads a project list once and passes the bytes on standard input. The tool
  writes the bundle to a temporary file and renames it into place.
- **Trusted tool (S3).** The tool comes from the installed `benchhand-celcheck` distribution, or from a
  development build only when it is explicitly selected (superseded by the lead's tool-lookup ruling below). The
  loaded project, the working folder and `PATH` are never searched.
- **Bounds (S4).** A source may hold 256 KiB, and a bundle, manifest or descriptor set 4 MiB. JSON depth stops
  at 64, and expression depth at the CEL parser's own 32 (superseded by bead bhn-ronp; history: expression depth
  stopped at 64). A compile gets 10 s, with 1 MiB of output and 64 KiB of error stream kept. These
  are defaults since the analyze check (FR-052). The activation bounds are spec 001's (`bhn-jg26`). Evaluation
  cost bounds are deferred under `cel-evaluation-cost` until a spec accepts a rule or an activation from a
  less-trusted party.
- **Explanations (S5).** These are authored text that may show values on purpose. Each is bounded to 1 KiB,
  with its control characters escaped. The analyze check extended this to one authored-text policy (FR-049).
- **Design-parameter dimensions (C6).** A load-time check over the checked expression refuses a comparison,
  sum or difference of two parameters of different dimensions.

## Analyze check

The check's findings, each with its disposition. Every high and medium finding is fixed in this pass.

| Check finding | Severity | Disposition |
| --- | --- | --- |
| C1 / S1 | High | Fixed. FR-040 lists every write: the bundle and its MAC under `.benchhand/rules/`, and the user's key when none exists. FR-012 and data-model `CompiledRuleList.file` make the list's path relative to its origin's root. FR-024 gives `untrusted`, `malformed` and `wrong_list` their own reasons. FR-045 lists the five checks made before any payload is deserialized; a payload that then isn't a `CheckedExpr` is `malformed`. Data-model judge order and research R12 follow. Tasks `bhn-4e7v` (`test_check_order`, `test_wrong_list`, `test_malformed`), `bhn-17h`, `bhn-c9p` |
| S2 / T2 | High | Fixed. FR-046 publishes relative to the confined open destination folder. `bhn-17h` and `bhn-9143` (`test_publish_folder_swap`) swap the destination folder for a link at publish; `bhn-9143` and `bhn-jyf5` hold a released-output fixture byte-identical |
| S3 / T3 | High | Fixed by the lead's tool-lookup ruling: FR-047, FR-052, research R11, plan B6. A development build runs only when `BENCHHAND_CELCHECK` or the user's `celcheck_path` selects it, and otherwise the result is `infra.celcheck.missing`. `bhn-9143` `test_tool_origin` proves a checkout build isn't found without the selection; `bhn-mol-s83.4` names the unset variable |
| T4 / T8 | High / Medium | Fixed on 002's side: FR-041 splits the compile's callers by origin (CI, a provider's author, the host). `bhn-kgd1` records 002-Q1, the scope file and `cel-evaluation-cost` in ADR-0020's open items. The 009, 005 and 001 bead texts are lines under "For other specs" |
| C7 | Medium | Fixed: FR-046 and FR-050 read each input once through spec 011's step-interface handle (its FR-065) and evaluate only those bytes, so the stamp covers what was read, a refused load included. The user's key isn't an input. Plan conformance item 8; `bhn-jyf5` `test_reads_through_opener`. needs-011 item 2 |
| S4 / T3 | Medium / High | Fixed. FR-048 stops a compile whose output passes its bound, with `cel.limit.exceeded`, no MAC and no evaluation, and cuts the error stream. `bhn-4e7v` and `bhn-17h` add an oversized descriptor set; `bhn-9143` `test_tool_bounds` covers output overflow. Evaluation cost: deferred by the lead's ruling under the open question `cel-evaluation-cost`, to the spec that first admits a less-trusted rule or activation. No phase of the design plan holds one yet, so no bead can carry it; FR-048 states that a trusted rule can still stall a load |
| S5 | Medium | Fixed: FR-049 sets one policy for authored text. An explanation may show a value it reads on purpose, the one documented interpolation. A design-parameter message is a literal, and its finding names parameters but never their values. Both are bounded and escaped, and no contract a scope reads may hold a credential. `bhn-jyf5` `test_finding_secrets` and `bhn-fale` `test_rule_false_text` test the two paths |
| T5 / C8 | High / Low | Fixed: `bhn-b52q`'s description now matches its acceptance (the smoke command, spec 001's loader, `docs/phases/phase-2.md`, every stub bead with its status). It blocks on `bhn-4lww` |
| T10 | Medium | Fixed: `bhn-e0w` runs the four SC-001 cases in every shipped scope. `bhn-4e7v` `test_refusal_messages` covers every bundle refusal and the descriptor-set refusal for benchhand and a provider. SC-003 now names reinstalling benchhand for the descriptor set, because `benchhand rules compile` can't repair an installed file (FR-024) |
| Graph | n/a | Fixed: `tasks.graph.json` is regenerated and holds the four `related` edges of `bhn-4lww`. C9/T11 now gate Phase 2 through `bhn-b52q`. IR-043's deferral names check orchestration's Phase 4 (Assumptions) |

Counts: 10 fixed, one of them with the evaluation cost part deferred by the lead's ruling. No finding is
rejected. The check raised no new low, so `bhn-4lww` is unchanged apart from its gate edge.

### Lead technical decisions (analyze check)

- **HMAC.** Keep it. It detects a copied or stale cache, not another process running as the same user. A
  missing or copied key means the bundle is compiled again; when the user state can't be written, the list is
  compiled at every load with the warning `cel.bundle.key_unavailable` (FR-040, FR-045).
- **Tool lookup.** The installed wheel first. A source checkout is used only when `BENCHHAND_CELCHECK` or the
  user's `celcheck_path` selects it; otherwise `infra.celcheck.missing` (FR-047, FR-052).
- **Limits.** The numbers stay as defaults, settable in the host configuration, and are unvalidated estimates
  that the Phase 2 gate `bhn-b52q` measures (FR-048, FR-052).
- **Evaluation cost.** Deferred to the spec that first admits less-trusted rules or inputs, under the open
  question `cel-evaluation-cost`, the name spec 001 uses (FR-048; 001 FR-063 and research R18).
- **Other specs' beads.** 009, 005 and 001 get lines under "For other specs"; their beads are not edited here.

Decided here, under those rulings:

- The host configuration is the `cel` table of the user's `benchhand.toml`, shape `Cel.Settings.CelSettings`,
  added to B1 as an additive contract. A project's file can't set it, because a project can't raise its own
  bounds or pick its compiler (FR-052).
- `BENCHHAND_CELCHECK` wins over `celcheck_path`. A selected path must be absolute, a regular file and outside
  the loaded project.
- The key is 32 random bytes at `cel/bundle.key` in the user state folder, mode `0600` (data-model).
- An oversized project bundle is compiled again with the reason `malformed`; no new reason is added.
- A compile stopped for time or output writes no MAC, so a bundle the tool published anyway is `untrusted` next
  time.

## Checklists

| Checklist | Before (pass / fail) | After (pass / fail) |
| --- | --- | --- |
| `requirements.md` | 16 / 0 | 16 / 0 |
| `api-contract.md` | 5 / 5 | 9 / 1 |
| `cel-semantics.md` | 6 / 4 | 10 / 0 |
| `security.md` | 4 / 6 | 10 / 0 |
| Total | 31 / 15 | 45 / 1 |

The one failing item, api-contract CHK010, is C9. It is deferred within Phase 2 to `bhn-4lww`. `bhn-4lww` resolved it: US2 scenario 4 is reworded and CHK010 is re-marked pass.

The analyze check sampled eight items it read as passed. Four were partial: api-contract CHK008 and CHK009, and
security CHK006 and CHK008. Each is fixed and re-marked pass with the FR that now covers it, and security CHK009
and CHK010 gained notes for S5 and S2. The counts don't change.

## Coverage

| FR | Tasks |
| --- | --- |
| FR-001, FR-003, FR-004, FR-014 | `bhn-qem` |
| FR-002 | `bhn-eosu`, `bhn-efb0` |
| FR-005 | `bhn-qem`, `bhn-5hf` |
| FR-006, FR-007 | `bhn-5hf`, `bhn-8un` |
| FR-008 | `bhn-8un`, `bhn-mol-s83.2` |
| FR-009, FR-010 | `bhn-nsw`, `bhn-fdu`, `bhn-2f3`, `bhn-wht9` |
| FR-011 | `bhn-c9p` |
| FR-012 | `bhn-c9p`, `bhn-17h` |
| FR-013 | `bhn-c9p`, `bhn-17h`, `bhn-9143` |
| FR-015, FR-016 | `bhn-2tgs`, `bhn-fdu` |
| FR-017, FR-018, FR-019 | `bhn-z86` |
| FR-020 | `bhn-17h` |
| FR-021, FR-032, FR-033 | `bhn-6dy` |
| FR-022 | `bhn-2f3`, `bhn-9143` |
| FR-023, FR-038 | `bhn-2f3`, `bhn-fdu` |
| FR-024, FR-039 | `bhn-4e7v` |
| FR-025 | `bhn-4e7v`, `bhn-jyf5` |
| FR-026 | `bhn-2f3`, `bhn-uhkx` |
| FR-027, FR-028, FR-051 | `bhn-fam2` |
| FR-029 | `bhn-jyf5` |
| FR-030 | `bhn-jyf5`, `bhn-2mqq` |
| FR-031 | `bhn-63b`, `bhn-rzqg` |
| FR-034 | `bhn-2mqq` |
| FR-035 | `bhn-e0w` |
| FR-036 | `bhn-be0`, `bhn-w1cf` |
| FR-037 | `bhn-mol-s83.1` |
| FR-040 | `bhn-9143`, `bhn-mol-s83.3` |
| FR-041 | `bhn-9143`, `bhn-17h` |
| FR-042 | `bhn-mol-s83.2` |
| FR-043 | `bhn-qem`, `bhn-c9p` |
| FR-044 | `bhn-fale` |
| FR-045 | `bhn-4e7v`, `bhn-c9p`, `bhn-9143` |
| FR-046, FR-048 | `bhn-17h`, `bhn-4e7v`, `bhn-9143`, `bhn-jyf5` (FR-046) |
| FR-047 | `bhn-9143`, `bhn-mol-s83.4` |
| FR-049 | `bhn-2f3`, `bhn-9143`, `bhn-jyf5`, `bhn-fale` |
| FR-050 | `bhn-jyf5` |
| FR-052 | `bhn-c9p`, `bhn-4e7v`, `bhn-9143` |

`bhn-kgd1` carries ledger 002-M12. The gates are `bhn-b52q` (Phase 2) and `bhn-mol-s83.5` (Phase 3).

## Task graph

- **New tasks**: `bhn-mol-s83.1`, `bhn-mol-s83.2`, `bhn-mol-s83.3`, `bhn-mol-s83.4` and `bhn-mol-s83.5`, and the
  low bead `bhn-4lww`.
- **Edges removed**: `bhn-be0` to `bhn-6dy`, and `bhn-e0w` to `bhn-jyf5`.
- **Cross-spec waits**: all are `related` edges with an `external_dependency` note. There is no cross-spec
  `blocks` edge.
- **Cycles**: `bd dep cycles` reports none.
- **Graph file**: `tasks.graph.json` is regenerated from the live beads: the 33 children of `bhn-mol-s83` and
  `bhn-4lww`, with every `blocks` and `related` edge. A script compared the file with
  `bd list --parent bhn-mol-s83 --all --json` and `bd show bhn-4lww --json`. Titles, descriptions, acceptance
  criteria, labels and the edge set are equal: 34 nodes and 114 edges (91 `blocks`, 23 `related`). The same check
  showed every Phase 2 task under `bhn-b52q` and every Phase 3 task under `bhn-mol-s83.5`, no task with a
  `needs-analyze` label, and no `blocks` edge across specs.
- **Fix pass 2**: one edge added, `bhn-b52q` blocks on `bhn-4lww`. The file gains it and the four `related`
  edges of `bhn-4lww` that the check reported absent. Ten beads got new acceptance criteria: `bhn-4e7v`, `bhn-9143`,
  `bhn-17h`, `bhn-jyf5`, `bhn-fale`, `bhn-c9p`, `bhn-e0w`, `bhn-b52q`, `bhn-kgd1` and `bhn-mol-s83.4`. All but
  `bhn-e0w` also got rewritten descriptions, without the stale `needs-analyze` paragraphs. `bd dep cycles`
  reports none.

## needs-011

1. The profile digest uses `benchhand_core.middleware.digest` (011 B1, its FR-049, `bhn-9rut`): plan B3 and swap
   `bhn-wht9`.
2. Settled on 002's side (check C7): in a tool call, 002's loader reads each input once through the handle that
   011's step interface returns (its FR-065), passed in by the calling tool, and evaluates only those bytes
   (FR-046, FR-050). The lead should confirm that 011's step interface gives a library called from a body an
   opener for the `package` and `provider` roots as well as the project folder.
3. One opener: 011's in a tool call, and 002's own, with the same procedure, for the compile tool, CI and a load
   outside a tool call (FR-046).
4. The per-user key lies in benchhand's user state folder, outside every 011 root, and isn't reported as an
   input, because it decides only whether a cached bundle is reused (FR-050). The lead should confirm this
   reading of 011 FR-051.
5. The finaliser signature, the wire-size bound and the audit job id don't apply, because 002 owns no tool.

## For other specs

Lines for the lead. The other specs' beads are not edited here.

- **009** `bhn-iby0` and `bhn-tkym` (check T4, S3): the per-origin bundle destinations (beside the list for
  benchhand and providers; `.benchhand/rules/`, with the MAC, for a project). Use the tool lookup of FR-047: the
  wheel, then a build selected by `BENCHHAND_CELCHECK` or `celcheck_path`, never an unselected checkout or
  `PATH`. 009 FR-043 should cover both of `benchhand rules compile`'s callers in 002 FR-041: a project's lists
  through the host's `compile_rule_list`, and a provider's source folder, beside each list. CI's
  `just cel-bundles` stays 002's.
- **009** FR-061 and FR-062 (lead's limits and tool-lookup rulings): compose `Cel.Settings.CelSettings` as the
  `cel` table of `benchhand.toml`, set in the user's file only; a project's file can't set it (002 FR-052). The
  variable `BENCHHAND_CELCHECK` overrides `celcheck_path`, so FR-061's sentence that no setting has an
  overriding option or variable needs an exception for it.
- **005** `bhn-e3i7` (check T8): add an acceptance assertion for the part record's condition-and-message rules
  field. State the normalization handoff: `to_canonical` (`bhn-zgcd`) gives each parameter's `default`, `min` and
  `max` in its dimension's canonical unit, which 002 FR-044 reads (`bhn-fale`).
- **001** `bhn-crd` (check T8): its merge test adds both FR-030 cases: a contributed list's `"unknown"` falls
  through, and a failed evaluation never does and records UNKNOWN.
- **001** `bhn-0yrk` (check T8, C7): the loader finds a project's `design/rules/` lists and passes them with
  origin `project` (swap `bhn-mol-s83.3`). It also passes the step-interface opener and the user's
  `CelSettings` to `load_rule_list` (002 FR-046, FR-050, FR-052).
- **001** (lead's evaluation-cost ruling): 001 FR-063 and research R18 already cite `cel-evaluation-cost`, the
  name 002 FR-048 now uses. No change.
- **003** FR-042: 002 keeps the bundle key at `cel/bundle.key` in the user state folder that 003's helper names.
- **Shared docs**: `cel-evaluation-cost` isn't in `docs/architecture/capabilities.yaml` yet. The lead should
  register it there as a non-blocking open question. `bhn-kgd1` records it in ADR-0020's open items, with
  002-Q1 and the scope file (FR-013, FR-014).

## Owner questions

1. **What does a violated design-parameter rule do to the flow? (FR-044)** The user sees the difference: either
   an error finding with the rule's message while every flow tool keeps working, or a stopped load that blocks
   every flow tool until the part is fixed. FR-044 and `bhn-fale` (`test_rule_false`) follow the
   recommendation. Recommendation: report the error and continue loading, so the author can correct the part,
   and let the flow's gates read the finding.

## Owner decisions

Recorded from the Plannotator Inbox reply `msg_01M8JM09P9ZTKBQ7B5S5PGW0FB`, 2026-11-28. The owner approved this spec for implementation.

- FR-044 a design-parameter rule that evaluates false: report the error and keep loading.
- Approval: approved for implementation.
- Follow-up from 009 Q6: the CLI (`benchhand rules compile`) may also compile a project's `design/rules/` list, through the same compile path the host uses.
- Note on 009 Q6: the CLI is a second caller of the one compile path of FR-041, not a second path. On a project's `design/rules/` it calls `compile_rule_list` with origin `project`, as a load does (FR-040). It writes the same bundle and MAC under `.benchhand/rules/`, with the same per-user key, warning and bounds (FR-045, FR-048). FR-041 already lists that caller. 009 FR-043 and its beads `bhn-iby0` and `bhn-tkym` test that both callers write the same bytes. No bead of this spec relied on the CLI refusing.
