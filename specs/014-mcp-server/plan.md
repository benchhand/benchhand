<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: MCP server

**Branch**: `specs/014-mcp-server` | **Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/014-mcp-server/spec.md`, owner's list item 24 (Phase 3). Clarify
signed off by the owner on 2026-12-03 (Inbox msg_01M8XNWNK0KM2SY9QF6R3V9KPG).

## Summary

`benchhand mcp` becomes a real MCP server. It hosts spec 011's chain, which is on `main`, and adds no step of its
own. The plan builds it in this order:

1. **B1, contracts and the binding seam.** The `project.open` and `contracts.describe` contracts, the `server`
   settings table with its five limits, and the ports a body needs from its edge, carried through `build_chain`'s
   `RunInputs` (analyze amendment A1). `main` already has that binding seam, which spec 009's `debug call` uses.
2. **B2, the stdio server.** Launch, a bounded stdio transport that keeps each request's original argument bytes,
   negotiation, the instructions, the tool list from the registry's `mcp` view, the call path into the chain with
   the in-flight budget, result delivery, and shutdown.
3. **B3, the session and its project.** Project resolution, `project.open` and the read-only state, plus the
   `contracts.describe` body and the schema and accepted-values resources over it.
4. **B4, guide resources and prompts** over `flow.guide`, with the `stage` argument spec 008 adds (ruling D1). The
   record resources follow in **B4b** once `record.read` (epic `bhn-32ac`) is registered.
5. **B5, the jobs tools** (bead `bhn-3ca0.1`): `jobs.status`, `jobs.result` and `jobs.cancel` in Phase 3, on
   their own. **B5c** binds `jobs.start`'s body behind the flag `jobs-start`, off by default, once spec 004's flag
   lands (ruling D2). Phase 4 lifts the flag, and `jobs.start`'s replay cases follow in **B5b** (spec 004 lead
   decision LD2).
6. **B6, loopback HTTP**: `--http` with the bearer token, the `Host` and `Origin` checks, one shared session, and the
   second-connection cancel on a job started through spec 004's job service.
7. **B7, conformance and the Phase 3 gate**: every registered tool through the server, the refused start, each
   protocol revision, the timing criteria and the chat-only slice.

The server is built on the MCP Python SDK's low-level `Server`, never on its decorated tools, because those build
their own argument models (research R1).

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand/pyproject.toml`; ruff `target-version =
"py312"`). TypeSpec 1.18.0 for the contracts.

**Primary Dependencies**:

- New: `mcp` 2.3.0, pinned exactly (MIT). That is the SDK v2 the design plan names (§11) and the probe uses
  (`tools/probe/probe.py:9`). It brings `anyio`, `starlette`, `uvicorn`, `sse-starlette`, `httpx2`, `pyjwt`,
  `opentelemetry-api` and `mcp-types` with it. Each licence is checked when the dependency is added (research
  R10). The exact pin and its transitive dependencies (`starlette`, `uvicorn`, `pyjwt`, `opentelemetry-api`) need
  the owner's go-ahead at the implement step, before the first task adds the dependency (AGENTS rule on new
  dependencies). That owner item is bead `bhn-3ca0.speckit.implement.1`; it doesn't block the plan.
- Existing: `benchhand-core` (the chain, the registry, the limit registry, the job service, the project layout),
  `benchhand-contracts` (the bundled schemas and models), and `benchhand.flags` (OpenFeature over `flags.yaml`).
- The shared digest helper `benchhand_core.record.evidence.fingerprints.digest` is the only digest used, for the
  schema digest in `contracts.describe`'s payload. No second copy is written.

**Storage**: none of its own. The session lives in memory. The `--http` token is one file in the user's state
folder, mode 0600, removed by shutdown's explicit cleanup (research R7, R11). The audit, jobs and retrieve handles
belong to specs 011, 004 and 008.

**Testing** (`docs/testing.md`):

- unit tests in `packages/benchhand/tests/server/` for the transport reader, project resolution and the budgets;
- API tests in `packages/benchhand/tests/api/`: a scripted MCP client over a real stdio child, and an
  in-memory client for the cheap cases. They run against a fixture registry folder (`ToolRegistry.load(...,
  folder=...)`) until every shipped descriptor has a body;
- the import rule `tests/test_call_path_imports.py` gains the server modules, which it already expects
  (`EDGE_PACKAGES`);
- the Phase 3 acceptance over the shipped registry (B7), and the record-copy run for the phase review.

**Prototype cases ported as behaviour** (the prototype has no server, so only these apply):

| Oracle | New case | FR |
| --- | --- | --- |
| `reference/skills/cad-model/tests/test_output_budget.py:167`, the budget accepts its limit and refuses one byte more | `test_request_bound_accepts_its_limit_and_refuses_one_byte_more` | FR-038 |
| `test_output_budget.py:116`, a symlinked root counts like its resolved form | `test_symlinked_project_option_binds_its_resolved_folder` | FR-026 |
| `test_output_budget.py:228`, the full JSON file equals the plain output | `test_text_block_equals_structured_envelope` | FR-021, FR-023 |
| `reference/skills/cad-model/tests/test_cli_surface.py:85`, `--json` prints the full result whatever the output mode says | `test_result_carries_the_whole_envelope_whatever_its_size_below_the_bound` | FR-024 |
| `test_cli_surface.py:257`, an interrupt propagates | `test_sigint_ends_jobs_and_providers_and_exits_zero` | FR-006 |

`reference/harness/test_generate.py` and `reference/agents/` belong to host install (Phase 6, list item 41). Nothing
from them is ported here.

**Target Platform**: macOS and Linux natively, Windows through the container (spec 010, FR-069). Signal handling
(FR-006) is POSIX; the job service is POSIX only.

**Project Type**: the edge module `benchhand.server` in `packages/benchhand`, which design plan §2 names as the CLI
and MCP server package, plus tool bodies in `benchhand_core.tools`.

**Performance Goals**: `initialize` doesn't wait for provider warm-up (SC-004, amended 2026-12-20: shown with a held-open
warm-up, no time budget). The overhead of the edge per call has no time budget (amended 2026-12-20, bhn-92cn8: it was "under 2 ms beside the chain's 5 ms", an estimate, and no test asserted it).

**Constraints**:

- Ruff at zero: `C901` 10, `PLR0912` 12, `PLR0915` 50, `PLR0913` 5. `just typecheck` clean.
- No server module imports a tool body (FR-014; the import rule).
- No second validation, audit or provenance (011 FR-057). The SDK's own argument and output checks stay off
  (research R1).
- stdout carries only protocol messages (FR-005).
- Limits come from spec 009's registry (ADR-0024). A value read before its entry exists carries
  `STUB(bhn-ektj)`.

**Scale/Scope**: 109 catalogue tools, about 25 of them Phase 3. One process per harness session. Hosts sent one call
at a time in probe run 1.

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The server is the one workflow surface and the runner (FR-001, FR-002). Guidance arrives through the instructions and `flow.guide` (FR-010, FR-032). Every call goes through the chain (FR-015, FR-031). Plain tool calls work alone (FR-034). |
| II. Contracts have one source | Pass | The two new tools and the `server` table are TypeSpec (B1). The listing serves the bundled schemas unchanged (FR-011). No shape is written by hand in Python. |
| III. Every integration is a provider | Pass | The server calls no provider itself; spec 010 owns them, and the server only ends them at shutdown (FR-006). |
| IV. The flow is data, gates guide | Pass | The server holds no stage rule. The read-only sandbox is reported, never enforced (FR-029). |
| V. Results are honest | Pass | A result is a tool error only for status `error` (FR-022). The envelope is never cut or rewritten at the edge (FR-024). |
| VI. The record is the truth | Pass | The session is memory only. Record resources go through `record.read` (FR-052). |
| VII. STEP is primary | Not affected | No geometry. |
| VIII. Rewrite to the prototype's behaviour | Pass | The prototype had no server. The five cases above are ported as behaviour. |
| IX. Tests test real behaviour | Pass | API tests drive a real stdio child or an in-memory client through the real chain. No test of the SDK itself. |
| X. Public by default | Pass | No argument value, secret or path above a root on stderr (FR-005). The token stays in a 0600 file (FR-042). The secret scan of FR-047 is superseded by ADR-0026. SPDX headers on every new file. |
| Quality constraints | Pass | Python only; ruff and pyright; flags through `benchhand.flags`; cross-cutting HTTP concerns in ASGI middleware. |

## Project Structure

### Documentation (this feature)

```text
specs/014-mcp-server/
├── spec.md
├── plan.md            # this file
├── research.md        # Phase 0
├── data-model.md      # Phase 1
├── quickstart.md      # Phase 1
└── checklists/requirements.md
```

No `contracts/` folder here: the shapes live only under the repository's `contracts/` (ADR-0017).

### Source code (repository root)

```text
contracts/
├── server/project-open.tsp          # B1, new 0.1.0: ProjectOpenInput, ProjectOpenPayload, the descriptor
├── server/contracts-describe.tsp    # B1, new 0.1.0: DescribeInput, DescribePayload, the descriptor
└── config/benchhand.tsp             # B1, minor: the `server` table

packages/benchhand-core/src/benchhand_core/
├── middleware/build.py              # on main: build_chain(RunInputs); B1 adds the ports to RunInputs
└── tools/
    ├── wiring.py                    # on main: BODIES, the name-to-factory table; B1 adds the two new names
    ├── ports.py                     # B1: the ports a body may need from its edge (session, jobs)
    ├── project_open.py              # B3
    ├── contracts_describe.py        # B3
    └── jobs.py                      # B5, B5c: the job bodies over spec 004's operations, and the job thread port

packages/benchhand/src/benchhand/server/
├── __init__.py                      # B2: serve(options), the entry spec 009's launcher hands over to
├── stdio.py                         # B2: the bounded stdio transport
├── calls.py                         # B2: tools/call into the chain, budgets, result delivery
├── listing.py                       # B2: tools/list from the mcp view
├── lifecycle.py                     # B2: signals and shutdown
├── session.py                       # B3: ServerSession, ProjectBinding, resolution, client profiles
├── resources.py                     # B3, B4: resources and prompts over baseline tools
└── http.py                          # B6: the loopback ASGI app, bearer token, Host and Origin checks

packages/benchhand/tests/server/ and packages/benchhand/tests/api/
```

## Contracts (TypeSpec under `contracts/`)

Each delta is one bump of one file. The fields are in [data-model.md](data-model.md).

| # | File | Delta | Bump | Owner | Block |
| --- | --- | --- | --- | --- | --- |
| C1 | `contracts/server/project-open.tsp` | New: `ProjectOpenInput`, `ProjectOpenPayload`, the `project.open` descriptor const | new at `0.1.0`, provisional | spec 014 | B1 |
| C2 | `contracts/server/contracts-describe.tsp` | New: `DescribeInput`, `DescribePayload`, the `contracts.describe` descriptor const | new at `0.1.0`, provisional | spec 014 | B1 |
| C3 | `contracts/config/benchhand.tsp` | Adds the optional `server` table, `ServerSettings`, with five fields | minor (widens) | spec 014 | B1 |
| C4 | `contracts/server/project-open.tsp` | No bump at registration: the contract stays at 0.x (the earlier promotion to stable is superseded; ADR-0026, cut 13) | none | spec 014 | B3 |
| C5 | `contracts/server/contracts-describe.tsp` | No bump at registration: the contract stays at 0.x (the earlier promotion to stable is superseded; ADR-0026, cut 13) | none | spec 014 | B3 |
| C6 | `contracts/envelope/envelope.tsp` | No bump at registration: the contract stays at 0.x (the earlier promotion to stable is superseded; ADR-0026, cut 13) | none | spec 008 | B2 |
| C7 | `contracts/env/doctor.tsp`, `contracts/env/setup.tsp`, `contracts/rules/*.tsp` | No bump at registration: the contract stays at 0.x (the earlier promotion to stable is superseded; ADR-0026, cut 13) | none | spec 009 | B2 |
| C8 | `contracts/flow/guide.tsp` | Adds optional `stage` to `GuideRequest` (ruling D1; cross-epic request on `bhn-rfso`) | minor (widens) | spec 008 | B4 |
| C9 | `contracts/flow/guide.tsp`, `contracts/envelope/retrieve.tsp` | No bump at registration: the contract stays at 0.x (the earlier promotion to stable is superseded; ADR-0026, cut 13) | none | spec 008 | B4 |
| C10 | `contracts/jobs/tools.tsp` (bead `bhn-1i5p`) | Landed: `jobs.start`'s descriptor carries flag `jobs-start`, off until Phase 4 (ruling D2), and `flags.yaml` defines it off | minor | spec 004 | B5c |
| C11 | `contracts/jobs/tools.tsp` | No bump at registration: the contract stays at 0.x (the earlier promotion to stable is superseded; ADR-0026, cut 13) | none | spec 004 | B5 |

Every other tool contract (spec 001's flow tools, spec 003's version tools, spec 005's profile tools, spec 007's
validation tools) stays at 0.x: no PR promotes it to `1.0.0` (ADR-0026, cut 13; a break bumps the minor version). B7 checks that each
listed tool's contract is at the compatible version the server requires, not that it is `1.0.0`. C8 and C10 are changes to other specs' contracts. Each is that spec's
change, with its own review, and this spec edits neither file. Until each lands, this spec works behind a stub (see
"Lead rulings" below). A file that two deltas touch takes them in separate PRs, one bump each.

## Build order and phases

| Block | Phase | Needs | Delivers, and what others block on |
| --- | --- | --- | --- |
| **B1. Contracts and the binding seam** (lands first) | 3 | spec 011's registry (`bhn-hrzx`, closed) and limit registry | C1 to C3, the five `server.*` limit entries, the ports through `build_chain`'s `RunInputs`, and the two new tools bound as hidden placeholders in `wiring.py` until their bodies land (FR-062). Every spec that binds a Phase 3 body adds it to `wiring.py`, as on `main`. |
| **B2. The stdio server** | 3 | B1; spec 009's bodies for the three registered descriptors (`bhn-95yf` and its admin peers) for the shipped start. Spec 008's envelope at its final 0.x (`bhn-9l9`) is the version that fixture development and public registration both use. **Public registration, the shipped registry served to a real client, needs C6, the envelope's compatible 0.x version (not `1.0.0`; ADR-0026, cut 13).** | `serve()` that spec 009's launcher (`bhn-n48f`) hands over to; the transport, negotiation, instructions, listing, call path, budgets, result delivery, the telemetry boundary and shutdown. The tests of research R2 (both bounds apart, a whitespace-heavy `arguments` over the chain's bound, the byte-exact slice, a late `id` past the 64 KiB prefix followed by a valid request) and of R11 (exit and cleanup by the exit deadline with a worker still blocked at the end of the grace, the token file removed; a provider that answers nothing exits with the server, on the deadline and on a second signal, under spec 010 FR-024). The wire tests of the arguments placeholder over stdio: `[1]`, `"x"`, `3` and `null` as `arguments` each get the chain's audited envelope, never `INVALID_PARAMS` (research R2, 011 FR-036). Repeated `params` and `arguments` members dispatch the last occurrence's name and slice. **`bhn-n48f` and the parity swap `bhn-ne1a` block on `serve()`.** Runs on a fixture registry until every shipped descriptor has a body and C6 has landed. |
| **B3. Session, `project.open`, `contracts.describe`** | 3 | B2; spec 003's `ProjectLayout` (on `main`) | Project resolution, root discovery outside tool calls with the working directory held back until it ends (research R8), the read-only state, both bodies, the schema and accepted-values resources, C4 and C5. Tests of a late root that outranks the working directory, of a client with no `roots`, and of the one discovery deadline. The budget swap of research R12: a project bound late by a root and by `project.open` applies its `server.*` values within their ceilings with the binding in one step (FR-040), so a raised `server.shutdown_grace_s` applies. The two exceptions are `server.max_request_bytes` and `server.max_in_flight_calls`, which never exceed their startup values, because the SDK's body cap and the worker pool are fixed at start (research R7, R4). A value under the FR-038 cross-check keeps the startup value with `settings.limit_out_of_range`. A project that lowers both `chain.max_arguments_bytes` and `server.max_request_bytes` keeps the startup request bound, because the check uses the bound the chain enforces until `bhn-ektj`, and a request under that enforced bound passes. |
| **B4. Guide resources and prompts** | 3 | B3; spec 008's guide service (`bhn-gnok`) and instructions (`bhn-a6dy`). The named-stage reads need C8 (spec 008, `bhn-rfso`); until it lands they run behind `STUB(bhn-rfso)` | `guide://stage/<stage>`, `/benchhand:stage`, C9. The swap of `STUB(bhn-rfso)` for the `stage` argument once C8 lands. |
| **B4b. Record resources** | 3 | B4; `record.read` registered by epic `bhn-32ac` | The record resources over `record.read` (FR-033, FR-052). |
| **B5. The jobs tools, Phase 3 part** (bead `bhn-3ca0.1`) | 3 | B2. Spec 004's operations (`bhn-rgjg`, `bhn-mol-zg6.4`) and descriptors (`bhn-1i5p`). Spec 011's finaliser (`bhn-zjg6`). Spec 008's builder (`bhn-9l9`). Not C10. | The bodies of `jobs.status`, `jobs.result` and `jobs.cancel`, landed on their own, and the `JobServicePort` with its job thread (research R4). No `jobs.start` body. Tests of a dropped `jobs.result` call and a reconnect on a job started through spec 004's job service, of the outer `jobs.result` audit beside the inner digest, of the request budget at dispatch, of concurrent job operations from `server.max_in_flight_calls` worker threads, and of a busy job thread at shutdown: a `jobs.cancel` on a job that ignores TERM holds the thread, a queued `jobs.status` behind it gets `refused` and never runs, and the process exits by the exit deadline (research R11). C11. |
| **B5c. `jobs.start` bound behind its flag** | 3 | B5; C10 landed on `bhn-xh0h`, so `jobs.start`'s descriptor carries `jobs-start` | `jobs.start`'s real body in `wiring.py`, in place of the `_not_built` stub that ships behind the flag today. A test that with `jobs-start` off, `jobs.start` is neither listed nor callable, and a test with the flag on in a test fixture that starts a synthetic job kind. |
| **B5b. `jobs.start` and its replays** | 4 | B5c; Phase 4 lifting `jobs-start`; the first registered job kind | `jobs.start` listed, the replay branches, and the dropped starting call. |
| **B6. Loopback HTTP** | 3 | B2, B3, B5 | `--http` on loopback, the token file, the `Host`, `Origin` and bearer checks as ASGI middleware, the shared session, per-request client metadata on 2026-07-28 (FR-041, FR-042, FR-050, FR-008). The SDK's body cap set from the startup budget, with tests above its 4 MiB default, one of them with a body the SDK still sees above 4 MiB after the placeholder (research R7). benchhand's own `Host` and `Origin` check ahead of the SDK's, and nothing else on the SDK's log: the log filter and the seeded-secret test of FR-047 are superseded by ADR-0026. The second-connection test of FR-051 and SC-008 against a `--http` child process: client A, over HTTP, calls a fixture tool `fixture.jobs_seed` that exists only in the test registry folder and starts a job through the child's own `JobServicePort`; client B, also over HTTP, reads its status and cancels it. The arguments-placeholder and repeated-member tests over HTTP. A test that no bundled input schema carries `x-mcp-header` (research R7). |
| **B7. Conformance and the Phase 3 gate** | 3 | B2 to B6 and B5c; every Phase 3 tool body registered; C6 at its compatible version; C8 landed and `STUB(bhn-rfso)` swapped | FR-044 to FR-046, FR-051, SC-001 to SC-006 and SC-008 to SC-010; spec 011's entry-surface check for MCP (011 FR-060); the Phase 3 checklist lines for the named gaps (below); each listed tool's contract is at the compatible version the server requires, not `1.0.0` (the check stated above). A check that `STUB(bhn-rfso)` is gone and `jobs.start` isn't listed. |

Delivery order:

1. B1.
2. B2, on a fixture registry. Its public registration waits on C6.
3. B3 and B5, in parallel. B5 doesn't wait on C10.
4. B4 and B6. B4 doesn't wait on C8: it lands with `STUB(bhn-rfso)`.
5. B4b, when `bhn-32ac` lands.
6. Each when its contract change lands: B4's swap of `STUB(bhn-rfso)` when C8 lands on `bhn-rfso`, and B5c when C10
   lands on `bhn-xh0h`.
7. B7, at the Phase 3 gate, after both.

B5b is Phase 4.

### Phase 3 checklist: named gaps

B7 writes each of these as one line in the Phase 3 phase doc, with the test that shows its bound:

- FR-016: a transport with no original bytes can't detect a duplicate key. None in Phase 3.
- FR-038: a request over the request bound gets no audit entry. Its id is answered only when it is in the first
  64 KiB (research R2).
- FR-039: the `server.busy` refusal gets no audit entry, and neither does a waiting call its client cancels before it
  is admitted.
- FR-006: a call still running when the server exits at shutdown gets no audit entry (research R11). A job
  operation refused as `shutting-down` has one.

### What lands first for other specs

- The ports through `RunInputs` (B1): every spec whose body needs the session or the job service.
- `serve()` (B2): spec 009 `bhn-n48f` (the `mcp` launcher) and `bhn-ne1a` (the parity swap).
- The `server` table (B1): spec 009's limit registry tests (`bhn-ektj`) see the five new entries.

## Cross-spec interfaces and mismatches

| # | With | Mismatch | Effect | Resolution |
| --- | --- | --- | --- | --- |
| M1 | 008 | `GuideRequest` has `role` and `unit` and no `stage` (008 data-model.md:161). FR-032 and User Story 5 read `guide://stage/<stage>` for any stage. | The per-stage resource needs a `stage` argument on `flow.guide`. | Lead ruling D1: spec 008 adds the argument (C8); `STUB(bhn-rfso)` until it lands. |
| M2 | 004 | LD2 lists `jobs.start` in Phase 4, and FR-035 binds all four. The registry refuses an entry without a body (011 FR-070), so `jobs.start`'s descriptor in `bhn-1i5p` needs a body from Phase 2 on. | Without a flag, `jobs.start` is listed in Phase 3. | Lead ruling D2: spec 004 flags the descriptor `jobs-start` (C10). No `jobs.start` body is bound before C10, and its entry enters the shipped registry only with its body in B5c. The binding of FR-035 is split between B5, B5c and B5b. |
| M3 | 009 | 009 plan M13 asks for a library call that binds every body in process, without the server. | `debug call` can't share the path otherwise. | Met on `main` by `build_chain` and spec 009's `build_edge` (amendment A1). |
| M4 | 008 | 008 plan M12 asks for the instructions verbatim, at most one text copy of the envelope, and `result.retrieve` registered with the others. | | Met: FR-010, FR-023 (clarify Q4), and `result.retrieve` is bound in `bindings.py` by spec 008. |
| M5 | 011 | 011 research R13: the SDK's own validation must stay off. | | Met: the low-level server validates no argument or output, and FastMCP isn't used (research R1). |
| M6 | 009 | Every descriptor in `registry.json` needs a body, and `env.doctor`, `env.setup` and `rules.compile` have none on `main`. | The shipped server can't start before spec 009's bodies land. | B2 runs on a fixture registry; the shipped start test is in B7. |
| M7 | spec | FR-008 first kept one client profile in the session, but with `--http` several clients share one session (FR-050), and the 2026-07-28 revision is stateless. | One profile per session, or per TCP connection, is wrong on HTTP. | FR-008 amended at plan review round 1: per-request metadata on 2026-07-28, and an initialisation profile only per legacy logical MCP session (data-model.md). |
| M8 | 008 | *Superseded by ADR-0026, cut 13: C6 no longer moves the envelope to `1.0.0`.* The first listing gates on the envelope's compatible version. | Listing shipped tools on a 0.x envelope is accepted while benchhand is pre-release (the earlier risk is superseded). | B2's public registration waits on the envelope's compatible version (C6); fixture development runs on the final 0.x. |
| M9 | 011, 009 | A project may lower `chain.max_arguments_bytes` too, and the chain reads that bound today as a constant marked `STUB(bhn-ektj)` (`packages/benchhand-core/src/benchhand_core/middleware/parse.py:22`). | The FR-038 cross-check at a late binding needs the project's value. | Superseded by amendment A2: `bhn-ektj` is closed, and the cross-check uses the bound of the chain the binding snapshot installs. |

## Constitution Check (after design)

| Principle | Result | Note |
| --- | --- | --- |
| I | Pass | `bound_registry()` sits behind the middleware gate, so the edge reaches bodies only through the chain. |
| II | Pass | C1 to C3 are TypeSpec. Resource content is the same payload as its baseline tool. |
| V | Pass | A request over the bound is refused, never truncated (FR-038). |
| X | Pass | The SDK's OpenTelemetry middleware is removed, so nothing leaves the machine (research R6). |

No violation needs a justification.

## Lead rulings on the plan decisions (2026-12-03)

Both decisions are ruled. They are requirements, not open questions (comment on epic `bhn-3ca0`).

- **D1 = A. A stage argument for `flow.guide`** (M1, FR-032). Spec 008 adds an optional `stage` to `GuideRequest`
  in `contracts/flow/guide.tsp` (C8, minor, widens), with its own review. The cross-epic request is posted on
  spec 008's epic `bhn-rfso`. A read of `guide://stage/<stage>` calls `flow.guide` with that stage, and the `stage`
  prompt does the same.
  - **Stub.** Until C8 lands, B4 carries `STUB(bhn-rfso)`: it lists the current stage's resource only and calls
    `flow.guide` without a stage. A read of any other stage is `refused`, naming the current stage.
  - **Delivery.** B4 lands with the stub. Its swap to the `stage` argument waits on C8, and B7 waits on the swap.
- **D2 = A. `jobs.start` behind a flag** (M2, FR-035). Spec 004 puts `jobs.start`'s descriptor in
  `contracts/jobs/tools.tsp` behind the feature flag `jobs-start`, off by default until Phase 4 (C10, minor), with
  its own review. The cross-epic request is posted on spec 004's epic `bhn-xh0h`. This spec binds `jobs.start`'s body
  behind that flag (011 FR-013), so with the flag off the tool is neither listed nor callable.
  - **No stub.** A refusing body would still be listed, which FR-035 forbids. C10 has landed, so the `_not_built`
    stub on `main` is hidden by the flag; B5c replaces it with the real body. `jobs.status`, `jobs.result` and
    `jobs.cancel` land in B5 on their own.
  - **Registry order.** The registry refuses a descriptor without a body (011 FR-070). So `jobs.start`'s entry
    enters the shipped registry only once C10 has put the flag on its descriptor, in B5c with its body. This
    assumes spec 004's descriptor for `jobs.start` doesn't reach the shipped registry before C10.
  - **Delivery.** B5 doesn't wait on C10. B5c waits on C10, and B7 waits on B5c, so the Phase 3 gate never lists
    `jobs.start`. B5b waits on Phase 4 lifting the flag.

The `mcp==2.3.0` pin is not a plan decision. It is an implement-time owner item, bead
`bhn-3ca0.speckit.implement.1` (Technical Context).

## Analyze amendments (2026-12-18)

The analyze pass applies the critique (C), the resilience review (S), the task review (T) and the checklists
(`analyze.md`). Where the text above disagrees with these, these win.

- **A1, the binding seam (C1).** `main` has the seam: `build_chain(RunInputs)` binds `wiring.BODIES`, and spec 009's
  `build_edge` calls it with the resolved limits. B1 adds the ports to `RunInputs` and the two new names to
  `wiring.py`. `bound_registry()`, `middleware/bound.py` and `tools/bindings.py` aren't built. Spec 009 owns the
  `debug` entry (FR-019).
- **A2, the binding snapshot (C2, T4).** A binding, at start or later, runs spec 009's edge builder for the bound
  project and swaps one snapshot with the binding: configuration, limits with `--limit` on top, registry and chain,
  provider host and request budget (FR-056). The FR-038 cross-check uses the argument bound of the chain that
  snapshot installs, not the `MAX_ARGUMENTS_BYTES` constant of M9 (`bhn-ektj` is closed). A
  project file that fails the loader's check refuses the binding (FR-040). This replaces the budget-only swap of research R12.
- **A3, the Phase 3 surface (C3).** No later-phase or unbuilt tool is listed at the gate; an unbuilt body is a
  `PlaceholderBody` (FR-062). `provider.cli` is spec 010's to hide. B7 checks the view against the expected
  inventory (FR-044).
- **A4, the stage check (C4).** The chain carries spec 001's check once spec 011's swap `bhn-ibwg` lands (FR-059).
  B7 shows `version.seal` on both sides of it.
- **A5, warm-up and provider authority (C8, S1).** The provider host comes from the binding snapshot, and spec 010's
  warmer warms only the runnable selection (FR-003, FR-054).
- **A6, resources and prompts (C5, C6).** Delivery and parity follow FR-060. The non-current-stage guide is spec
  008's reference answer (FR-032), part of the C8 request on `bhn-rfso`.
- **A7, the transports (S3, S4, S5).** The argument slice travels with its request (FR-057), request memory is
  bounded and an HTTP body read takes a waiting slot (FR-058), and the token stays in the transport (FR-063).
- **A8, shutdown (S6).** Normal and forced stop are separate guarantees (FR-006). Intake stops, and the token is
  removed, at the first signal.
- **A9, the session's client state (S7).** Sandbox hints stay on the requesting profile, legacy profiles end with
  their SDK session, and the first binding has one atomic winner (FR-008, FR-026, FR-029).

## Existing beads mapped to plan blocks

Not reparented now. At the tasks step they move under the implement step with `--spec-id 014-mcp-server`, or
stay with their own spec and get a `blocks` edge.

| Bead | Owner | Block | Note |
| --- | --- | --- | --- |
| `bhn-3ca0.1` jobs tools handoff | 014 | B5, B5c, B5b, B6 | Split at tasks: the Phase 3 part (status, result, cancel, reconnect, budget, concurrent operations; `jobs.start` behind its flag; the second-connection cancel over `--http` on a seeded job) and the Phase 4 part (start, replays, the dropped starting call). |
| `bhn-3ca0.2` remote HTTP listeners | 014 | none | Post-Phase 3, out of scope. |
| `bhn-n48f` mcp launcher | 009 | blocks on B2 | |
| `bhn-li5a` debug call | 009 | blocks on B1 | |
| `bhn-y6x2` read-only subcommands | 009 | blocks on B1 | |
| `bhn-ne1a` debug-call parity swap | 009 | blocks on B2 | |
| `bhn-95yf` env.doctor body | 009 | B2 needs it for the shipped start | |
| `bhn-aeb9` import rule | 011 | closed; B2 extends its edge list | |
| `bhn-zjg6` result finaliser | 011 | B5 needs it | |
| `bhn-9l9` envelope builder | 008 | B2 (C6) and B5 need it | |
| `bhn-gnok` guide service, `bhn-a6dy` instructions | 008 | B4, and B2 for the instructions | C8 lands through the cross-epic request on `bhn-rfso`. |
| `bhn-pmpp` `result.retrieve` API test | 008 | B7 runs it through the server | |
| `bhn-1i5p`, `bhn-rgjg`, `bhn-mol-zg6.4` | 004 | B5 | C10 lands through the cross-epic request on `bhn-xh0h`. |
| `bhn-3ca0.speckit.implement.1` `mcp` pin review | 014 | B2 | Owner go-ahead on `mcp==2.3.0` and its transitive dependencies, before the first implement task. |
| `bhn-ektj` limit swap | 009 | B1 registers the `server` entries | |
| `bhn-i9x4` docs/specs page | lead | none | Deferred by lead ruling 2026-12-03. |

## Extension hooks

`.specify/extensions.yml` registers two optional `after_plan` hooks, `speckit.agent-context.update` and
`speckit.critique.run`. Neither was run; the critique step of the molecule covers the second.

## Complexity Tracking

None.
