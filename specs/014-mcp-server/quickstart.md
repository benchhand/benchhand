<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating the MCP server

Each scenario names the block that makes it pass, the command, and the outcome. Shapes are in
[data-model.md](data-model.md), and the reasons are in [research.md](research.md).

## Prerequisites

- `uv sync --all-packages` in the repository root.
- A synthetic project fixture under `packages/benchhand/tests/fixtures/`, or a copy of the public lamp-arm record for
  the phase review. No test-project data.

## Scenarios

| # | Block | Command | Expected |
| --- | --- | --- | --- |
| 1 | B1 | `uv run pytest -q tests/test_call_path_imports.py` | Passes with the server modules in the walk; `build_chain` through spec 009's edge builder, over `benchhand_core.tools.wiring.BODIES`, is the only route to a body (FR-019; it supersedes the plan's `bound_registry()`). |
| 2 | B1 | `uv run pytest -q packages/benchhand-core/tests/config/test_limits.py` | The five `server.*` entries are listed with the defaults, minima and ceilings of data-model.md. |
| 3 | B2 | `uv run pytest -q packages/benchhand/tests/api/test_server_stdio.py` | A scripted client starts the server as a child, `initialize` returns spec 008's instructions byte for byte, `tools/list` equals the `mcp` view with the bundled schemas, and one call returns the envelope as structured content and as equal text. |
| 4 | B2 | same file, `-k refused_start` | A fixture registry with a body lacking a descriptor: the process exits non-zero, stderr names the finding code, and no tool is listed. |
| 5 | B2 | `uv run pytest -q packages/benchhand/tests/server/test_stdio_reader.py` | A request of exactly `server.max_request_bytes` is read, one byte more is refused with the server still serving. The kept `arguments` bytes equal the sent slice byte for byte, with whitespace, escapes, duplicate keys and `NaN`. A whitespace-heavy `arguments` whose compact form fits the chain's bound and whose sent form doesn't gets the chain's audited `chain.validation.arguments_too_large`. An over-bound line with its `id` past the first 64 KiB gets no reply, and the valid request after it is answered. `arguments` sent as `[1]`, `"x"`, `3` or `null` gets the chain's audited envelope, never `INVALID_PARAMS`. Repeated `params` and `arguments` members dispatch the last occurrence's name and slice. |
| 6 | B2 | `uv run pytest -q packages/benchhand/tests/api/test_server_lifecycle.py` | End of input, SIGTERM and SIGINT each leave no process of the session 15 s later. With a fixture body still blocked at the end of the grace, the server still ends its job and provider, removes the token file and exits 0 by the exit deadline. A fixture provider that answers nothing and doesn't read its input leaves no process 15 s after the exit, on SIGTERM and on a second signal (010 FR-024). |
| 6b | B2 | `uv run pytest -q packages/benchhand/tests/server` | With `server.max_in_flight_calls` calls running, further calls wait and are admitted in arrival order. A call beyond `server.max_waiting_calls` gets `server.busy` with one stderr line and no audit entry. A waiting call that its client cancels before admission never reaches the chain and has no audit entry either. |
| 7 | B3 | `uv run pytest -q packages/benchhand/tests/api/test_project_session.py` | `--project`, one root, the working directory and `project.open` each bind with their source; a second folder is refused and the binding stays. A root that holds a record and arrives after initialisation, before the discovery deadline, outranks the working directory; a client with no `roots` binds the working directory. |
| 7b | B3 | same file, `-k late_budget` | A project bound by a late root, and in a fresh server by `project.open`, applies its `server.*` limits within their ceilings from the binding on (FR-040); a request between a lowered and the startup request bound is read before and refused after. A raised `server.shutdown_grace_s` applies. A `server.max_request_bytes` or `server.max_in_flight_calls` above its startup value keeps the startup value, the two limits that never exceed it. A value under the FR-038 cross-check keeps the startup value with `settings.limit_out_of_range`. A project lowering both `chain.max_arguments_bytes` to 256 KiB and `server.max_request_bytes` to 512 KiB keeps the startup request bound, and a call with 900 KiB of `arguments` gets the chain's envelope. |
| 8 | B3 | same file, `-k describe` | `schema://record/part` equals `contracts.describe` for that `$id`; an unknown `$id` is refused. |
| 9 | B4 | `uv run pytest -q packages/benchhand/tests/api/test_guide_resources.py` | `guide://stage/ground` equals `flow.guide` with `stage` `ground` (ruling D1). Before spec 008's `stage` argument lands (`STUB(bhn-rfso)`), the current stage's resource equals `flow.guide` and another stage is refused. |
| 10 | B5 | `uv run pytest -q packages/benchhand/tests/api/test_jobs_tools.py` | On a job started through spec 004's job service, a `jobs.result` call is dropped, a new client fetches its status and result by id, and the outer `jobs.result` has its own audit entry while the inner digest is unchanged. `jobs.status`, `jobs.result` and `jobs.cancel` from `server.max_in_flight_calls` threads at once all answer, with no `sqlite3.ProgrammingError`. A `jobs.cancel` on a job that ignores TERM holds the job thread, and on SIGTERM the `jobs.status` queued behind it gets `refused` and never runs, and the process exits by the exit deadline. No `jobs.start` is listed. |
| 11 | B5c | same file, `-k jobs_start_flag` | After spec 004's flag lands (C10): with `jobs-start` off (ruling D2), `jobs.start` is not in `tools/list`, and a call to it gets the chain's refusal. |
| 12 | B6 | `uv run pytest -q packages/benchhand/tests/api/test_server_http.py` | Two clients share one session; a request with no token, a foreign `Host` or a foreign `Origin` is refused before MCP handling; the token never appears on stderr. A job seeded through the child server's own job service, by client A calling the test-only `fixture.jobs_seed` over HTTP, is read and cancelled by client B over HTTP. On 2026-07-28 each request's client metadata is used for that request only. With `server.max_request_bytes` at 8 MiB, a 6 MiB `tools/call` gets the chain's envelope, not a 413, and so does a call whose 5 MiB `params._meta` keeps the body the SDK sees above 4 MiB. (The seeded-secret check of `Host` and `Origin` is superseded by ADR-0026; see FR-047.) The arguments-placeholder and repeated-member cases of row 5 pass over HTTP too. |
| 13 | B6 | same file, `-k no_mcp_header` | No bundled input schema carries `x-mcp-header`. |
| 14 | B7 | `uv run pytest -q packages/benchhand/tests/api/test_server_conformance.py` | Every tool of the `mcp` view, once valid and once invalid, on each supported protocol revision: an envelope that validates, its audit entry and its stamp, and no protocol error. (The seeded-secret check is superseded by ADR-0026; see FR-047.) |

## By hand, for the phase review

1. `uv run benchhand mcp --project <copy of a record>` from a terminal, with a client such as the MCP inspector
   attached over stdio.
2. Call `project.open`, `flow.guide` and one record write, then approve one gate in chat with `flow.transition`
   (SC-010).
3. Close stdin and check that no process remains.
4. Record the result of SC-004 and the timings of SC-005 in `docs/phases/phase-3.md`, with one line for each named gap, as the
   Phase 3 checklist of plan.md and bead `bhn-y4ezz` list them, each with the test that shows its bound:
   - FR-016: a transport that keeps no original bytes can't detect a duplicate key. None in Phase 3.
   - FR-038: a request over the request bound gets no audit entry, and its id is answered only within the first 64 KiB.
   - FR-039: the `server.busy` refusal gets no audit entry, and neither does a waiting call that its client cancels
     before it is admitted. The budget tests of `packages/benchhand/tests/server` show both: a call beyond
     `server.max_waiting_calls` gets `server.busy` and no audit entry, and a cancelled waiting call never reaches the
     chain and leaves no audit entry.
   - FR-006: a call still running when the server exits gets no audit entry. A job operation refused as `shutting-down`
     has one.
