<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Transport, budget and lifetime checklist: MCP server

**Purpose**: Review the stdio and loopback HTTP transports, the request and call budgets, and shutdown before
analyze.

**Created**: 2026-12-18

**Feature**: [Specification](../spec.md), [plan](../plan.md), [research](../research.md) and
[data model](../data-model.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## The stdio stream

- [x] CHK001 - Is it stated that stdout carries only protocol messages, and how other writes are kept off it?
  [Completeness: FR-005; SC-006] **Pass (FR-005, SC-006; research R11):** Every other write goes to stderr, and the
  SDK and the reader divert descriptors 1 and 0 while serving.
- [x] CHK002 - Are diagnostics kept free of argument values, secrets and paths above a root? [Clarity: FR-005,
  FR-042] **Pass (FR-005, FR-042):** Both rules are stated, and the token never reaches stdout, stderr or the audit.

## The request bound

- [x] CHK003 - Is the request bound's value, ceiling and cross-check with the chain's argument bound stated?
  [Completeness: FR-038; data model, `ServerSettings`] **Pass (FR-038; data model):** 2 MiB default, 32 MiB ceiling,
  at least the chain's enforced bound plus 64 KiB, and a lower start value is refused.
- [x] CHK004 - Is the protocol error for an over-bound request specified, with its JSON-RPC code and its HTTP form?
  [Clarity: FR-038; edge cases; research R2, R7] **Gap:** The spec says "a protocol error" with no code. On HTTP,
  neither the status code nor the body for an over-bound request is stated.
  **Fixed by analyze:** FR-038 (`-32600` with `data.code` `server.request_too_large`; 413 over HTTP).
- [x] CHK005 - Is the tradeoff of an `id` past the first 64 KiB stated as bounded? [Edge case: edge cases; R2]
  **Pass (edge cases; research R2):** That request gets no answer, memory stays at the bound, and the next line
  is read normally.

## Call budgets

- [x] CHK006 - Are the in-flight and waiting budgets and their order defined? [Completeness: FR-039] **Pass (FR-039;
  research R4):** 8 in flight, 64 waiting, in arrival order through a fair limiter, with ceilings 64 and 1024.
- [x] CHK007 - Is `server.busy` specified as a JSON-RPC error? [Clarity: FR-039] **Gap:** JSON-RPC error codes are
  integers. FR-039 names a string code, `server.busy`, without the numeric code or the member that carries the
  string.
  **Fixed by analyze:** FR-039 (`-32000` with message and `data.code` `server.busy`).
- [x] CHK008 - Is the list of call outcomes without an audit entry consistent? [Consistency: FR-006, FR-038, FR-039;
  edge cases; plan, Phase 3 checklist] **Gap:** FR-039 calls `server.busy` "the one call outcome without an audit
  entry". A call running at exit (FR-006), an over-bound request (FR-038) and a cancelled waiting call (edge cases)
  have none either, and the plan's named gaps leave out the cancelled waiting call.
  **Fixed by analyze:** FR-039 names the four outcomes; plan, Phase 3 checklist adds the cancelled waiting call.
- [x] CHK009 - Do resource reads and prompt gets count against the in-flight and waiting budgets? [Completeness:
  FR-031, FR-039] **Gap:** FR-031 makes each one a chain call, and FR-039 counts "calls" without saying whether
  these are among them.
  **Fixed by analyze:** FR-039 (resource reads and prompt gets count against both budgets).

## Negotiation

- [x] CHK010 - Are the supported protocol revisions named? [Completeness: FR-007; US1 scenario 3] **Pass (FR-007):**
  2026-07-28, 2025-11-25 and 2025-06-18.
- [x] CHK011 - Is negotiation defined for a client that asks for a revision the server doesn't support? [Edge case:
  FR-007] **Gap:** No requirement says whether the server offers its latest revision or refuses `initialize`.
  **Fixed by analyze:** FR-007 (the server answers with its latest supported revision).

## Shutdown

- [x] CHK012 - Is the shutdown sequence defined, with one exit deadline? [Completeness: FR-006; R11] **Pass (FR-006;
  research R11):** Intake stops, calls get the grace, jobs and providers end, and the server exits 0 by the grace
  plus spec 004's stop allowance.
- [x] CHK013 - Is a second end signal a requirement? [Completeness: FR-006; R11; spec, Dependencies] **Gap:** Only
  research R11 says a second signal moves the exit deadline to now. The spec's Dependencies line relies on that
  behaviour, but no FR states it.
  **Fixed by analyze:** FR-006 (a second end signal moves the exit deadline to now).
- [x] CHK014 - Does the acceptance cover SIGHUP? [Coverage: FR-006; US6; SC-005] **Gap:** FR-006 lists SIGHUP. US6's
  independent test and SC-005 name only end of input, SIGTERM and SIGINT.
  **Fixed by analyze:** US6 independent test and SC-005 name SIGHUP.
- [x] CHK015 - Is the outcome of a job operation queued at shutdown defined? [Edge case: FR-006, R11] **Pass (FR-006,
  edge cases, data model, JobThread):** It never runs, and its call gets an audited `refused` envelope.

## Loopback HTTP

- [x] CHK016 - Is the listener held to loopback, with no listen-address option? [Completeness: FR-041] **Pass
  (FR-041):** Loopback only, and no Phase 3 option sets the address. Remote listeners are bead `bhn-3ca0.2`.
- [x] CHK017 - Are the token's source, storage and exposure defined? [Completeness: FR-042; R7] **Pass (FR-042;
  research R7):** A secure random token, a 0600 file in the user's state folder, the URL and the file path on
  stderr, never the token.
- [x] CHK018 - Is the accepted `Host` and `Origin` set defined, including `localhost` and a request without
  `Origin`? [Clarity: FR-042; R7] **Gap:** FR-042 says "the loopback address and port" and "isn't loopback". R7
  also accepts `localhost:<port>`. Neither says what a request with no `Origin` header gets, which is what a
  non-browser client sends.
  **Fixed by analyze:** FR-042 (`127.0.0.1` and `localhost`, exact `Origin` when present, no `Origin` passes).
- [x] CHK019 - Is the token file's fate after an abrupt end stated? [Edge case: FR-042, FR-006; R7, R11] **Gap:**
  Shutdown removes the file. A killed or crashed server leaves `server/<pid>.token`, and no requirement says
  whether a later start removes it.
  **Resolved by analyze, no new requirement:** a file left by a killed server names a dead process and authenticates nothing, because each start makes a new token. Shutdown still removes it (FR-006), which covers ADR-0026's crash case.
- [x] CHK020 - Is the SDK's HTTP body cap kept from undercutting the request bound? [Consistency: FR-038; R7] **Pass
  (research R7; plan B6):** The cap is set from the startup budget, with tests above the SDK's 4 MiB default.

## Telemetry

- [x] CHK021 - Is the telemetry slot's Phase 3 behaviour stated without ambiguity? [Clarity: FR-043] **Gap:**
  "Until then, the slot passes every call through" has no clear antecedent for "then". Research R6 means until an
  exporter that the user's own file enables exists.
  **Fixed by analyze:** FR-043 (Phase 3 ships no exporter, so the slot passes calls through).

## Acceptance criteria

- [x] CHK022 - Are the start-time and shutdown criteria measurable? [Measurability: SC-004, SC-005] **Pass (SC-004,
  SC-005):** a held-open warm-up that `initialize` doesn't wait for (amended 2026-12-20, no time budget), and no process 15 s after the end with default limits, or by the exit deadline
  with a blocked call.

## Notes

The task beads are under the implement step (`bd query 'spec_id="014-mcp-server"'`). Analyze (2026-12-18) re-marked
every item; `../analyze.md` has the findings table.
