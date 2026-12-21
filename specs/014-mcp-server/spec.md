<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Feature Specification: MCP server

**Feature Branch**: `specs/014-mcp-server`

**Created**: 2026-12-03

**Status**: Draft

**Owner's spec list**: item 24, "MCP server" (Phase 3, `docs/design-plan.md` Steps)

**Capabilities**: `mcp-server` (planned) and `project-session` (planned)

**Input**: User description: "MCP server: `benchhand mcp` on stdio, with `--http` on loopback as an option, built on the MCP Python SDK v2. It registers every tool from its descriptor, hosts spec 011's chain for every call, delivers the server instructions and the result envelope to the host, resolves the project of a session, serves the Phase 3 resources and prompts over their baseline tools, sets the request and concurrency budgets, and ends cleanly with the harness session."

## Current state

Built on `main` (`origin/main` at `4eab4a7ca`, rechecked at analyze on 2026-12-18):

- **The chain and the registry.** Spec 011's middleware is built in `benchhand_core.middleware`. `build_chain(inputs, ...)` binds every factory of `benchhand_core.tools.wiring.BODIES` to one run's `RunInputs` and returns the registry and its chain (`middleware/build.py`). `ToolRegistry.load` refuses a body without an entry (011 FR-070), and a `PlaceholderBody` passes that check but is never listed or dispatched. `ToolRegistry.view(surface)` is what one surface may list. `Chain.call` takes the tool name, the raw argument bytes and a `CallContext`. Surfaces `mcp` and `debug` never reach an `admin` descriptor.
- **The edge.** Spec 009's `build_edge` (`packages/benchhand/src/benchhand/cli/edge.py`) decides the flags, resolves the project, loads the configuration, resolves the limits with `--limit` on top, and calls `build_chain` with the chain's argument bounds and audit settings from those limits. The provider named root is still `STUB(bhn-cy83.1)`.
- **Descriptors in the registry.** Most Phase 3 tools have a descriptor. Several bodies are still `_not_built`, a listed body that answers `tool.not_built`, among them the four `jobs.*` tools, `env.doctor`, `record.validate`, `evidence.*` and the Phase 4 `provider.cli`. `flow.guide`, `version.seal` and `version.parts` are hidden placeholders.
- **The envelope.** Spec 008's envelope and its builder are built (`bhn-9l9`), and so is `result.retrieve`. `flow.guide`'s body isn't bound yet (`bhn-itwi`).
- **Jobs.** The job service runs and supervises jobs in process groups (`benchhand_core.jobs`). `jobs.start`'s descriptor carries the flag `jobs-start`, off by default (`contracts/jobs/tools.tsp`, `flags.yaml`).
- **Limits.** Spec 009's limit registry is in force, and the chain takes its argument bound from it (`bhn-ektj`, closed). No `server.*` entry exists.
- **The stage check.** The chain's default stage check refuses every `seal`, `freeze` and `release` call until spec 011's swap `bhn-ibwg` connects spec 001's check.
- **No MCP server.** No package on `main` depends on the MCP SDK. The dev probe in `tools/probe/` is a throwaway MCP server on SDK 2.3.0 (ADR-0016). It isn't shipped, and its measured host results are in `docs/client-support.md`.

The prototype had no MCP server. Agents ran skill scripts from prose, so its tests are oracles only for the command-line and output-budget behaviour that the tools replace (`reference/skills/cad-model/tests/test_cli_surface.py`, `test_output_budget.py`).

## Clarifications

### Session 2026-12-03

- Q: Which spec owns the tool that creates a new project's record? → A: The GROUND spec (list item 1, `bhn-ayew`). Until that tool is registered, `project.open` names `flow.guide` as the next action of its refusal. (FR-028, FR-053)
- Q: Can `project.open` rebind a session that already has a project? → A: No. One project per session, and `project.open` refuses a different folder. (FR-028)
- Q: Is `--http` in Phase 3, and what is a shared server's session? → A: Yes, on loopback only, with the bearer token and the `Host` and `Origin` checks. The session stays the server process, so every HTTP client shares it. Remote listeners, with a configurable listen address, TLS and bearer tokens, are out of scope and deferred to bead `bhn-3ca0.2`. (FR-041, FR-050)
- Q: What text content goes beside the structured envelope, and how does it count against spec 008's result bound? → A: The text block carries the same envelope as compact JSON. Spec 008's bound applies to the envelope, so the message on the wire is about twice the bound. (FR-023)
- Q: Which tool is the baseline for the schemas and accepted-values resources? → A: This spec declares `contracts.describe` and serves both resources over it. `record.read` belongs to the typed record operations spec (epic `bhn-32ac`), which owns every `record-ops` tool, and the record resources wait for it. (FR-033, FR-048, FR-049)

## Boundaries

- **This spec owns**:
  - the server process and its lifetime, the stdio and loopback HTTP transports, and protocol negotiation;
  - the registration of tools from their descriptors, and the one call path from a protocol request to spec 011's chain;
  - how the envelope and the instructions reach the host;
  - the session and its project, and the `project.open` tool;
  - the `contracts.describe` tool;
  - the Phase 3 resources and prompts, as delivery over their baseline tools;
  - the request and concurrency budgets, and the telemetry boundary of 011's telemetry slot;
  - the binding of the four `jobs.*` tools (bead `bhn-3ca0.1`);
  - the server conformance of 011 FR-056 and FR-060.
- **Spec 011 owns** the descriptor, the chain and its six steps, dispatch, strict parsing, validation, policy, audit, provenance, caching and the content of telemetry. Every tool here is a descriptor per 011, and this spec adds none of those steps (011 FR-057).
- **Spec 008 owns** the envelope, bounded results, guidance, `flow.guide`, `result.retrieve` and the text of the server instructions.
- **Spec 009 owns** the `benchhand` CLI: it parses `mcp [--http] [--project DIR]`, decides the flags and hands over to this spec's server entry (009 FR-003, bead `bhn-n48f`). It owns the `debug call` command (009 FR-046, FR-047, bead `bhn-li5a`), which runs through the chain this spec hosts, with surface `debug`. Spec 009 also owns the limit registry, `env.doctor` and `env.setup`.
- **Spec 004 owns** the job service and the four job descriptors. **Spec 001** owns the flow tools, **spec 003** project storage and the record folder, and **spec 010** the provider host.
- **Not this spec**: the interaction layer's channel choice and chat fallbacks (list item 26), MCP Apps, image results and the tasks adapter (Phase 5), Skills over MCP and host install (Phase 6, list item 41), and the container launcher (list item 42).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The agent connects and is guided (Priority: P1)

A harness starts `benchhand mcp` from its config. The tool list and the server instructions reach the agent, which calls `flow.guide` and follows its next action.

**Why this priority**: Nothing else in the workflow runs until a host can reach the server (ADR-0001, ADR-0011).

**Independent Test**: A scripted MCP client starts the server as a stdio child, completes `initialize`, lists the tools, reads the instructions and calls `flow.guide`.

**Acceptance Scenarios**:

1. **Given** a host config that runs `benchhand mcp`, **When** the client sends `initialize`, **Then** the server answers before provider warm-up finishes, with the instructions of spec 008 unchanged.
2. **Given** a started server, **When** the client lists tools, **Then** the list holds every tool of the registry's `mcp` view and no `admin` tool, each with its bundled input and output schema.
3. **Given** a client on protocol revision 2025-06-18, 2025-11-25 or 2026-07-28, **When** it connects, **Then** the server negotiates that revision and serves the same tools.

---

### User Story 2 - Every call takes the one path (Priority: P1)

The agent calls any tool, and the call reaches the tool's body only through spec 011's chain. It gets back the envelope, as structured content the host can read.

**Why this priority**: The chain carries validation, the stage check, audit and provenance. A path around it would break all of them (constitution I; 011 FR-022, FR-060).

**Independent Test**: The server conformance run calls every registered tool through a stdio client, once with valid arguments and once with an invalid variant. It finds the envelope, the audit entry and the provenance stamp of each call.

**Acceptance Scenarios**:

1. **Given** a registered tool, **When** the client calls it, **Then** the chain receives the call's original argument bytes with surface `mcp`, and the result carries the envelope as structured content.
2. **Given** an unknown tool name or an `admin` tool name, **When** the client calls it, **Then** the answer is the chain's `error` envelope (`chain.dispatch.unknown_tool` or `chain.dispatch.admin_refused`), not a protocol error.
3. **Given** a registry in which a body has no descriptor, **When** the server starts, **Then** it refuses to start, says why on stderr and exits non-zero.

---

### User Story 3 - The server resolves its project (Priority: P1)

The server works on one project per session. That is the folder the harness started it in, the folder a client root names, or the folder `--project` names. When the host starts the server with no project (Claude Desktop), it is the folder a `project.open` call names.

**Why this priority**: Every record tool, job and audit entry is per project (spec 003; 011 FR-065).

**Independent Test**: Start the server in each resolution case, call `project.open` with no arguments, and check the project root and the source it reports.

**Acceptance Scenarios**:

1. **Given** `--project DIR` naming a project, **When** the server starts, **Then** the session's project is DIR, whatever the working directory or the roots say.
2. **Given** no option and a working directory with no project, **When** a client sends one root that holds a project, **Then** the session's project is that root.
3. **Given** no project from any source, **When** the agent calls `flow.guide`, **Then** the answer names `project.open` as the next action, and a `project.open` call with a project folder binds the session to it.
4. **Given** a host that reports a read-only sandbox, **When** the agent calls `project.open`, **Then** the payload says that the project is read-only.
5. **Given** a bound project, **When** the agent calls `project.open` with another folder, **Then** the call is refused with a reason, and the session's project doesn't change.

---

### User Story 4 - Long work survives a dropped call (Priority: P2)

The agent starts a long build as a job. The call drops or the client reconnects. The agent asks for the job's status and result by its id, or cancels it.

**Why this priority**: Hosts time out at 60 s or less (`docs/client-support.md`), and CAD jobs take longer (ADR-0018; spec 004 FR-029, FR-030).

**Independent Test**: The jobs tests of bead `bhn-3ca0.1`: start a job, drop the call, reconnect, fetch status and result, and cancel from a second connection. In Phase 3 the job is started through spec 004's job service and the dropped call is a `jobs.result` call. The dropped `jobs.start` call and scenario 2 are Phase 4, when `jobs.start` is turned on (FR-035).

**Acceptance Scenarios**:

1. **Given** a running job, **When** the call that started or awaits it is dropped, **Then** the job keeps running, and a later `jobs.status` call with its id answers its state.
2. **Given** a `jobs.start` replay with the same key while the job runs (Phase 4), **When** the chain returns, **Then** the result is `pending` with the existing handle. With a succeeded job, it is `ok` with the handle and a `jobs.result` next action.
3. **Given** a finished job, **When** the agent calls `jobs.result`, **Then** that call gets its own audit entry and stamp, and the kept result inside it keeps the sha256 its finaliser wrote.

---

### User Story 5 - Guides and the record as resources and prompts (Priority: P2)

A host that shows resources or prompts offers the stage guide and the record that way. The same content always comes from a tool too, so a host that hides resources loses nothing.

**Why this priority**: Resources and prompts are enhancements. Claude Desktop hides resources from the agent, and no host passes prompts to the model (`docs/client-support.md`; ADR-0018).

**Independent Test**: List and read each resource and get each prompt, and compare each with its baseline tool's result for the same project.

**Acceptance Scenarios**:

1. **Given** a project at stage `ground`, **When** the client reads `guide://stage/ground`, **Then** the content equals what `flow.guide` returns for that stage.
2. **Given** a baseline tool that isn't registered, **When** the client lists resources, **Then** the resources over it aren't listed.
3. **Given** a published schema, **When** the client reads its schema resource, **Then** the content equals what `contracts.describe` returns for its `$id`.

---

### User Story 6 - A clean end (Priority: P2)

When the harness session ends, by closing stdin or by a signal, the server ends its jobs and providers and leaves no process behind.

**Why this priority**: The server is the runner (ADR-0004), and jobs must not outlive it (spec 004 FR-031).

**Independent Test**: Start a job and a provider, then close stdin, or send SIGTERM, SIGINT or SIGHUP. Check that no process of the session remains.

**Acceptance Scenarios**:

1. **Given** a running job, **When** the client closes stdin, **Then** the server stops taking calls, ends the job's process group and every provider, and exits 0.
2. **Given** SIGTERM, **When** it arrives during a call, **Then** the server ends the same way within the shutdown grace.
3. **Given** a call whose body is still blocked when the grace ends, **When** the grace ends, **Then** the server still ends every job and provider and exits 0.

---

### User Story 7 - One shared server on loopback (Priority: P3)

A user runs `benchhand mcp --http` for one server that several clients share. Clients connect to a loopback URL with a token, and share the server's one session: its project, its jobs and its retrieve handles.

**Why this priority**: stdio covers all seven hosts tested at release (ADR-0009, ADR-0010). HTTP is the option for a shared server, and it gives a second connection to one session, which stdio can't.

**Independent Test**: Start with `--http`, connect two clients with the token, start a job and cancel it from the second client. In Phase 3 the job is started through spec 004's job service of the same session, and from a client through `jobs.start` once Phase 4 turns it on. Check that a request without the token, with a foreign `Host` or with a foreign `Origin` is refused.

**Acceptance Scenarios**:

1. **Given** `--http`, **When** the server starts, **Then** it listens on a loopback address only, and prints the URL and where the token is on stderr.
2. **Given** a request with no token or a wrong one, **When** it arrives, **Then** it is refused before any MCP handling.
3. **Given** a running job of the session, **When** a second client calls `jobs.status` and then `jobs.cancel` with its id, **Then** both calls act on that job.

---

### Edge Cases

- The transport hands the edge arguments it has already parsed, without the original bytes: the edge serialises the parsed value, and the duplicate-key check can't run for that call. This is a named gap (bead `bhn-3ca0` note from 011 PR #16).
- A request larger than the request bound: the server drops it without reading it whole, and answers a protocol error when the request id is readable in the first 64 KiB. A later id gets no answer, a bounded tradeoff. The request doesn't reach the chain, and the server keeps serving the next request.
- A call with no `arguments` member: the chain gets the bytes of an empty object.
- The client cancels a synchronous call: the body isn't interrupted, the call completes and keeps its audit entry, and its response is dropped. A job is cancelled only through `jobs.cancel`.
- A call still blocked when the shutdown grace ends: the server ends its jobs and providers and exits without waiting for it (FR-006).
- A job operation queued behind a slow `jobs.cancel` when shutdown starts: it never runs, and its call gets a refusal (FR-006).
- A project bound after start whose file lowers a `server.*` limit: the lower value applies from the binding on (FR-040).
- A client advertises roots but answers late: the working directory doesn't bind first, and a root that holds a record wins (FR-026).
- More calls than the in-flight budget: the rest wait in arrival order, and a cancelled waiting call never runs.
- Two roots each hold a project, and none is the working directory: no project is bound, and `project.open` is the next action.
- A `project.open` folder that holds no record: refused, with `flow.guide` as the next action until the GROUND spec's create tool is registered (FR-028).
- A `project.open` folder other than the bound project: refused, and the session keeps its project (FR-028).
- A host that shortens the instructions to 512 characters: the shortened text still holds spec 008's whole message.
- A write to stdout by any library in the server process: it must not reach the protocol stream.
- The SDK raises inside a handler: the client gets a protocol error with no argument values, and the server keeps serving.

## Requirements *(mandatory)*

### Functional Requirements

**Launch and lifetime**

- **FR-001**: `benchhand mcp` MUST start one server process that speaks MCP on its stdin and stdout. Spec 009's CLI parses the command and hands over; this spec's entry takes the project option, `--http` and the `--limit` values. (Source: design plan D2, D10, §7; ADR-0010; 009 FR-003.)
- **FR-002**: The server process MUST be the runner: it supervises the jobs and the provider workers, and later hosts the preview pages. It MUST live as long as the session. (Source: ADR-0004; design plan D4.)
- **FR-003**: The server MUST answer `initialize` before provider warm-up finishes. Warm-up MUST NOT delay any call that needs no provider. Warm-up is spec 010's background warmer (010 FR-036), started for the runnable provider selection of the bound configuration once a project binds (FR-054). With no bound project, or no runnable provider selected, nothing warms. The server adds no scheduler of its own. (Source: design plan §8, first start; critique C8.)
- **FR-004**: The server MUST load the registry at start, and MUST refuse to start when loading fails for any reason of 011 FR-070, including a body with no descriptor. It MUST then exit non-zero, write the finding codes to stderr, and serve no tool. (Source: 011 FR-056, FR-070, SC-001.)
- **FR-005**: Standard output MUST carry only protocol messages. The server MUST route every other write by its own code or its libraries away from that stream, and write diagnostics to stderr. Diagnostics MUST carry no argument value, secret, or path above the project or a named root. (Source: ADR-0010; constitution X; 011 FR-066.)
- **FR-006**: On end of input, SIGTERM, SIGINT or SIGHUP, the server MUST:
  1. stop taking calls;
  2. let calls in flight finish within the shutdown grace, and wait no longer for a call that is still running;
  3. end every job through spec 004 and every provider through spec 010, also when a call is still running at the end of the grace;
  4. exit, with status 0 on end of input and on a signal it handled.

  The grace is a registered limit, `server.shutdown_grace_s`, default 10 s. Shutdown MUST NOT depend on a client's cancel, and a client's cancel MUST NOT start shutdown (FR-020). At the first end signal the server MUST fix one exit deadline: the grace plus spec 004's stop allowance, the longest one job stop takes. At that signal it MUST stop HTTP intake, remove the `--http` token file and start no queued job operation. It MUST exit by that deadline even when a call, a job operation or a cleanup step is still running, and no log flush MAY hold the exit. A second end signal MUST move the exit deadline to now. The acceptance MUST test each of two guarantees with its own deadline:
  - **Normal stop**: when cleanup finishes before the exit deadline, no process of the session remains when the server exits.
  - **Forced stop**: when the server exits at the deadline, or on a second signal, with a child still running, spec 004's job supervisor and spec 010's provider supervisor end each remaining process group within their own TERM-to-KILL grace after the exit (004 FR-031; 010 FR-024). The server adds no supervisor of its own.

  A call still running when the server exits gets no audit entry, and the Phase 3 checklist MUST name that gap. (Source: ADR-0004, 004 FR-001 and FR-031, 010 FR-024, design plan §8 (container termination, inside the container), plan review rounds 1 and 2, security review S6.)

**Protocol and client capabilities**

- **FR-007**: The server MUST be built on the MCP Python SDK v2. It MUST negotiate each protocol revision that SDK supports: 2026-07-28, and the earlier ones that the hosts tested at release use (2025-06-18 and 2025-11-25 in run 1). A client that asks for a revision the server doesn't support MUST get the latest revision the server supports in its `initialize` result, as the MCP lifecycle defines. Whether to go on is then the client's choice. (Source: design plan §11; `docs/client-support.md` run 1; checklist transport CHK011.)
- **FR-008**: The server MUST read the client's capabilities and identity on 2026-07-28 from each request's own metadata, for that request only. On an earlier revision it MUST record them from `initialize` for that logical MCP session: the stdio connection, or one MCP session id over HTTP, never a network connection. It MUST make them available to the interaction layer (list item 26), and MUST hold the overrides for clients known to advertise wrongly in one place. A legacy profile MUST be removed when the SDK ends or expires its logical MCP session, never on a TCP disconnect. No client's profile MAY reach another client's calls. (Source: design plan §11; ADR-0008; plan review round 1, Q8; security review S7.)
- **FR-009**: The server MUST NOT send form or URL elicitation, sampling requests, or a request in the middle of a call. It advertises tools, resources and prompts, and not `logging`, so spec 010's host keeps every provider `$/log` in its own log (010 FR-012). (Source: ADR-0018; `docs/client-support.md`, `NoBackChannelError` on 2026-07-28; ledger 010-M7.)
- **FR-010**: The server MUST deliver spec 008's server instructions text, byte for byte, as the `instructions` of its `initialize` result. (Source: ADR-0011; 008 FR-029, SC-008.)

**Registration**

- **FR-011**: The listed tools MUST be exactly `ToolRegistry.view(mcp)` of the flag-on registry: every descriptor whose access isn't `admin`. Each listing MUST take its name, title and description from the descriptor, and its input and output schemas from the bundled schemas of its registry entry, structurally equal to the parsed bundled schema. FR-062 says which tools the view may hold. (Source: ADR-0017; 011 FR-064; epic `bhn-3ca0` note, PR #16 review; critique C3, C7.)
- **FR-012**: Each listed tool's annotations MUST come from its descriptor's annotations: read-only, destructive, idempotent and open world. (Source: 011, descriptor annotations; constitution II.)
- **FR-013**: The server MUST build the chain once at start over `ToolRegistry.tools()`, the whole flag-on registry, so that dispatch, not the listing, refuses an `admin` tool. (Source: epic `bhn-3ca0` note, PR #16 review; 011 FR-064.)
- **FR-014**: No server module MAY import a tool body. The server reaches a body only through the registry and the chain. (Source: 011 FR-022, FR-060, bead `bhn-aeb9`.)

**The call path**

- **FR-015**: For a tool call, the edge MUST pass the chain the tool name as sent, the original bytes of the request's `arguments` member where the transport keeps them, and a call context with surface `mcp`. The original bytes MUST be the member's bytes as the client sent them, never a re-serialised form, so the chain's argument bound counts what was sent. An `arguments` member that isn't an object MUST still reach the chain, which gives its audited refusal: the SDK's own params check MUST NOT answer it. A missing `arguments` member MUST be passed as the bytes of an empty object. (Source: 011 FR-036, FR-064, FR-067, FR-069; epic `bhn-3ca0` note; plan review rounds 1 and 2.)
- **FR-016**: Where the transport keeps no original bytes, the edge MUST pass the RFC 8785 bytes of the parsed value. The phase doc MUST name the gap: a duplicate key in such a request can't be detected at that edge. (Source: epic `bhn-3ca0` note, 011 PR #16 supervisor ruling.)
- **FR-017**: An unknown or `admin` tool name MUST go to the chain like any other name, so the answer is the chain's envelope with its audit entry. The server MUST NOT answer such a call with a protocol error. (Source: 011 FR-064.)
- **FR-018**: The call context MUST hold these fields:
  - the session's project root, or none;
  - the session id and a fresh call id;
  - the benchhand version and surface `mcp`;
  - the folders of the named roots `user-config`, `package` and `provider`.

  No client value MAY set the surface or a root. (Source: 011 FR-064, FR-065.)
- **FR-019**: The server and spec 009's `debug call` MUST build their registry and chain through the one existing seam: `build_chain` with its `RunInputs`, called by spec 009's edge builder. Spec 009 owns the in-process `debug` entry (009 FR-046), which needs no MCP client, and its parity test compares that entry with this server's `mcp` entry (bead `bhn-ne1a`). This spec adds no second debug entry. No server module MAY import a body factory, or hold a second configuration or error-mapping path. (Source: ADR-0001; 009 FR-046; 011 FR-060; critique C1.)
- **FR-020**: A client's cancel of a synchronous call MUST NOT interrupt its body. The call MUST complete with its audit entry and stamp, and the server MAY drop the response. A job is cancelled only by `jobs.cancel`. (Source: 011 FR-043, audit of every call; 004 FR-047.)

**Delivering the result**

- **FR-021**: Every tool result MUST carry the chain's envelope as its structured content, valid against the tool's output schema. (Source: design plan §6a; ADR-0017.)
- **FR-022**: A result MUST be marked as a tool error exactly when the envelope's status is `error`. `refused`, `pending` and `ok` are not tool errors. (Source: 008, envelope statuses; constitution V.)
- **FR-023**: Every tool result MUST also carry one text block that holds the same envelope as compact JSON, because the baseline host has plain tool calls and text results only. Spec 008's result bound applies to the envelope value. It isn't a bound on the message on the wire: the structured copy, the text copy with its JSON string escaping and the protocol framing come on top of it. (Source: owner, 2026-12-03, clarify Q4; 008 FR-033, FR-037, ADR-0018, `docs/client-support.md`, critique C7.)
- **FR-024**: The server MUST NOT change or cut the envelope value the chain returns. It serialises that one value twice, as structured content and as the text block, and changes nothing in it. Spec 008's cut and spec 011's fallback decide its size. (Source: 008 FR-037; 011 FR-063; critique C7.)

**The session and its project**

- **FR-025**: Each server process MUST have one session, with a random id made at start, holding no path, time or count. The session ends when the process ends. Jobs and retrieve handles live as long as it. (Source: 004 FR-001; 008 FR-040; 011 FR-069.)
- **FR-026**: The server MUST resolve the session's project from these sources in order, taking the first that holds a record as spec 003 defines it:
  1. `--project`;
  2. the one client root that holds a record, or, when several do, the root equal to the working directory;
  3. the working directory.

  A `--project` folder that holds no record MUST be a start error. The working directory MUST NOT bind until the client's roots are known or shown to be unavailable, and it MUST wait no later than one discovery deadline, set by the registered limit `server.roots_discovery_timeout_s`, default 2 s. The deadline starts at the client's `initialized` notification on a revision before 2026-07-28, and at the first request on 2026-07-28, whose requests carry their roots in their own metadata. The server MUST ask for the roots outside any tool call, so a client on an earlier revision that sends them only on request is still heard. The first binding MUST be one atomic step: when two sources or two clients race, one binding wins and stays for the session (FR-028). Each candidate MUST pass the containment check of FR-055. (Source: design plan §8, steps 1 and host notes; capability `project-session`; plan review rounds 1 and 2; security review S2, S7.)
- **FR-027**: `project.open` MUST be a tool this spec declares as a descriptor per 011: access `read`, stage-gate class `none`, execution mode `sync`, phase 3, no flag. With no argument it MUST report the bound project; with an absolute folder it MUST bind the session to that folder when none is bound and the folder holds a record. A call that names the folder already bound MUST return `ok` with the bound project's payload, its `source` unchanged. Its payload MUST name the project root, the source that set it, and whether the project is read-only. Its input and payload contracts MUST have one TypeSpec source. (Source: catalogue `project.open`; capability `project-session`; ADR-0017; 011 FR-057.)
- **FR-028**: `project.open` MUST be refused with a reason and a next action, never a raised error, in two cases:
  - the folder holds no record. The next action MUST be `flow.guide`. The GROUND spec's change that registers its create tool names that tool here as the next action (FR-053);
  - a project is bound and the folder is a different one. The session keeps its project, and the reason says to start the server in the other project.

  (Source: owner, 2026-12-03, clarify Q1 and Q2; 011 FR-064 refusal form; 008 next actions.)
- **FR-029**: The server MUST read Codex's `codex/sandbox-state` capability when present, and report a read-only project in `project.open` from the profile of the client that made the call (FR-008). One client's sandbox state MUST NOT be reported to another. The server MUST NOT refuse a write tool for it, because gates and steering aren't security controls. (Source: design plan §8; design plan D3; ADR-0003; security review S7.)

**Resources and prompts**

- **FR-030**: Each resource and prompt MUST be an enhancement over a baseline tool that returns the same content. The server MUST list a resource or prompt only when its baseline tool is in the `mcp` view. (Source: ADR-0018; catalogue "MCP resources, prompts and Apps".)
- **FR-031**: A resource read or a prompt get MUST run as a call of its baseline tool through the chain, with surface `mcp`, so it gets the same validation, audit and provenance. (Source: 011 FR-022; constitution I.)
- **FR-032**: Phase 3 MUST serve `guide://stage/<stage>` resources and a `stage` prompt, shown as `/benchhand:stage`, over `flow.guide`, publishing spec 008's one guide source. A read of `guide://stage/<stage>` MUST call `flow.guide` with that stage as its optional `stage` argument, which spec 008 adds to its guide request. Until that argument exists, only the project's current stage MAY be served, and with no bound project no guide resource is listed. Once it exists, the server lists one `guide://stage/<stage>` for each stage of the shipped flow. For a stage other than the current one, spec 008 defines the answer as reference guidance, marked as not the current stage, with no live gate or transition advice for that stage. The server passes that answer on unchanged and holds no guide logic. The server MUST send the resource list-changed notification after a project binds. (Source: design plan §9, 008 FR-028, catalogue `guide-service`, lead ruling D1 of 2026-12-03, critique C5.)
- **FR-033**: The server MUST serve the record as resources once `record.read` is in the `mcp` view. The typed record operations spec (epic `bhn-32ac`) owns `record.read`, and until it lands no record resource is listed. (Source: owner, 2026-12-03, clarify Q5; design plan Phase 3; catalogue `record-store`, `record-ops`.)
- **FR-034**: No guidance or workflow step MAY depend on a resource or prompt reaching the model. (Source: 008 FR-033; ADR-0018.)

**The jobs tools**

- **FR-035**: The server MUST bind `jobs.start`, `jobs.status`, `jobs.result` and `jobs.cancel` from their registry entries to spec 004's operations, and turn each typed outcome into an envelope with spec 008's builder. The replay outcomes MUST follow User Story 4, scenario 2. `jobs.start` MUST sit behind the feature flag `jobs-start` on its spec 004 descriptor. That flag is off by default until Phase 4. With the flag off, `jobs.start` MUST NOT be listed or callable. This spec MUST NOT bind a `jobs.start` body, and no shipped registry MAY hold `jobs.start`'s entry, until its descriptor carries that flag. `jobs.status`, `jobs.result` and `jobs.cancel` MUST NOT wait on `jobs.start`. (Source: bead `bhn-3ca0.1`, 004 FR-021, FR-046, FR-047 and LD2; 011 FR-013; lead ruling D2, 2026-12-03.)
- **FR-036**: A job MUST keep running when its starting call drops or its client disconnects, and a later connection MUST fetch its status and result by id. (Source: 004 FR-029, FR-030.)
- **FR-037**: The `jobs.result` call MUST get its own audit entry and stamp, and the kept result inside it MUST keep the RFC 8785 sha256 its finaliser wrote. (Source: 004 FR-049; 011 A4; bead `bhn-3ca0.1`.)

**Budgets**

- **FR-038**: The server MUST refuse a request message over its request bound before parsing it whole, without reaching the chain, and keep serving. The bound is the registered limit `server.max_request_bytes`, default 2 MiB, ceiling 32 MiB. It MUST be at least the argument bound the chain enforces plus 64 KiB, so that arguments between the two get the chain's audited `chain.validation.arguments_too_large` refusal. A lower value MUST be refused at start with `settings.limit_out_of_range`. A refused request MUST get the JSON-RPC error `-32600` with `data.code` `server.request_too_large` when its `id` is readable in its first 64 KiB. Over HTTP the response has status 413 and the same body. The bound in force MUST be the only request bound on each transport: no library default MAY refuse a smaller request first. (Source: 011 FR-069; epic `bhn-3ca0` note; ADR-0024; CWE-400.)
- **FR-039**: The server MUST run at most `server.max_in_flight_calls` calls at once, default 8, ceiling 64. Further calls MUST wait in arrival order, at most `server.max_waiting_calls`, default 64, ceiling 1024. A call beyond that MUST get the JSON-RPC error `-32000` with the message and `data.code` `server.busy`, logged on stderr, over HTTP in the response body. Resource reads and prompt gets are calls of their baseline tools and count against both budgets (FR-031). Four call outcomes get no audit entry, and the phase doc MUST name each: the `server.busy` refusal, a request over the request bound (FR-038), a waiting call that its client cancels before it is admitted, and a call still running when the server exits (FR-006). (Source: 011 FR-069; ADR-0024; CWE-770; checklist transport CHK007 to CHK009.)
- **FR-040**: Every `server.*` limit MUST be registered in spec 009's limit registry. Every layer follows spec 009's plain precedence within the entry's ceiling, with `--limit` above the project's file for the life of the process (009 FR-072, FR-074). A project's values MUST apply whenever its project binds, at start or later through a root, the working directory or `project.open`, as part of the binding snapshot of FR-056. Two limits never rise above their startup values, because the HTTP body cap and the worker pool are fixed at start: `server.max_request_bytes` and `server.max_in_flight_calls`. The FR-038 cross-check MUST compare the request bound with the argument bound of the chain that the binding installs. A project value that fails that cross-check MUST be ignored for that limit only, with `settings.limit_out_of_range`, and the binding goes ahead. A project file that fails spec 009's loader check (009 FR-073) is a different case: the binding is refused with the loader's findings, and the session stays unbound. (Source: ADR-0024 decisions 2 and 3 and its amendment, ADR-0026, plan review rounds 1 and 2, critique C2, task review T4.)

**Loopback HTTP**

- **FR-041**: With `--http`, the server MUST serve MCP's streamable HTTP transport on a loopback address only, never on another interface. Phase 3 MUST offer no option that sets the listen address. (Source: owner, 2026-12-03, clarify Q3; ADR-0010; design plan §3.)
- **FR-042**: With `--http`, every request MUST carry a bearer token, made at start from a secure random source. The server MUST refuse these requests before any MCP handling:
  - a request without the token, or with a wrong one;
  - a request whose `Host` isn't `127.0.0.1:<port>` or `localhost:<port>`;
  - a request with an `Origin` header other than `http://127.0.0.1:<port>` or `http://localhost:<port>`. A request with no `Origin` header, as native clients send, passes this check.

  The token MUST be written only to a file private to the user, mode 0600, and never put in a URL. FR-063 keeps it out of every other sink. (Sources: ADR-0010 consequences, design plan §3, MCP transport security, constitution X, CWE-346 and CWE-352; security review S5.)

**Telemetry**

- **FR-043**: The server MUST define the boundary of spec 011's telemetry slot: it carries only the fields of 011 FR-066's allowlist. Nothing MAY leave the machine unless the user's own file enables an exporter; a project's file MUST NOT enable one. Phase 3 ships no exporter, so the slot passes every call through unchanged. (Source: 011 FR-054, FR-066; ADR-0024, decision 5; constitution X.)

**Conformance**

- **FR-044**: The server's acceptance MUST call every tool of the `mcp` view through a scripted stdio client. It MUST first check that view against the expected Phase 3 tool inventory, which the phase doc lists: a missing tool and an unexpected one each fail the run. Each tool gets:
  - one valid call from a named fixture state, with its expected status and payload, never `tool.not_built`. A call that changes the record runs on its own fresh fixture copy;
  - one invalid variant generated from its input contract, which MUST give the chain's validation finding and leave no effect of the body.

  In these healthy fixtures each call MUST have an envelope that validates, its audit entry and its stamp. The named failure outcomes are tested apart: a provenance warning in place of a stamp (008 FR-045) and an audit append that fails (011 FR-068). (Source: 011 FR-056, FR-060, SC-002; critique C9; task review T3.)
- **FR-045**: The acceptance MUST show that a server start with a body lacking a descriptor is refused. (Source: 011 FR-056, SC-001.)
- **FR-046**: The acceptance MUST run once per supported protocol revision of FR-007, and MUST use mock client profiles for the capability cases. (Source: ADR-0008, consequences; ADR-0009.)
- **FR-047**: Removed (ADR-0026).

**Added at clarify, 2026-12-03**

- **FR-048**: `contracts.describe` MUST be a tool this spec declares as a descriptor per 011: access `read`, stage-gate class `none`, execution mode `sync`, phase 3, no flag. Given a published schema's `$id`, it MUST return that schema. Given an enumerated field of a published schema, it MUST return the field's accepted values. It MUST read only the schemas bundled with the installed package, and MUST refuse an `$id` or field that isn't published, with a reason and a next action. Its input and payload contracts MUST have one TypeSpec source. (Source: owner, 2026-12-03, clarify Q5; ADR-0017; ADR-0018; 011 FR-057.)
- **FR-049**: The server MUST serve the published schemas and the accepted values as resources over `contracts.describe`, by FR-030 and FR-031. (Source: owner, 2026-12-03, clarify Q5; design plan Phase 3; catalogue `record-ops`.)
- **FR-050**: With `--http`, every client of one server process MUST share its one session: its project, its jobs and its retrieve handles. A job started by one client MUST answer `jobs.status`, `jobs.result` and `jobs.cancel` from another. (Source: owner, 2026-12-03, clarify Q3; ADR-0004; 004 FR-030, FR-031; bead `bhn-3ca0.1`.)
- **FR-051**: The acceptance MUST include the second-connection cases of User Story 7 over `--http`. In Phase 3 the job MUST be started through spec 004's job service of the same session, because `jobs.start` is off. Starting it through MCP, and the `jobs.start` replay cases, belong to Phase 4. (Source: bead `bhn-3ca0.1`; 004 FR-030; lead ruling D2; plan review round 1.)
- **FR-052**: The server MUST NOT read a project's record files itself to serve a resource. Every record resource MUST go through `record.read` (FR-031). (Source: owner, 2026-12-03, clarify Q5; 011 FR-022.)
- **FR-053**: This spec MUST NOT declare a tool that creates a project's record. (Source: owner, 2026-12-03, clarify Q1.)

**Added at analyze, 2026-12-18**

- **FR-054**: The provider host the server uses MUST come from the binding snapshot (FR-056), built by spec 009's loader and spec 010's host. Provider authority comes only from installed plugins and the user's `providers.manifests`, and the project narrows it with `providers.select` (010 FR-074; ADR-0026, decision 6.1). Only that runnable selection warms (FR-003). A provider that only a project's manifest names, or one that isn't selected, MUST cause no install, build, warm-up or spawn. The server adds no provider trust store, hash pin or sandbox. (Source: security review S1; critique C8.)
- **FR-055**: `--project`, a `file:` client root and `project.open` MUST only select a canonical folder. None of them sets a named root: only the edge or the provider host supplies those (FR-018). A candidate holds a record only when spec 003's product file, with its links resolved, is a regular file inside the resolved folder. A candidate that is malformed, or whose product file is a special file or resolves outside the folder, MUST be refused without reading that file. `contracts.describe` and its resources MUST look a schema up by its exact `$id` or URI in the packaged schema inventory: no `$id` is fetched, and no pointer becomes a file path. (Source: security review S2.)
- **FR-056**: A binding, at start or later, MUST publish one snapshot through spec 009's edge builder: the loaded configuration, the resolved limits with the process's `--limit` values on top, the registry and chain that `build_chain` binds to that project (FR-019), the provider host of FR-054, and the request budget. The snapshot and the binding MUST be swapped in one step. A call MUST read the snapshot once, when it is admitted, and keep it to the end, so no call mixes two configurations. (Source: critique C2; task review T4; 009 FR-072 to FR-074.)
- **FR-057**: The original argument bytes of a call MUST travel with the request they came from, owned by the server, and be freed when that request ends: answered, refused, cancelled or disconnected. A table keyed by request id, if one is used, MUST refuse with a protocol error a second request whose `id` is still in flight in the same logical session. The reader MUST hand the SDK the placeholder before the SDK parses or validates the arguments, and MUST NOT parse the arguments a second time. A line that isn't JSON gets the JSON-RPC error `-32700`, and a `tools/call` whose `name` isn't a string gets `-32602`. Every `arguments` value that the outer scan can delimit reaches the chain's parser (011 FR-036, FR-067). (Source: security review S4.)
- **FR-058**: The request memory the server holds MUST be bounded. It holds at most `server.max_in_flight_calls` plus `server.max_waiting_calls` requests, each within the request bound. An HTTP body being read counts as a waiting call, so a body beyond the waiting budget gets `server.busy` before it is read. An over-bound stdio line MUST be discarded without being kept, and reading resumes at its next newline. End of input during the discard starts shutdown as usual. (Source: security review S3; ADR-0026.)
- **FR-059**: The chain the server builds MUST carry spec 001's stage check in its policy slot, through spec 011's swap (bead `bhn-ibwg`). Until that swap lands, the default refusal of `seal`, `freeze` and `release` calls stays, and the server adds no stage rule. The acceptance MUST show over MCP that `version.seal` is refused out of stage without running its body, and reaches its operation at a permitted stage. (Source: critique C4; 011 FR-040.)
- **FR-060**: A resource read or a prompt get MUST return its baseline call's envelope as one JSON text content, in the compact form of the tool result's text block, whatever its status, so a refusal keeps its reason and next action. An unlisted resource URI MUST get the JSON-RPC error `-32002`, and an unlisted prompt name `-32602`, with no chain call. Parity with the baseline tool (SC-009) compares the two envelopes with their call-specific fields left out: `provenance`, and the retrieve handle in `truncated`. (Source: critique C6; task review T10.)
- **FR-061**: The acceptance MUST include the chat-only slice of SC-010. A scripted client on a mock chat-only profile (FR-046) goes from `flow.guide` through one `record.write_decision` to one `flow.transition` with `channel: chat`, through MCP tools only. Spec 012 owns the `channel` argument. (Source: design plan Phase 3; checklist api CHK021.)
- **FR-062**: At the Phase 3 gate, the `mcp` view MUST hold no tool of a later phase and no tool whose body isn't built. A body not yet built MUST be bound as the registry's hidden placeholder (`PlaceholderBody`), never as a listed body that answers `tool.not_built`. Each tool's owning spec does that for its own tools, and this spec adds no second allowlist. (Source: critique C3; task review T8.)
- **FR-063**: The `--http` bearer token MUST stay in the transport. It MUST NOT reach a call context, an envelope, a finding, a provider's environment, the audit, telemetry or a log. Transport refusals MUST use fixed codes and server-owned fields, never a request header or body. The HTTP server's access log MUST be off. A test MUST check that the generated token is absent from each of those sinks after a successful call, a refused request and a handler fault. (Source: security review S5; constitution X.)
- **FR-064**: Before the Phase 3 review, the dev probe MUST show that a dotted tool name reaches the model in each host tested at release, and the phase doc MUST link that result. (Source: Assumptions; ADR-0016; task review T9.)

### Key Entities

- **Server session**: one server process's lifetime, shared by every client of that process. It holds the session id, the bound project, the profiles of legacy logical MCP sessions and the read-only state.
- **Client profile**: the capabilities and identity a client advertised, with any known-host override, which the interaction layer reads. On 2026-07-28 it is built per request; on an earlier revision, per logical MCP session.
- **Project binding**: the project root of the session and the source that set it: the option, a root, the working directory or `project.open`.
- **Tool listing**: the entry a client lists for one tool, derived from its descriptor and bundled schemas.
- **Request budget**: the request bound, the in-flight and waiting call budgets, the shutdown grace and the discovery timeout, each a registered limit.
- **Baseline tool**: the tool whose result a resource or prompt republishes.
- **Published contract description**: a published schema, or the accepted values of one of its enumerated fields, as `contracts.describe` returns them.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In the conformance run, the `mcp` view equals the expected Phase 3 inventory, and 100% of the calls to its tools give their expected outcome of FR-044, with an envelope that validates against the tool's output schema, an audit entry and a stamp. 0 calls give a protocol error or `tool.not_built`.
- **SC-002**: The tool list equals the registry's `mcp` view in 100% of runs: 0 `admin` tools listed, 0 tools missing, and every listed schema structurally equal to its parsed bundled schema.
- **SC-003**: 100% of server starts with a body lacking a descriptor exit non-zero and list no tool.
- **SC-004**: The server's `initialize` doesn't wait for provider warm-up or environment builds. With a synthetic warm-up held open, `initialize` and a call that needs no provider both finish before it is released.
  *Amended 2026-12-20 (bhn-i4rs0).* The earlier text added "within 3 s of process start in 95% of 20 runs". No wall-clock budget is asserted: the held-open warm-up shows the cause.
- **SC-005**: After end of input, SIGTERM, SIGINT or SIGHUP with a running job and provider, no process of the session remains 15 s later with the default limits and no blocked call, in one run of each. With a blocked call or job operation, the server exits by the exit deadline of FR-006, and no process of the session remains once the supervisors' TERM-to-KILL grace after that exit has passed.
  *Amended 2026-12-20 (bead `bhn-4ryy0`, owner decision): one run each of end of input, SIGTERM, SIGINT and SIGHUP, not 20 runs of each; the code isn't built yet.*
- **SC-006**: Over the conformance run, stdout holds 0 bytes that aren't protocol messages.
- **SC-007**: Removed (ADR-0026).
- **SC-008**: The jobs scenarios of User Story 4 pass: a dropped call and a reconnect fetch status and result by id, and a cancel from a second connection ends the job. In Phase 3 the job is started through spec 004's job service; the `jobs.start` replay scenario passes in Phase 4.
- **SC-009**: Each resource and prompt's content equals its baseline tool's result for the same project under the comparison of FR-060 in 100% of the cases tested, a success, a refusal and a cut result among them, and each read has its own audit entry and stamp.
- **SC-010**: A scripted client on the chat-only profile goes from `flow.guide` through one record write to one `flow.transition` with `channel: chat`, through MCP tools only (FR-061).

## Assumptions

- The MCP Python SDK v2 doesn't give the edge the original bytes of a request's arguments, so the edge reads the transport itself and slices them (plan, research R2). Where a transport gives no bytes, FR-016's gap applies.
- Dotted tool names such as `flow.guide` reach the model in each host tested at release. The MCP specification allows dots in tool names. Run 1 of the probe used names without dots, so this is unmeasured, and the dev probe must check it before the Phase 3 review (ADR-0016).
- "Holds a record" means the folder has the record's `design/` folder with its product file, as spec 003 and ADR-0023 lay it out.
- `project.open` is `read`: binding a session changes no file.
- Progress notifications, task handles and image content are the interaction layer's and Phase 5's. Phase 3 answers long work with job handles only.
- The default budgets of FR-038 and FR-039 are first estimates. Hosts send one call at a time in run 1, so 8 in flight is headroom.
- A message of about twice spec 008's bound, about 40 KB by default, stays under the hosts' output limits, such as Claude Code's 25k-token default (FR-023; design plan §11).

## Dependencies

- **Spec 011** (`bhn-pbxi`): the registry, the chain, dispatch, the strict parser, the call context, the telemetry content, and the import rule (bead `bhn-aeb9`).
- **Spec 008** (`bhn-rfso`): the envelope builder, `flow.guide` with its optional `stage` argument (FR-032), `result.retrieve`, the instructions text (bead `bhn-a6dy`) and the guide content.
- **Spec 009** (`bhn-3muc`): the `mcp` launcher (bead `bhn-n48f`), `debug call` (bead `bhn-li5a`) and its parity swap against this server (bead `bhn-ne1a`), the limit registry, and `env.doctor` (bead `bhn-95yf`).
- **Spec 004** (`bhn-xh0h`): the job operations (beads `bhn-rgjg`, `bhn-mol-zg6.4`), the job descriptors (bead `bhn-1i5p`) and the `jobs-start` flag on `jobs.start`'s descriptor (FR-035).
- **Spec 001** (`bhn-k8ci`), **spec 003** (`bhn-zmoz`), **spec 005** (`bhn-h1c3`) and **spec 007** (`bhn-otl0`): the tools they bind, which this server lists once they are in the registry.
- **Spec 010** (`bhn-mol-psm3`): ending the providers at shutdown, and 010 FR-024's guarantee that no provider outlives the server, which an exit at the deadline or on a second signal relies on. The background warmer (010 FR-036) and the provider authority of 010 FR-074 (FR-054). Its Phase 4 `provider.cli` tools stay hidden placeholders in Phase 3 (FR-062).
- **Spec 012** (`bhn-px53`): the `channel` argument of `flow.transition` that SC-010 uses (FR-061).
- **Spec 011's stage-check swap** (bead `bhn-ibwg`): spec 001's stage check in the chain's policy slot (FR-059).
- **The GROUND spec** (list item 1, `bhn-ayew`): the tool that creates a project's record, which `project.open` names as its next action once it is registered (FR-028).
- **The typed record operations spec** (epic `bhn-32ac`): `record.read`, the baseline of the record resources (FR-033).

## Out of scope

- The interaction layer's channel choice and its chat fallbacks (list item 26).
- MCP Apps, image results, progress notifications and the tasks adapter (Phase 5).
- Skills over MCP and host install (Phase 6, list item 41).
- `mcp --container` and its launcher (list item 42).
- Setup over MCP: `env.setup` is `admin` and runs only from `benchhand setup` (009 clarify).
- Changing gate modes over MCP: `policy.set` is `admin` (001 FR-052).
- Remote HTTP listeners: a configurable listen address with TLS and bearer tokens, deferred to bead `bhn-3ca0.2` (post-Phase 3, owner 2026-12-03).
- The tool that creates a project's record, which the GROUND spec owns (list item 1).
- `record.read` and the other `record-ops` tools, which the typed record operations spec owns (epic `bhn-32ac`).
