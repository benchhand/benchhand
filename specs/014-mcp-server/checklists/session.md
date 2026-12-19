<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Session, project and resources checklist: MCP server

**Purpose**: Review the session, project resolution, the client profiles, the late-binding budget, the resources
and prompts, and conformance before analyze.

**Created**: 2026-12-18

**Feature**: [Specification](../spec.md), [plan](../plan.md), [research](../research.md) and
[data model](../data-model.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## Project resolution

- [x] CHK001 - Is the order of project sources defined, with what "holds a record" means? [Completeness: FR-026,
  Assumptions] **Pass (FR-026, Assumptions, research R8):** `--project`, the one client root with a record, then
  the working directory, with spec 003's `design/` product file as the test.
- [x] CHK002 - Is the case of several roots that each hold a record defined? [Edge case: FR-026; edge cases] **Pass
  (FR-026 step 2; edge cases):** The root equal to the working directory wins, and with none, nothing binds and
  `project.open` is the next action.
- [x] CHK003 - Is a `--project` folder that holds no record defined? [Edge case: FR-026] **Pass (FR-026):** It is a
  start error.
- [x] CHK004 - Is the discovery deadline's start defined on 2026-07-28, which has no `initialized`? [Clarity: FR-026;
  research R8; data model, `discovery_deadline`] **Gap:** FR-026 fixes the deadline "when the client initialises".
  Research R8 and the data model use the first request on 2026-07-28, and on that revision roots come with each
  request. The spec says neither.
  **Fixed by analyze:** FR-026 (the first request on 2026-07-28).
- [x] CHK005 - Does a symlinked folder bind its resolved target? [Clarity: FR-026; R8] **Pass (research R8; plan,
  ported cases):** Each candidate is resolved with `strict=True` before the test.

## The session and client profiles

- [x] CHK006 - Is the session's identity and lifetime defined? [Completeness: FR-025] **Pass (FR-025; data model,
  ServerSession):** One random id per process, holding no path, time or count, ending with the process.
- [x] CHK007 - Is the client profile's scope defined per revision? [Clarity: FR-008; plan M7] **Pass (FR-008; data
  model, ClientProfile):** Per request on 2026-07-28, per logical MCP session before it, never per TCP connection.
- [x] CHK008 - Is the read-only state defined when several clients share the session, or when the profile lives
  for one request? [Consistency: FR-029, FR-050, FR-008; data model, `read_only`] **Gap:** The data model keeps one
  `read_only` on the session, "from the client profile that reported a sandbox state". With `--http`, two clients
  can report different states, and on 2026-07-28 the session keeps no profile.
  **Fixed by analyze:** FR-029 and FR-008; data model, ServerSession (the state lives on each profile).

## The budget at a later binding

- [x] CHK009 - Does FR-040 state the two limits that never exceed their startup values? [Consistency: FR-040; plan B3;
  research R12; data model, RequestBudget] **Gap:** FR-040 states plain precedence within the ceiling for every
  `server.*` limit. The plan, R12 and the data model keep `server.max_request_bytes` and
  `server.max_in_flight_calls` at or under their startup values, and the spec doesn't say so.
  **Fixed by analyze:** FR-040 names both startup-only limits.
- [x] CHK010 - Is the outcome of an out-of-range project value at a late binding stated once? [Consistency: FR-040;
  research R12; data model, RequestBudget] **Gap:** FR-040 and R12 ignore the bad value for that limit only. The
  data model says no new budget is swapped and the whole startup budget stays.
  **Fixed by analyze:** FR-040 and FR-056 (a loader refusal refuses the binding; a failed cross-check keeps that limit's startup value); data model, RequestBudget.
- [x] CHK011 - Is the swap of binding and budget atomic, and what does a running call see? [Clarity: FR-040; R12]
  **Pass (FR-040; research R12; data model, SessionState):** One immutable state swapped under a lock. A call
  keeps the state it was admitted with.

## Resources and prompts

- [x] CHK012 - Is every resource and prompt tied to a baseline tool and listed only with it? [Completeness: FR-030]
  **Pass (FR-030; data model, Baseline table):** Each row names its tool and its block.
- [x] CHK013 - Is it stated that no workflow step depends on a resource or prompt? [Completeness: FR-034] **Pass
  (FR-034; US5):** The same content always comes from a tool.
- [x] CHK014 - Is the guide resource and prompt defined for a session with no bound project? [Edge case: FR-032;
  US3 scenario 3] **Gap:** Under `STUB(bhn-rfso)` only the current stage is listed, and with no project there is
  no current stage. The spec doesn't say what is listed or what a read returns then.
  **Fixed by analyze:** FR-032 (with no bound project no guide resource is listed).
- [x] CHK015 - Is the record resources' wait on `record.read` stated? [Dependencies: FR-033, FR-052] **Pass (FR-033,
  FR-052):** None is listed until `record.read` is in the `mcp` view, and the server never reads record files
  itself.

## Jobs on the session

- [x] CHK016 - Is the survival of a job past a dropped call defined? [Completeness: FR-036; US4] **Pass (FR-036; US4
  scenario 1):** The job keeps running, and a later connection fetches it by id.
- [x] CHK017 - Is one session's job reachable from a second HTTP client? [Completeness: FR-050, FR-051] **Pass
  (FR-050, FR-051; US7 scenario 3):** Status, result and cancel act on the same job, with the Phase 3 job started
  through spec 004's service.
- [x] CHK018 - Are the Phase 3 and Phase 4 job scenarios kept apart? [Consistency: US4, FR-035, SC-008] **Pass (US4,
  FR-051, SC-008):** Replays and the dropped starting call are Phase 4.

## Conformance

- [x] CHK019 - Is the conformance run defined for every listed tool, valid and invalid? [Completeness: FR-044, FR-045,
  FR-046] **Pass (FR-044 to FR-046; SC-001 to SC-003):** One valid and one generated invalid call per tool on each
  revision, and the refused start.
- [x] CHK020 - Are the project and fixture state the conformance run calls each tool in defined? [Completeness:
  FR-044] **Gap:** FR-044 needs a valid call for every tool of the `mcp` view, and some tools need a bound project
  at a given stage. The spec doesn't name the record or fixture the run starts from.
  **Fixed by analyze:** FR-044 (named fixture states, expected outcomes, a fresh copy for record-changing calls).

## Notes

The task beads are under the implement step (`bd query 'spec_id="014-mcp-server"'`). Analyze (2026-12-18) re-marked
every item; `../analyze.md` has the findings table.
