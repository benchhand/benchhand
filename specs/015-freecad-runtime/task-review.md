<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Task review: FreeCAD runtime

**Verdict: Block implementation handoff until the runner order, external producer handoffs and release gate are executable.**

Reviewed T001 to T021 in `tasks.graph.json` and matched all 21 to the open rows in `live-tasks.json`. The snapshot also includes the two pre-existing follow-ups, `bhn-ro6f` and `bhn-0r86`. The numbered tasks share the implement parent and spec ID. The FRs are broadly mapped by block. List and lookup are T001 to T005, install T006 to T007, and environment T008 to T010. Provider, runner and provenance are T011 to T017, the probe T018, qualification T019 to T020 and the real-record gate T021. FR-012 is removed. The issues lie in executable acceptance and ordering. No top-level workstream is missing. No commands or tests were run.

## Findings

### T1 (high): Consumer acceptance runs before its local producers exist

**Where:** T012 `bhn-gywws`, T013 `bhn-cp6on`, T014 `bhn-z1e2z`; graph edges after T011, mirrored in the live rows.

T012 requires conformance with a stand-in running a job, but T013 waits on T012. T013 explicitly launches through T014's watchdog and requires timeout/sibling behaviour, but the edge makes T014 wait on T013. Following the graph cannot give each bead its stated green acceptance.

**Fix:** Let the package bead close on wheel, lock, generated import and discovery checks. Define the guard's narrow launch/cleanup interface first and make the integrated runner wait on it. Move conformance and same-connection assertions to the first bead with a negotiable provider and working runner. If the guard and runner cannot be accepted independently, pair them in one batch of at most three.

### T2 (high): Related edges record external waits but do not make the checks runnable

**Where:** T005 `bhn-t82rk`, T010 `bhn-6wkge`, T015 `bhn-jr6le`, T018 `bhn-9xyj1`; `plan.md`, Build order and X1/X2/X10.

The snapshot relates T005 and T015 to `bhn-dfpt`, T010 to `bhn-5lyd`, and T018 to the mount/body and downgrade beads. Those tasks nonetheless require the final status field, host builder path, or mounted CLI in their acceptance. On the reviewed main the seam is path-only and the host still refuses non-system launches. The tasks also do not distinguish the declared Python 3.11 prerequisite `bhn-vmsq` from proof that the exact locked wheel imports.

**Fix:** Keep cross-spec coordination `related`. Separate independently testable implementation from integration acceptance: give the pure lookup and builder steps passing local tests, and name the exact merged contract, host path or wheel needed before the integration check can close. Verify `bhn-vmsq` and the selected wheel rather than assuming either is available. For `bhn-5lyd`, distinguish the host's extension point from the later call to T010 so the two sides do not wait for each other's finished integration.

### T3 (high): The runtime-report swap still lacks a complete producer map

**Where:** T016 `bhn-xiymw` and T017 `bhn-5jsi2`; `live-tasks.json:1303-1365`; FR-033, FR-050 and FR-053.

The graph links T017 to the schema-only `bhn-jo67`. The live snapshot adds a cross-spec `blocks` edge to `bhn-mol-psm3.12`, but the same row still says the code producers were not found and does not identify which side that bead delivers. The snapshot leaves open whether the typed spec 010 host handoff and the spec 011 stamp code are both assigned. T016's wire stub is not the missing producer.

**Fix:** Reconcile the graph, live row and notes. Identify the precise spec 010 and 011 code producers and record them as related handoffs with explicit readiness checks. Keep T016's report local until the protocol field exists; T017 should prove the typed route through the host and middleware, including a changed addon commit with all other inputs held fixed.

### T4 (high): The gate can become ready before the three external swaps

**Where:** T004 → `bhn-mfw8`, T005 → `bhn-k9ib`, T007 → `bhn-unr7`; T021 `bhn-ocwrq`; `tasks.graph.json`, final edges; `live-tasks.json:708-825`.

The graph correctly pairs the swaps with the lookup, locator and download producers using `related`, and T021 waits on local T017. The three external swaps are also only related to T021, however, so closing the numbered producer tasks does not establish SC-006. The snapshot cannot verify the external consumers' own dependency rows.

**Fix:** Keep the producer/swap relations. On each external consumer, record the exact producer and swapped test. Make gate admission check that all three swaps are merged in the candidate being verified, and run the real-path tests there. Record the candidate and results on T021; a green producer test against a fixture is not the swap result.

### T5 (high): The phase gate does not require the installed candidate, or name a runnable hook

**Where:** T021 `bhn-ocwrq`; `plan.md`, F8; `docs/design-plan.md:532-537`; FR-032 and FR-038.

The task requires “the built code” on a record copy, but does not require the candidate's published wheels or the candidate acceptance suite. It calls for a FreeCAD hook despite the plan deferring the CAD hook bodies. Its success also depends on approval without distinguishing the candidate's preparation from the owner's installed-candidate sign-off.

**Fix:** Name the candidate, installation command, acceptance marker and record-copy inputs. Use a supported launch and a named runnable path: the real `cli/run` probe plus a test-only job that exercises the CAD runner, or a separately scheduled real CAD hook. Record results for both and compare the authored record, sealed output, releases and flow state. Merge the phase summary required by the release gate, then verify the published wheels and stop for recorded owner approval.

### T6 (high): Download acceptance misses the shipped extractors

**Where:** T006 `bhn-r1387`, T007 `bhn-1w7c9`; FR-016 to FR-018 and SC-004.

The extraction acceptance runs tar/zip cap cases and a stand-in DMG failed-copy/detach case. It does not prove either shipped format stops during an over-budget expansion, and names no AppImage extraction case. The final installer bead inherits those same tests.

**Fix:** Add checkable acceptance for DMG and AppImage separately: bounds while writing, containment, timeout and cleanup. Test a same-version retry and two publishers without deleting the working version. Keep the existing consent, digest and addon-tar checks.

### T7 (medium): Several promised outcomes can regress while the named checks pass

**Where:** T004 `bhn-uop3u`, T005 `bhn-t82rk`, T009 `bhn-vfo4v`, T018 `bhn-9xyj1`; FR-003, FR-007, FR-035, FR-037 to FR-038 and FR-052.

The lookup/locator criteria do not assert the deprecated warning or a timed-out version read. Probe acceptance does not compare releases, distinguish a module failure from infrastructure timeout, or assert fail-closed behaviour for missing status at the CLI boundary. T009 requires a redaction result contrary to the applicable sink contract.

**Fix:** Add named cases to the existing suites: deprecated selection and warning, unreadable or timed-out read with the agreed fallback, and a mounted probe with exit 1 for a failed assessment and exit 2 for infrastructure failure. Assert that an unlisted or missing status cannot produce a pass, include releases in the before/after check, and replace the redaction test with sink byte-limit and typed-error tests.

### T8 (high): Qualification has no acceptance at the merge and release boundaries

**Where:** T019 `bhn-marll`, T020 `bhn-i3l0f`, and `bhn-ro6f`; FR-039, FR-049 and SC-007.

T019 only runs 1.1.4 through a supported-offer installer. T020 tests one stale lock and the irrelevant-PR skip, but does not check a failing candidate, a missing platform leg, or the required check on a merge group and candidate release. `bhn-ro6f` covers two version keys, but does not supply those cases. The owner applying the required check is mentioned only in the task description.

**Fix:** Test candidate qualification before promotion, missing/failed matrix legs, and two supported versions on one platform. Require a real qualification result for the merge and release paths, and record the owner's required-check configuration before sign-off. A no-change PR may skip; a missing candidate result must not.

### T9 (low): Three tasks have no explicit batch assignment

**Where:** T017, T018 and T021 metadata in both the graph and the live snapshot.

All named batches comply: `f1-list` and `f4-env` have three tasks each, and the other six named batches have two each. T017, T018 and T021 have no `batch` field, so their singleton status is implicit rather than declared.

**Fix:** Record them as explicit singleton batches, or document that an absent batch is always a singleton. Keep the two existing follow-ups separately identified from the 21-task inventory.

**Counts: high 7 · medium 1 · low 1.**
