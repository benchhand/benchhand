<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analyze: MCP server

The analyze pass for 2026-12-18. It applies the plan critique (C), the plan resilience review (S), the task review
(T), the three requirement checklists of this pass (CHK) and the spec's four cross-spec ledger items. The owner
migrated the run to `human_approvals=no` on 2026-12-18, so the routine analyze approval is resolved. The questions
a human approver would have been asked are notes on `bhn-3ca0.speckit.analyze`, and the lead checks every high
finding before implementation starts.

Every high and medium finding is fixed here, and none is deferred to a later phase. The two low findings are in
one bead, `bhn-3ca0.speckit.implement.11`.

Severity follows ADR-0026. The reviews already rated for honest mistakes, crashes and ordinary concurrent edits.
This pass moves one rating: S3 goes from high to medium. At the default limits the held request memory is bounded
(the reviewer's own figure is 144 MiB), and it grows only when a user raises the limits. No finding needs
deliberate evasion, so none drops to low.

## Findings

| Source | Severity | Disposition |
| --- | --- | --- |
| C1 | high | Fixed: FR-019 rewritten (spec 009 owns the `debug` entry, `build_chain` is the one seam). Current state at `4eab4a7ca`. Also updated: plan Summary, Project structure, B1, M3 and amendment A1, research R3, data model ToolPorts, quickstart scenario 1. Tasks: T003 `bhn-oc21b` (no second debug entry) |
| C2 | high | Fixed: FR-040 rewritten, new FR-056 (one binding snapshot through spec 009's edge builder, `--limit` on top, the cross-check against the installed chain's bound, loader refusal apart from the cross-check); plan M9 and A2; research R12; data model, SessionState and RequestBudget. Task: T012 `bhn-8c6eo` rewritten |
| C3 | high | Fixed: new FR-062 (no later-phase or unbuilt tool in the Phase 3 view; unbuilt bodies are `PlaceholderBody`); FR-011; plan C10, D2, B5c and A3. Tasks: T001 `bhn-2u9re` binds placeholders, T017 `bhn-qnoyr` replaces the shipped flagged stub, T021 `bhn-vl9y4` checks the inventory and has a `related` edge to spec 010's `bhn-mol-psm3.3` for `provider.cli` |
| C4 | high | Fixed: new FR-059 (spec 001's stage check through spec 011's swap `bhn-ibwg`, and `version.seal` on both sides of it); plan A4. Task: T021 `bhn-vl9y4`, `related` to `bhn-ibwg` |
| C5 | medium | Fixed: FR-032 (a non-current stage gets spec 008's reference answer, with no live gate or transition advice, passed on unchanged). Task: T015 `bhn-8bteo`. The answer itself is spec 008's, part of the C8 request on `bhn-rfso` (lead item L1) |
| C6 | medium | Fixed: new FR-060 (delivery and the parity comparison, leaving out `provenance` and the retrieve handle); SC-009. Tasks: T013 `bhn-o6zcf`, T014 `bhn-726en`, T016 `bhn-5xset`. The record URIs are T016's first step |
| C7 | medium | Fixed: FR-011 and SC-002 (structural schema equality); FR-023 (the bound is on the envelope value, not the wire); FR-024 (one frozen value serialised twice). Tasks: T006 `bhn-c9o75`, T007 `bhn-lqtbm` (non-ASCII and escaped characters) |
| C8 | medium | Fixed: FR-003 (spec 010's warmer, for the runnable selection of the bound configuration; nothing warms without one); new FR-054; SC-004 (a held synthetic warm-up). New task T029 `bhn-3ca0.speckit.implement.9`; T006 `bhn-c9o75` |
| C9 | medium | Fixed: FR-044 rewritten (expected inventory, named fixture states and outcomes, fresh copies for record changes, validation finding and no body effect, failure outcomes apart); SC-001. Task: T021 `bhn-vl9y4` |
| C10 | low | Low bead `bhn-3ca0.speckit.implement.11` |
| S1 | high | Fixed: new FR-054 (authority from installed plugins and the user's manifests, narrowed by `providers.select`; a project-only manifest starts nothing). New task T029 `bhn-3ca0.speckit.implement.9`. Test: `test_server_providers.py` (a project-only and an unselected provider cause no install, build, warm-up or spawn) |
| S2 | high | Fixed: new FR-055 (a candidate only selects a folder, the product file must be a regular file inside it, and the schema lookup is exact). Also updated: FR-026, research R8. Tests: T010 `bhn-5c5i7` (symlinked folder, a product file outside or a FIFO refused unread, a non-`file:` root ignored, no named root from a client), T013 `bhn-o6zcf` (no fetch of an `https:` `$id`, no pointer as a path) |
| S3 | medium (high in review; ADR-0026, see above) | Fixed: new FR-058 (held requests bounded by the two budgets, an HTTP body read takes a waiting slot, an over-bound line is discarded unkept); research R2, R7. Tests: T005 `bhn-d4lyt` (the discard, end of input during it), T008 `bhn-l4na2` (held bytes at most the budgets times the bound), T023 `bhn-3ca0.speckit.implement.3` (concurrent near-bound bodies, a body that stops arriving) |
| S4 | high | Fixed: new FR-057 (the slice travels with its request and is freed on every end; a duplicate in-flight `id` is refused; the error codes of malformed frames). Tests: T005 `bhn-d4lyt` (overlapping ids, a cancel before dispatch, a refused frame before a valid one), T023 `bhn-3ca0.speckit.implement.3` (a reused `id` over HTTP) |
| S5 | medium | Fixed: FR-042 (exact `Origin` when present, none passes; no token in a URL), new FR-063 (the token stays in the transport; access log off). Test: T019 `bhn-soroj` (the generated token absent from stdout, stderr, audit, envelopes, the call context, a provider's environment and the logs after a success, a refusal and a handler fault). FR-047's filter stays removed |
| S6 | high | Fixed: FR-006 (intake stops and the token goes at the first signal, no log flush holds the exit, and normal and forced stop are tested with their own deadlines). Also updated: SC-005, research R11, plan A8. Test: T009 `bhn-q4i2r` (a provider that ignores TERM, checked against the exit deadline plus the supervisor's grace; a second signal; an unread stderr) |
| S7 | medium | Fixed: FR-008 (legacy profiles end with their SDK session; no profile reaches another client), FR-026 (one atomic winner), FR-029 (the calling client's sandbox state); data model, ServerSession. Tests: T010 `bhn-5c5i7` (a racing root and `project.open`), T011 `bhn-mzzfr`, T024 `bhn-3ca0.speckit.implement.4` (two clients with different roots and hints, then a reconnect) |
| T1 | high | Fixed: every cross-spec `blocks` edge became `related` with an `external_dependency` note: T006 to `bhn-a6dy`, T009 to `bhn-zpcr`, T014 to `bhn-itwi`, T015 to `bhn-rfso`, T016 to `bhn-32ac`, T021 to seven producers, and the reverse edges from `bhn-n48f`, `bhn-ne1a`, `bhn-mol-fvtx.5` and `bhn-3ca0.2`. No lead-approved exception applies to this spec. The epic waits on `bhn-rfso` and `bhn-32ac` stay `related`, because neither has a producer task (lead items L1, L2) |
| T2 | high | Fixed: the Phase 3 gate T022 `bhn-y4ezz` now blocks on every Phase 3 task, T016 and the docs bead `bhn-i9x4` among them, and has a `related` readiness edge to spec 009's launcher `bhn-n48f`. Its run goes through the real `benchhand mcp`, not a fixture calling `serve()` |
| T3 | high | Fixed: FR-044; T021 `bhn-vl9y4` checks the expected inventory, asserts no `tool.not_built`, and has `related` edges to every owner of a Phase 3 stub on `main`: `bhn-95yf`, `bhn-f9nh`, `bhn-90es`, `bhn-mol-9jv.4`, `bhn-itwi`, `bhn-wn9bm`, `bhn-299p8`, `bhn-3ki5` |
| T4 | high | Fixed with C2: FR-040, FR-056; T012 `bhn-8c6eo` tests a non-default enforced chain bound, `--limit` over a late project, and one valid beside one invalid value |
| T5 | high | Fixed: new task T025 `bhn-3ca0.speckit.implement.5` fails on a missed SC-004 or SC-005 threshold; T022 `bhn-y4ezz` requires the targets met or an owner-approved exception, a successful record write and chat transition, a clean stdin close, and separate fixture and installed-wheel runs |
| T6 | high | Fixed: a Phase 4 gate, T030 `bhn-3ca0.speckit.implement.10`, blocks on T018 `bhn-5ljlj` and on the Phase 3 gate. `bhn-3ca0.2` (remote listeners, out of scope) is now a child of the spec epic `bhn-3ca0`, not of the implement step, without `rc.7`, `release:0.3.0` or `phase-3`. The docs bead `bhn-i9x4` is a Phase 3 deliverable, and the Phase 3 gate waits on it |
| T7 | medium | Fixed: T003's wait on T001 removed; T010 asserts the sandbox state on the profile; T011 asserts the payload on the wire, and its no-project case runs through spec 008's real `flow.guide` body, with a `related` edge to `bhn-itwi` |
| T8 | medium | Fixed with C3: FR-062; T001 binds `_placeholder` factories; T017 tests a flag-on fixture with a synthetic job kind, the shipped flag off |
| T9 | medium | Fixed: T006 (a held warm-up, no request inside a call, no SDK telemetry), T007 (every edge-owned context field), T009 (SIGHUP), new FR-064 and T022 (the dotted-name probe result) |
| T10 | medium | Fixed: FR-060; T013 (a non-enumerated field refused, an unlisted URI), T014 (an unlisted prompt), T016, T020 `bhn-sf125` (`jobs.result` and `result.retrieve` from a second client, a fresh process refusing the handle), T019 (the token absent from the audit) |
| T11 | medium | Fixed by splits. T019 became the listener and authentication (`bhn-soroj`), T023 `bhn-3ca0.speckit.implement.3` the body handling and T024 `bhn-3ca0.speckit.implement.4` the protocol and profiles. T021 became the census (`bhn-vl9y4`), T025 `bhn-3ca0.speckit.implement.5` the timing and T026 `bhn-3ca0.speckit.implement.6` the chat-only slice. `bhn-3ca0.1` became the job thread and port, T027 `bhn-3ca0.speckit.implement.7` the job bodies and T028 `bhn-3ca0.speckit.implement.8` the jobs acceptance |
| T12 | low | Low bead `bhn-3ca0.speckit.implement.11`. The marker part is fixed in passing in T001, which now names `STUB(bhn-mzzfr)` and `STUB(bhn-o6zcf)` |
| api CHK003 | checklist | Fixed: FR-027 |
| api CHK004 | checklist | Fixed: FR-028 |
| api CHK012 | checklist | Fixed: FR-060 |
| api CHK013 | checklist | Fixed: FR-032 |
| api CHK016 | checklist | Deferred within Phase 3 to T016 `bhn-5xset`: `record.read` has no contract yet. The gate waits on it |
| api CHK020 | checklist | Fixed with C1 |
| api CHK021 | checklist | Fixed: new FR-061; Dependencies; task T026 |
| api CHK022 | checklist | Fixed: new FR-064; T022 |
| transport CHK004, CHK007 | checklist | Fixed: FR-038, FR-039 (JSON-RPC codes and the HTTP form). Tests: T005, T008, T023 |
| transport CHK008, CHK009 | checklist | Fixed: FR-039 (the four outcomes without an audit entry; resource reads count); plan, Phase 3 checklist |
| transport CHK011 | checklist | Fixed: FR-007 (an unsupported revision gets the latest supported one) |
| transport CHK013, CHK014 | checklist | Fixed with S6: FR-006; US6; SC-005 |
| transport CHK018 | checklist | Fixed with S5: FR-042 |
| transport CHK019 | checklist | Rejected as a requirement: a token file left by a killed server names a dead process and authenticates nothing, because each start makes a new token |
| transport CHK021 | checklist | Fixed: FR-043 |
| session CHK004 | checklist | Fixed: FR-026 |
| session CHK008 | checklist | Fixed with S7 |
| session CHK009, CHK010 | checklist | Fixed with C2: FR-040, FR-056 |
| session CHK014 | checklist | Fixed: FR-032 |
| session CHK020 | checklist | Fixed with C9: FR-044 |
| ledger 011-M12 | | Already met: research R1, M5. Marked done |
| ledger 008-M12 | | Already met: FR-010, FR-023. Marked done |
| ledger 010-M7 | | Met: calls run in worker threads (research R4); `ProviderHost.close()` at shutdown (T009); FR-009 now says the server doesn't advertise `logging`, so spec 010's host keeps provider logs in its own log (010 FR-012). Marked done |
| ledger 009-M13 | | Met on `main` by `build_chain` and spec 009's `build_edge` (FR-019). Marked done |

**Counts by disposition.** Of the 29 review findings (C 10, S 7, T 12), 27 are fixed and 2 low ones are in the
low bead. Of the 26 checklist gaps, 24 are fixed, 1 is deferred within Phase 3 to a task the gate waits on, and
1 is rejected with its reason. The 4 ledger items are met.

## Checklists

| Checklist | Items | Before analyze | After analyze |
| --- | --- | --- | --- |
| `requirements.md` (specify) | 16 | 16 pass | 16 pass |
| `api.md` | 22 | 13 pass, 9 fail | 21 pass, 1 fail deferred within Phase 3 (CHK016, to `bhn-5xset`) |
| `transport.md` | 22 | 12 pass, 10 fail | 22 pass |
| `session.md` | 20 | 13 pass, 7 fail | 20 pass |

No item fails without a stated deferral.

## Coverage

Every FR maps to a task. Keys are the graph keys of `tasks.graph.json`.

| FR | Tasks |
| --- | --- |
| FR-001, FR-010, FR-012 | T006 |
| FR-002 | T009, `bhn-3ca0.1` |
| FR-003 | T006, T029, T025 |
| FR-004, FR-045 | T006, T021 |
| FR-005 | T006, T019, T021 |
| FR-006 | T009, T028, T025 |
| FR-007, FR-046 | T006, T021 |
| FR-008 | T010, T024 |
| FR-009, FR-043 | T006 |
| FR-011 | T006, T021 |
| FR-013 | T006, T007 |
| FR-014 | T003, T006 |
| FR-015 | T005, T007 |
| FR-016 | T022 (named gap) |
| FR-017, FR-018, FR-021 to FR-024 | T007 |
| FR-019 | T003; spec 009's `bhn-li5a` and `bhn-ne1a` |
| FR-020 | T007, T008 |
| FR-025 | T010 |
| FR-026 | T010, T024 |
| FR-027 | T001, T011 |
| FR-028 | T011 |
| FR-029 | T010, T011, T024 |
| FR-030, FR-031, FR-060 | T013, T014, T016 |
| FR-032 | T014, T015 |
| FR-033, FR-052 | T016 |
| FR-034 | T014, T026 |
| FR-035 | T027, T017, T018 |
| FR-036 | T028, T020 |
| FR-037 | T027 |
| FR-038 | T002, T005, T008, T023 |
| FR-039 | T008, T022 |
| FR-040, FR-056 | T002, T012 |
| FR-041, FR-042, FR-063 | T019 |
| FR-044, FR-059, FR-062 | T021 (FR-062 also T001) |
| FR-047 | removed (ADR-0026) |
| FR-048 | T001, T013 |
| FR-049, FR-055 | T013 (FR-055 also T010) |
| FR-050 | T019, T020, T024 |
| FR-051 | T020 |
| FR-053 | T021's inventory check (no create tool is declared) |
| FR-054 | T029 |
| FR-057 | T005, T023 |
| FR-058 | T005, T008, T023 |
| FR-061 | T026 |
| FR-064 | T022 |

T004 `bhn-p282f` carries the `mcp==2.3.0` pin of the plan, and T030 is the Phase 4 gate over T018.

## For spec 011 (`needs-011`)

Each is written against 011's current FRs. The lead reconciles them; this pass edits none of 011's files.

- **N1, the finaliser and the job id.** FR-037 and T027: the outer `jobs.result` call has its own audit entry and
  stamp, and the kept result keeps the sha256 that 011 FR-062's finaliser wrote. The audit's job id rule is 011's.
  A job started before the first binding finishes under its starting call's finaliser, which holds that call's
  context.
- **N2, the size bounds.** FR-023 and FR-024: spec 008's result bound is a bound on the envelope value, after 011
  FR-063's cut on the MCP surface. The message on the wire is larger, and no 011 bound applies to it here.
- **N3, one chain per binding.** FR-056: a binding builds a new registry and chain through `build_chain`. 011's
  chain keeps its slots from construction (`middleware/chain.py`), which this relies on. No 011 change is asked.

## Owner questions

- **Q1, guidance for another stage.** Ruling D1 serves `guide://stage/<stage>` for every stage. Critique C5 found
  that a non-current stage could read as live advice. This pass has spec 008 answer it as reference guidance,
  marked as not the current stage, with no gate or transition advice (FR-032). **Recommendation:** keep D1 with
  that marking. The other choice is to serve the current stage only in Phase 3.

## Lead items

These are ownership and filing calls this pass couldn't make in another spec's ledger.

- **L1.** Spec 008 has no task for C8, the `stage` argument and the reference answer. T015 has a `related` edge to
  the epic `bhn-rfso`; repoint it once 008 files the task.
- **L2.** Epic `bhn-32ac` has no `record.read` task. T016 has a `related` edge to the epic, and the Phase 3 gate
  waits on T016.
- **L3.** Spec 010's `provider.cli` and `provider.cli_admin` must be `PlaceholderBody` in Phase 3 (FR-062). T021 has
  a `related` edge to `bhn-mol-psm3.3`.
- **L4.** The hard edges from spec 009's `bhn-n48f` and `bhn-ne1a` and spec 011's `bhn-mol-fvtx.5` are now
  `related`, so those tasks can look ready before T006 or T007 closes. Each has a note. Three other hard edges onto this spec's tasks belong to their own specs' graphs and stay:
spec 017's `bhn-axlq1` and `bhn-p1va0` on T001, and spec 009's `bhn-mol-rk7c.2` on `bhn-3ca0.1` and T017.
- **L5.** The Phase 4 gate T030 and T018 carry no `rc.7` label, because rc.7 ships Phase 3.

## Graph file

`tasks.graph.json` was regenerated from the live beads after the edits. It has 31 nodes, keyed `T001` to `T031`:
every child of `bhn-3ca0.speckit.implement` except the closed beads `.1` and `.2`, and except `bhn-3ca0.1` and
`bhn-i9x4`, which predate the graph and appear by id. It has 129 edges (96 `blocks`, 33 `related`): every
dependency that touches one of those beads, in either direction. The check read
`bd list --parent bhn-3ca0.speckit.implement --json`, `bd dep list` on every child, and `bd dep list` on each
outside bead that depends on one. It mapped the file's keys back to ids by title, and compared each node's
labels and acceptance criteria and the set of (from, to, type) triples with the live state. All were equal.
`bd dep cycles` found no cycle. The Phase 3 gate blocks on 30 tasks: every one except T018 and T030, which are
Phase 4.
