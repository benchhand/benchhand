---
spec: mcp-server
title: MCP server
status: draft
capabilities:
  - mcp-server
  - project-session
questions: []
rules: []
issues:
  closes: []
  defers: []
blocks:
  - id: MS-1
    title: Contracts, limit entries and the binding seam
    size: M
    requirements: [REQ-9, REQ-10, REQ-13]
    depends_on: []
  - id: MS-2
    title: The stdio server
    size: L
    requirements: [REQ-1, REQ-2, REQ-3, REQ-4, REQ-5, REQ-6, REQ-7, REQ-13, REQ-15, REQ-16]
    depends_on: [MS-1]
  - id: MS-3
    title: Session, project.open and contracts.describe
    size: M
    requirements: [REQ-8, REQ-9, REQ-10, REQ-13]
    depends_on: [MS-2]
  - id: MS-4
    title: Guide and schema resources and the stage prompt
    size: M
    requirements: [REQ-11]
    depends_on: [MS-3]
  - id: MS-5
    title: Record resources over record.read
    size: S
    requirements: [REQ-11]
    depends_on: [MS-4]
  - id: MS-6
    title: The jobs tools, Phase 3 part
    size: M
    requirements: [REQ-12, REQ-13, REQ-16]
    depends_on: [MS-2]
  - id: MS-7
    title: jobs.start bound behind its flag
    size: S
    requirements: [REQ-12]
    depends_on: [MS-6]
  - id: MS-8
    title: Loopback HTTP
    size: M
    requirements: [REQ-14, REQ-13]
    depends_on: [MS-2, MS-3, MS-6]
  - id: MS-9
    title: Conformance and the Phase 3 gate
    size: M
    requirements: [REQ-17]
    depends_on: [MS-3, MS-4, MS-5, MS-6, MS-7, MS-8]
---

# MCP server

Baseline: pointers checked against `main` at `d5ed596b`.

This is the capability page of Spec Kit spec `specs/014-mcp-server`. Where the two differ, the Spec Kit spec holds the decision. Its blocks B1 to B7 and this page's blocks MS-1 to MS-9 are mapped in `specs/014-mcp-server/plan.md#build-order-and-phases`. The page lists the two capabilities as specced. Both are Phase 3, so they are outside the Phase 2 capability table of `phase-2.md`. That page still lists the spec, its capabilities and its block graph, and no Phase 2 register entry is joined to them.

**Status.** The PR that adds this page ships the `mcp==2.3.0` dependency pin in `packages/benchhand/pyproject.toml` (with `uv.lock`) and documentation only. It ships no server, no session and no `benchhand mcp` launcher. The catalogue marks `mcp-server`, `project-session` and the `benchhand mcp` commands as planned (`docs/architecture/capabilities.md`), and the requirements, interfaces and blocks below describe that planned behaviour, not code on `main`.

## Capabilities

- [`mcp-server`](../architecture/capabilities.md#mcp-server) (planned): `benchhand mcp` on stdio, or loopback streamable HTTP with `--http`, built on the MCP Python SDK v2. It will register each tool's schemas from the contracts, host spec 011's chain for every call, and return the envelope. Contracts: `envelope/envelope.schema.json`, and the MCP tool inputs and outputs.
- [`project-session`](../architecture/capabilities.md#project-session) (planned): resolve the project the server works on, from `--project`, the client's roots or the working directory, or from a `project.open` call. Tool: `project.open`.

## Problem and users

The prototype had no MCP server: agents ran skill scripts from prose (`specs/014-mcp-server/spec.md#current-state`). Nothing in the workflow runs until a host can reach the server, and a path around spec 011's chain would lose validation, the stage check, audit and provenance.

- **The agent** connects, reads the server instructions and calls `flow.guide`, and every call takes the one path through the chain.
- **The user** starts `benchhand mcp` from a harness config, with or without a project folder, and closes the session cleanly.
- **A maintainer** gets one server process that is the runner for jobs and providers, with budgets that bound a request and the calls in flight.

## Requirements

- **REQ-1.** `benchhand mcp` starts one server process that speaks MCP on stdin and stdout, is the runner for jobs and providers, answers `initialize` before provider warm-up finishes, and writes nothing but protocol messages to stdout. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/design-plan.md#steps-phased`, `docs/adr/0004-server-is-runner.md#adr-0004-the-mcp-server-process-is-the-runner`, `docs/adr/0010-stdio-transport.md#adr-0010-stdio-transport-by-default`.
- **REQ-2.** The server loads the registry at start and refuses to start when a body has no descriptor: it exits non-zero, writes the finding codes to stderr and lists no tool. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `specs/014-mcp-server/spec.md#functional-requirements`.
- **REQ-3.** The server is built on the MCP Python SDK v2 and negotiates 2026-07-28, 2025-06-18 and 2025-11-25. It reads client capabilities per request on 2026-07-28 and per logical MCP session earlier, and never sends elicitation, sampling or a request in the middle of a call. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/design-plan.md#steps-phased`.
- **REQ-4.** The `instructions` of the `initialize` result are spec 008's server instructions, byte for byte. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/adr/0011-guidance-from-server.md#adr-0011-guidance-comes-from-the-server`.
- **REQ-5.** The listed tools are exactly `ToolRegistry.view(mcp)`, each with its name, title, description, annotations and bundled schemas unchanged. The chain is built once over the whole flag-on registry, so dispatch refuses an `admin` tool, and no server module imports a tool body. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/adr/0017-contracts.md#adr-0017-contracts-are-generated-from-one-typespec-source-and-enforced`.
- **REQ-6.** A tool call reaches the chain with the tool name as sent, the original bytes of `arguments` where the transport keeps them, and a call context with surface `mcp` that no client value can set. An unknown or `admin` name goes to the chain, which answers with its audited envelope, not a protocol error. A client's cancel of a synchronous call doesn't interrupt its body. One in-process entry over the same chain, with surface `debug`, serves `debug call`. Source: `specs/014-mcp-server/spec.md#functional-requirements`.
- **REQ-7.** Every result carries the chain's envelope as structured content and as one text block of compact JSON. It is a tool error exactly when the envelope's status is `error`, and the server doesn't change or cut the envelope. It serialises the one unchanged value twice, as structured content and as the text block. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/adr/0018-baseline-and-no-forms.md#adr-0018-plain-tool-calls-are-the-baseline-forms-are-dropped-from-v1`.
- **REQ-8.** Each server process has one session with a random id. The session's project resolves from the first of these that holds a record: `--project`; the client root that holds a record (the one such root, or, when several do, the root equal to the working directory); the working directory. The working directory waits for the client's roots no longer than `server.roots_discovery_timeout_s`. A `--project` folder that holds no record is a start error. Exception: when several client roots hold records and none equals the working directory, the session stays unbound, even if the working directory itself holds a record. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/design-plan.md#steps-phased`.
- **REQ-9.** `project.open` is a `read` tool declared as a descriptor per spec 011. With no argument it reports the bound project, and with an absolute folder it binds an unbound session to a folder that holds a record. With no project bound its payload leaves out `root` and `source`. It is refused, with a reason and a next action, for a folder with no record and for a folder other than the bound project. It reports a read-only project when Codex's sandbox state says so, and the server declares no tool that creates a record. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `specs/014-mcp-server/spec.md#functional-requirements`.
- **REQ-10.** `contracts.describe` is a `read` tool declared as a descriptor per spec 011. It returns a published schema for its `$id`, or the accepted values of an enumerated field, from the schemas bundled with the installed package only, and refuses an unpublished `$id` or field with a reason and a next action. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/adr/0017-contracts.md#adr-0017-contracts-are-generated-from-one-typespec-source-and-enforced`.
- **REQ-11.** Each resource and prompt is an enhancement over a baseline tool, listed only while that tool is in the `mcp` view, and served as a call of that tool through the chain. Phase 3 serves `guide://stage/<stage>` and the `stage` prompt over `flow.guide`, the published schemas and accepted values over `contracts.describe`, and the record over `record.read` once it is registered. No guidance step depends on a resource or prompt reaching the model. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `specs/014-mcp-server/spec.md#functional-requirements`, `specs/014-mcp-server/spec.md#functional-requirements`, `docs/adr/0018-baseline-and-no-forms.md#adr-0018-plain-tool-calls-are-the-baseline-forms-are-dropped-from-v1`.
- **REQ-12.** The server binds `jobs.status`, `jobs.result` and `jobs.cancel` to spec 004's operations and turns each outcome into an envelope. A job keeps running when its call drops, and a later connection fetches its status and result by id. The `jobs.result` call gets its own audit entry, and the kept result inside it keeps its sha256. `jobs.start` is bound only behind the `jobs-start` flag, off until Phase 4. Source: `specs/014-mcp-server/spec.md#functional-requirements`.
- **REQ-13.** The server refuses a request over `server.max_request_bytes` before parsing it whole and keeps serving. It runs at most `server.max_in_flight_calls` calls at once, queues up to `server.max_waiting_calls` more in arrival order, and answers a call beyond that with `server.busy`. The `server.busy` refusal and a waiting call that its client cancels before admission get no audit entry. Every `server.*` limit is registered in spec 009's limit registry, and a project's values apply with its binding. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/adr/0024-settings-tunable-limits.md#adr-0024-settings-and-tunable-limits`.
- **REQ-14.** With `--http`, the server serves streamable HTTP on a loopback address only, refuses a request with no or a wrong bearer token, a foreign `Host` or a foreign `Origin` before MCP handling, and writes the token only to a private file. Every client of the process shares its one session. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `specs/014-mcp-server/spec.md#functional-requirements`, `docs/adr/0010-stdio-transport.md#adr-0010-stdio-transport-by-default`.
- **REQ-15.** The server defines the boundary of spec 011's telemetry slot: it carries only the allowlisted fields, and nothing leaves the machine unless the user's own file enables an exporter. Source: `specs/014-mcp-server/spec.md#functional-requirements`.
- **REQ-16.** On end of input, SIGTERM, SIGINT or SIGHUP the server stops taking calls and HTTP intake, removes the `--http` token file at once and starts no queued job operation. It lets calls in flight finish within `server.shutdown_grace_s`, ends every job through spec 004 and every provider through spec 010, and exits by one exit deadline fixed at the first signal, even with a call, a job operation or a cleanup step still running. A second signal moves the deadline to now. Two guarantees hold, each with its own deadline. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `docs/adr/0004-server-is-runner.md#adr-0004-the-mcp-server-process-is-the-runner`.
  - **Normal stop:** when cleanup finishes before the exit deadline, no process of the session remains when the server exits.
  - **Forced stop:** when the server exits at the deadline or on a second signal with a child still running, spec 004's job supervisor and spec 010's provider supervisor end each remaining process group within their own TERM-to-KILL grace after the exit. The server adds no supervisor of its own.

  A call still running when the server exits gets no audit entry.
- **REQ-17.** The acceptance first checks the `mcp` view against the expected Phase 3 tool inventory, which the phase doc lists: a missing tool and an unexpected one each fail the run. It then calls every tool of the view through a scripted stdio client on each supported protocol revision. Each tool gets one valid call from a named fixture state, with its expected status and payload and never `tool.not_built`, and one invalid variant generated from its input contract, which gives the chain's validation finding and leaves no effect of the body. A call that changes the record runs on its own fresh fixture copy. Each call has an envelope that validates, its audit entry and its stamp, and the named failure outcomes are tested apart. The view holds no tool of a later phase and no tool whose body isn't built: a body not yet built is bound as the registry's hidden placeholder. The acceptance shows that a registry with a body that has no descriptor is refused, and runs the second-connection cases over `--http`. Source: `specs/014-mcp-server/spec.md#functional-requirements`, `specs/014-mcp-server/spec.md#functional-requirements`, `specs/014-mcp-server/spec.md#functional-requirements`.

## Interfaces

- **MCP tools**, planned for Phase 3: `project.open` and `contracts.describe`, both new in this spec, and the bodies of `jobs.status`, `jobs.result` and `jobs.cancel`. Every other registered tool is listed from its descriptor.
- **MCP resources and prompts**, planned: `guide://stage/<stage>`, the published schemas and accepted values, the record once `record.read` lands, and the `stage` prompt.
- **CLI:** none shipped by this spec. Planned: spec 009 parses `benchhand mcp [--http] [--project DIR]` and hands over to this spec's server entry, which doesn't exist yet.
- **Contracts:**
  - new: `contracts/server/project-open.tsp`, at `0.1.0` (MS-1);
  - new: `contracts/server/contracts-describe.tsp`, at `0.1.0` (MS-1);
  - new: the `server` table of five limit entries in spec 009's limit registry (MS-1).
- **Provider methods:** none.
- **Code:** planned: the server in `packages/benchhand`, with the binding seam `benchhand_core.middleware.build.build_chain` over `benchhand_core.tools.wiring.BODIES`. Shipped with this page: `packages/benchhand/pyproject.toml` pins `mcp==2.3.0`, and no server module exists yet.

## Issue register

No Phase 2 register entry is joined to these two capabilities: the join looks at Phase 2 entries, and both capabilities are Phase 3. The spec closes none and defers none. `just specs` reports a joined entry as soon as the register has one.

## Prototype behaviour replaced

The prototype had no MCP server. Its command-line and output-budget tests are oracles only for the behaviour the tools replace.

| Prototype | Replaced by | Oracle tests |
|---|---|---|
| the skill scripts' command-line surface | the tools of the `mcp` view | `reference/skills/cad-model/tests/test_cli_surface.py#CliSurfaceTests` |
| the skill scripts' output budget | spec 008's bound on the envelope | `reference/skills/cad-model/tests/test_output_budget.py#MeasuredTests` |

## Non-goals

- The interaction layer's channel choice and chat fallbacks: list item 26.
- MCP Apps, image results, progress notifications and the tasks adapter: Phase 5.
- Skills over MCP and host install: Phase 6. The container launcher: list item 42.
- Setup and gate-mode changes over MCP: `env.setup` and `policy.set` are `admin`.
- Remote HTTP listeners with a configurable address and TLS: bead `bhn-3ca0.2`.
- The tool that creates a project's record: the GROUND spec. `record.read` and the other `record-ops` tools: the typed record operations spec.
- `jobs.start` and its replays: Phase 4.

## Open questions

None. The catalogue lists no open question for these capabilities.

## Blocks

### MS-1: Contracts, limit entries and the binding seam

Size M. No dependencies.

**Scope.** The TypeSpec sources of `project.open` and `contracts.describe` with their descriptors, the five `server.*` limit entries, and the ports a body takes from its edge (`ProjectSession`, `JobServicePort`) on `RunInputs`, extending `build_chain` without a second seam. The generated models and `registry.json` follow, and each new name is bound as the registry's hidden placeholder until MS-3, never as a listed body that answers `tool.not_built`.

**Acceptance.** `just contracts-check` is clean. The registry loads with both names, access `read`, mode `sync`, phase 3 and no flag. The limit tests list the five entries with their defaults, minima and ceilings.

### MS-2: The stdio server

Size L. Depends on MS-1.

**Scope.** The server entry that spec 009's launcher hands over to: transport, negotiation, instructions, listing, the call path with the original `arguments` bytes, the request and in-flight budgets, result delivery, the telemetry boundary and shutdown by the exit deadline.

**Acceptance.** `packages/benchhand/tests/api/test_server_stdio.py`, `test_server_lifecycle.py` and `packages/benchhand/tests/server/test_stdio_reader.py` pass: a scripted client lists exactly the `mcp` view, a call returns the envelope as structured content and equal text, a registry with a body lacking a descriptor exits non-zero, a request one byte over the bound is refused with the server still serving, and each end of input, SIGTERM, SIGINT and SIGHUP is tested for both stops. In a normal stop, cleanup ends before the exit deadline and no process of the session remains when the server exits. In a forced stop, with a blocked call or job operation, or a provider that ignores TERM, still running at the deadline or on a second signal, the server exits by the deadline, and no process of the session remains once the supervisors' TERM-to-KILL grace after the exit has passed.

### MS-3: Session, project.open and contracts.describe

Size M. Depends on MS-2.

**Scope.** Project resolution with root discovery outside tool calls, the read-only state, the bodies of `project.open` and `contracts.describe`, and a project's `server.*` limits applying with its binding.

**Acceptance.** `packages/benchhand/tests/api/test_project_session.py` passes: `--project`, one root, the working directory and `project.open` each bind with their source. With two roots that hold records and a working directory that is neither, the session stays unbound and `project.open` reports neither `root` nor `source`. A second folder is refused and the binding stays.

### MS-4: Guide and schema resources and the stage prompt

Size M. Depends on MS-3.

**Scope.** `guide://stage/<stage>` and the `stage` prompt over `flow.guide`, and the schema and accepted-values resources over `contracts.describe`, each listed only while its baseline tool is in the `mcp` view.

**Acceptance.** `packages/benchhand/tests/api/test_guide_resources.py` passes: each resource equals its baseline tool's result for the same project, and a resource whose baseline tool isn't registered isn't listed.

### MS-5: Record resources over record.read

Size S. Depends on MS-4.

**Scope.** The record as resources, each read a call of `record.read` through the chain, once the typed record operations spec registers it. The server reads no record file itself.

**Acceptance.** With `record.read` registered, each record resource equals its tool's result. Before then, none is listed.

### MS-6: The jobs tools, Phase 3 part

Size M. Depends on MS-2.

**Scope.** The bodies of `jobs.status`, `jobs.result` and `jobs.cancel` over spec 004's operations, with the `JobServicePort` that runs the job service on one job thread, and the shutdown rule that a queued operation gets a refusal.

**Acceptance.** `packages/benchhand/tests/api/test_jobs_tools.py` passes: a dropped `jobs.result` call and a reconnect fetch status and result by id, the outer call has its own audit entry beside the unchanged inner digest, concurrent job operations all answer, and no `jobs.start` is listed.

### MS-7: jobs.start bound behind its flag

Size S. Depends on MS-6.

**Scope.** The real body of `jobs.start`, in `wiring.py` in place of the flagged `_not_built` stub that ships today, behind the `jobs-start` flag. It needs spec 004's descriptor to carry that flag (C10, `bhn-xh0h`).

**Acceptance.** With `jobs-start` off, `jobs.start` is neither listed nor callable, and the call gets the chain's refusal. A test with the flag on, in a test fixture that starts a synthetic job kind, shows the body runs.

### MS-8: Loopback HTTP

Size M. Depends on MS-2, MS-3 and MS-6.

**Scope.** `--http` on a loopback address, the token file, the `Host`, `Origin` and bearer checks ahead of the SDK's, the shared session and the request bound set from the startup budget.

**Acceptance.** `packages/benchhand/tests/api/test_server_http.py` passes: two clients share one session, a request with no token, a foreign `Host` or a foreign `Origin` is refused before MCP handling, and a job seeded through the server's own job service is read and cancelled by the second client.

### MS-9: Conformance and the Phase 3 gate

Size M. Depends on MS-3, MS-4, MS-6, MS-7 and MS-8.

**Scope.** The check of the `mcp` view against the expected Phase 3 tool inventory, the conformance run over every tool of the view on each supported protocol revision, the entry-surface check of spec 011, and the Phase 3 checklist of named gaps: FR-016, FR-038, FR-039 (two cases, the `server.busy` refusal and a waiting call cancelled before admission) and FR-006. The gate waits for MS-5 with the other Phase 3 blocks, so every Phase 3 tool body is registered.

**Acceptance.** `packages/benchhand/tests/api/test_server_conformance.py` passes: the view equals the expected inventory, with no missing tool, no unexpected tool, no later-phase tool and no unbuilt body listed, and `jobs.start` isn't listed. Each valid call, from its named fixture state, gives its expected status and payload, never `tool.not_built`. Each invalid call gives the chain's validation finding with no effect of the body. Every call gives an envelope that validates with its audit entry and stamp and no protocol error. A provenance warning in place of a stamp and a failed audit append are tested apart.
