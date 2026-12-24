<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: MCP server

Facts about the SDK come from `mcp` 2.3.0 and `mcp-types` 2.3.0 in the local uv cache, the version the probe pins.
Each is rechecked when the dependency is added.

## R1. Which SDK layer serves the tools

- **Decision**: the low-level `mcp.server.lowlevel.Server`, with one `tools/call` handler and one `tools/list`
  handler for every tool. FastMCP and the `mcpserver` decorated tools aren't used.
- **Facts**: before any handler runs, the runner checks each spec method's params against its schema
  (`_methods.validate_client_request`, `server/runner.py:195`). For `tools/call` that is `CallToolRequestParams`,
  whose `arguments` is `dict[str, Any] | None` (`mcp_types/_types.py:1449`). So an `arguments` that isn't an object
  is answered `INVALID_PARAMS` before dispatch, with no envelope and no audit entry, unless the edge changes what the
  SDK sees (R2, "The arguments placeholder"). Past that check the SDK doesn't validate the arguments against the
  tool's input schema or the result against its output schema: no `jsonschema` call is in
  `server/lowlevel/server.py`, and `validate_input` from 1.x is gone. The decorated tools build pydantic models
  from function signatures, which can coerce (011 research R13).
- **Rationale**: validation is the chain's (011 FR-036). A second check answers some calls with an SDK
  error instead of an envelope.
- **Alternatives**: FastMCP with `validate_input=False`. Rejected: it still builds argument models.

## R2. The original argument bytes and the request bound

- **Amended at analyze (2026-12-18, security review S3, S4)**: the kept slice travels with its request and is
  freed on every end of it, and a duplicate in-flight `id` is refused (FR-057). Request memory is bounded, and an
  over-bound line is discarded unkept to its next newline (FR-058). The error codes are in FR-038 and FR-057.
- **Decision**: benchhand owns the input side of the stdio transport. Its reader claims file descriptor 0 the same
  way the SDK does (a private duplicate, `/dev/null` on 0), reads one line at a time up to `server.max_request_bytes`,
  and for each `tools/call` keeps the original bytes of the `arguments` member, keyed by connection and request id.
  It then hands the SDK the parsed `SessionMessage`, as `stdio_server` does. The call handler takes the kept bytes
  and passes them to `Chain.call`. The write side stays the SDK's.
- **The arguments placeholder**: for every `tools/call` whose `params.name` is a string, the reader hands the SDK
  the message with `params.arguments` set to `{}`, whatever was sent: an object, an array, a string, a number,
  `null`, or a value the SDK's parse would refuse. The SDK's params check then always passes, and the call handler
  ignores the SDK's `arguments` and passes the kept slice to `Chain.call`. The chain refuses a non-object or
  malformed slice with its audited envelope (011 FR-036, FR-067). A missing member keeps FR-015's empty object. A
  `tools/call` whose `name` isn't a string stays a protocol error, because no tool name exists to audit. The HTTP
  body reader does the same to the body it hands the SDK (R7). The B2 and B6 wire tests send `arguments` as `[1]`,
  `"x"`, `3`, `null` and an object with a duplicate key over each transport. Each gets the chain's envelope with
  its audit entry, never `INVALID_PARAMS`.
- **Facts**: the SDK's `stdio_server` reads `async for line in stdin` with no bound and parses each line with
  `jsonrpc_message_adapter.validate_json` (`server/stdio.py:187`). A duplicate key keeps its last value there, so
  the chain's duplicate-key refusal (011 FR-067) can't see it. `stdio_server` takes its own `stdin` stream, so a
  replacement reader fits its interface.
- **Recovering the bytes**: the reader keeps the line as received and finds the span of the `arguments` value in
  it with a structural scan of the JSON-RPC envelope. The scan tracks string, escape and nesting state and records
  the start and end offsets of `params.arguments`. The kept bytes are that slice of the line, byte for byte, with
  the client's whitespace, escapes, duplicate keys and non-finite tokens as sent. Nothing is re-serialised, so the
  chain's argument bound (011 FR-069) counts the bytes the client sent. When the envelope repeats `params` or
  `arguments`, the slice is the last occurrence, the one the SDK's parse dispatches, so the name and the bytes
  belong to one call. The reader's own parse, which builds the message it hands the SDK, uses the same last-wins
  rule. A test on each transport sends an envelope with repeated `params` and repeated `arguments` members, and
  checks that the tool called and the slice the chain gets both come from the last occurrence.
- **Two bounds, tested apart**: the transport bound (`server.max_request_bytes`) applies to the whole line, and the
  chain's argument bound to the slice. The B2 tests cover each one alone:
  - a line of exactly the transport bound is read, and one byte more is refused at the edge;
  - an `arguments` slice one byte over the chain's bound, inside the transport bound, gets the chain's audited
    `chain.validation.arguments_too_large` refusal;
  - a whitespace-heavy `arguments` value whose compact form is under the chain's bound and whose sent form is over
    it is refused by the chain, which shows that the sent bytes are counted;
  - the slice equals the sent bytes for values with escapes, duplicate keys and `NaN`.
- **Over the bound**: the reader stops buffering at the bound, discards to the end of the line, writes one stderr
  line with no content from the request, and keeps serving. It answers a JSON-RPC error only when the kept 64 KiB
  prefix shows a top-level `id` (the edge case of the spec). Arguments between the chain's bound and the request
  bound reach the chain, which refuses them with its audit entry (FR-038).
- **The 64 KiB prefix is a bounded tradeoff**: an over-bound request whose `id` comes after its first 64 KiB gets no
  reply, and its client sees its own timeout. The server's memory for that line stays at the bound, and the line
  ends at the next newline, so the next request is read normally. A B2 test sends an over-bound line with its `id`
  past the prefix, then a valid request, and checks that only the valid one is answered.
- **Keeping the framing narrow**: the reader owns only the line read, the bound and the slice. Dispatch, result
  writing and the write side stay the SDK's, and each SDK bump reruns the transport conformance of B7 (R10).
- **FR-016's gap** then applies only where a transport gives no bytes: none in Phase 3 over stdio, and HTTP gets
  the same treatment from the request body (R7). The Phase 3 checklist names the gap in any case (plan).
- **Alternatives**: the SDK's reader with the gap of FR-016 everywhere. Rejected: FR-038 needs a bounded read on
  stdio anyway, and the same reader then gives the bytes almost for free.

## R3. The binding seam

- **Amended at analyze (2026-12-18, critique C1)**: superseded by `build_chain(RunInputs)` and spec 009's
  `build_edge`, which `main` has. The ports below travel in `RunInputs`; `bound_registry()` and
  `tools/bindings.py` aren't built (plan, amendment A1).
- **Decision**: `benchhand_core.middleware.bound.bound_registry(enabled_flags, ports)` returns the loaded
  `ToolRegistry`. It imports `benchhand_core.tools.bindings` inside the function, and that module builds the
  name-to-body table and calls `ToolRegistry.load`. `ports` holds what a body needs from its edge: the session's
  project binding and the job service (data-model.md).
- **Facts**: the import rule (`tests/test_call_path_imports.py`) counts a module that calls `ToolRegistry.load` or
  any module under `benchhand_core.tools` as a body module, and doesn't walk into `benchhand_core.middleware`, the
  gate. The edge packages are `benchhand` and `benchhand-server`.
- **Rationale**: the server and `debug call` both import only the gate, so the rule passes without a new
  exception, and 009 plan M13 gets its library call. Ports keep the edge's state, such as the session, out of
  `CallContext`, whose fields spec 011 fixes.
- **Alternatives**: entry points that load bodies by name. Rejected: they hide the table from the import rule and
  from review.

## R4. Running a synchronous chain in an async server

- **Decision**: each call runs `Chain.call` in a worker thread through `anyio.to_thread.run_sync`, with
  `abandon_on_cancel=False` and a `CapacityLimiter` of `server.max_in_flight_calls`. A counter in front of the
  limiter refuses a call when `server.max_waiting_calls` are already waiting (FR-039). The waiting calls keep
  arrival order because the limiter is fair (anyio documents FIFO borrowing; to be shown by a test).
- **Rationale**: `Chain.call` is synchronous. With `abandon_on_cancel=False`, a client cancel doesn't stop the
  body, the call completes with its audit entry, and the response is dropped (FR-020). Shutdown isn't a client
  cancel and doesn't wait on these workers past the grace (R11).
- **Connection ownership**: an SQLite connection is used only in the thread that opened it. `sqlite3.connect` runs
  with its default `check_same_thread`, and the state database opens its connections that way
  (`packages/benchhand-core/src/benchhand_core/storage/state.py:676`). A lock serialises use but doesn't move a
  connection between threads, so the server never shares one across worker threads:
  - the job service, with its journal connection, lives on one dedicated job thread that the server starts. The
    `JobServicePort` hands each operation to that thread and waits for its answer, so every job operation from any
    worker thread runs on the thread that owns the connection (data-model.md);
  - any other body that opens the state database opens, uses and closes its connection inside its call, in the
    worker thread that runs the call (spec 003's rule for its owners).
  The audit step locks its file (011 FR-068). A B5 test runs `jobs.status`, `jobs.result` and `jobs.cancel` from
  `server.max_in_flight_calls` worker threads at once on live jobs, and checks every answer and that no
  `sqlite3.ProgrammingError` is raised.

## R5. Result delivery

- **Decision**: one `CallToolResult` with `structuredContent` set to the envelope, one `TextContent` holding the
  same envelope as compact JSON (`separators=(",", ":")`), and `isError` true exactly for status `error`
  (FR-021 to FR-023). Both come from one serialisation of the envelope.
- **Rationale**: owner clarify Q4. A host that shows text only gets every field.

## R6. Telemetry

- **Decision**: the server removes the SDK's `OpenTelemetryMiddleware` from `Server.middleware`. Spec 011's
  telemetry slot stays a pass-through in Phase 3 (011 research R14). No exporter ships.
- **Facts**: the SDK installs `OpenTelemetryMiddleware` by default and documents it as a no-op until an exporter
  is installed (`server/lowlevel/server.py:445`). It depends on `opentelemetry-api`.
- **Rationale**: FR-043 allows only the 011 FR-066 allowlist out, and only with an exporter the user's own file
  turns on. A default span per message would leave the boundary to whatever exporter the environment provides.
- **Later**: an exporter, when the owner wants one, fills 011's slot with the allowlist fields.

## R7. Loopback HTTP

- **Amended at analyze (2026-12-18, security review S3, S5, S7)**: a request with no `Origin` passes, and a present
  one must match exactly (FR-042). The token never reaches a context, envelope, provider environment, audit,
  telemetry or log, and uvicorn's access log is off (FR-063). A body being read takes a waiting slot (FR-058).
  Legacy profiles end with their SDK session (FR-008).
- **Decision**: `--http` serves the SDK's streamable HTTP app under uvicorn on `127.0.0.1` with an ephemeral port.
  Three ASGI layers run before any MCP handling, in this order:
  1. benchhand's own `Host` and `Origin` check against `127.0.0.1:<port>` and `localhost:<port>` (with `http://`
     for `Origin`). It refuses with 403 and logs only the fact of the refusal, never the header value. The SDK's
     `TransportSecuritySettings` stays on behind it with the same lists, as a second check;
  2. a bearer check that compares the `Authorization` header with the token in constant time;
  3. the bounded body reader of R2. It refuses a body over the request bound in force, keeps the argument bytes,
     and hands the SDK the body with the arguments placeholder.
- **Header values in the SDK's log**: the SDK logs a rejected value as `Invalid Host header: <value>` and
  `Invalid Origin header: <value>` (`server/transport_security.py:69`, `:91`). Layer 1 refuses those requests
  before the SDK sees them, and logs only the fact of the refusal.
  Superseded by ADR-0026 (FR-047 is deleted): the logging filter on the `mcp.server.transport_security` logger
  and the B6 test that sent a seeded secret as the `Host` and `Origin` values are not built. The transport checks
  (layers 1 to 3) and the bearer token, written with mode `0600`, stay.
- **The SDK's body cap**: the SDK's streamable HTTP app refuses a body over `max_request_body_size` with 413, and
  its default is 4 MiB (`server/transport_security.py:15`, `server/streamable_http_manager.py:95`). Left at the
  default, it would undercut a `server.max_request_bytes` above 4 MiB without a word. The server passes
  `max_request_body_size` set to the startup budget's `server.max_request_bytes` to `streamable_http_app`
  (`server/lowlevel/server.py:740`). A project bound later never raises this bound above its startup value (FR-040's exception for
  `server.max_request_bytes`), and the reader of layer 3 applies the lower value, so the SDK's cap is never the
  tighter one. The B6 tests start with
  `--limit server.max_request_bytes=8388608`:
  - a 6 MiB `tools/call` whose bulk is in `arguments` gets the chain's audited
    `chain.validation.arguments_too_large` envelope, not a 413;
  - a `tools/call` with small `arguments` and a 5 MiB string under `params._meta`, which the placeholder doesn't
    replace, so the body the SDK sees stays above its 4 MiB default. It is dispatched and answered with the chain's
    envelope, not a 413. Under the default cap this test fails.
- **Token**: 32 bytes from `secrets.token_urlsafe`, written to `server/<pid>.token` in the user's state folder
  (`platformdirs`), mode 0600. Shutdown removes it explicitly before it exits (R11), because `os._exit` runs no
  exit handler. stderr prints the URL and the file path, never the token.
- **Session**: one per process (FR-050). With the 2026-07-28 stateless envelope there is no per-client MCP session
  to bind anything to. A client's capabilities and identity on that revision come from each request's own metadata
  and live only for that request. An initialisation profile is kept only for a legacy logical MCP session: the
  stdio connection, or one `Mcp-Session-Id` on an earlier HTTP revision. It is never keyed by TCP connection
  (data-model.md).
- **SDK header validation**: on 2026-07-28 HTTP the SDK checks `Mcp-Param-*` headers against the tool's input
  schema before middleware (`server/_streamable_http_modern.py:343`). The server sets `get_tool_input_schema` to
  return `None`, so that check never refuses a call the chain hasn't seen.
- **No header-mirrored parameters**: that check is the only place the SDK reads `x-mcp-header` annotations
  (`shared/inbound.py:69`). Turning it off is safe only while no published tool declares one, so the plan requires
  that no bundled input schema carries `x-mcp-header`, and a B6 test walks every bundled schema to show it. This
  option is chosen over keeping the SDK's check for annotated tools, because that check answers a mismatch with an
  HTTP 400 before the chain, without an envelope or an audit entry (FR-017, 011 FR-036). A tool that needs a
  mirrored header reopens this decision.
- **Sources**: ADR-0010; design plan §3; the MCP transport rules that a local server binds to localhost and checks
  `Origin`.
- **Not here**: a listen address, TLS and remote tokens (bead `bhn-3ca0.2`).

## R8. Project resolution

- **Amended at analyze (2026-12-18, security review S2, S7)**: the product file must be a regular file inside the
  resolved folder, and a special file or an outside target is refused unread (FR-055). The first binding is one
  atomic step with one winner (FR-026). The read-only state is per client profile (FR-029).
- **Decision**: a folder holds a record when `ProjectLayout(root).design` holds the product file, spec 003's rule.
  Each candidate is resolved with `Path.resolve(strict=True)` before the test, so a symlinked folder binds its
  target (ported case, plan). Roots arrive as `file://` URIs; any other scheme is ignored.
- **Order of binding**: `--project` binds at start. The working directory never binds at start, because a client
  root that holds a record outranks it (FR-026). Resolution after start runs in this order:
  1. root discovery runs outside any tool call, right after initialisation. On a legacy revision the server sends
     one `roots/list` request after the client's `initialized` notification, when the client advertised `roots`,
     and again on `notifications/roots/list_changed` while nothing is bound. On 2026-07-28 the roots come with
     the request's own metadata.
  2. discovery is complete when that answer arrives, and unavailable when the client advertised no `roots`, the
     request fails, or the discovery deadline passes. The deadline is one absolute instant, fixed when the client
     sends `initialized` (or at the first request on 2026-07-28): that instant plus
     `server.roots_discovery_timeout_s`, default 2 s. That limit is registered like the other `server.*` entries
     (data-model.md), and its code default carries `STUB(bhn-ektj)` until spec 009's
     swap. The startup budget's value is used, because the deadline is fixed before any late project binds. A
     longer wait only delays the working-directory fallback
     (estimate: hosts in probe run 1 answer `roots/list` within milliseconds, untested). Only then does the
     working directory bind, as the fallback of FR-026's third step. A root that arrives after the working
     directory bound is refused like any second folder (FR-028).
  3. a tool call that arrives before discovery ends waits until that same deadline, never longer, so it never binds
     the working directory ahead of a root. Every waiting call shares the one deadline.
  A B3 test has a client advertise `roots` and answer late with a root that holds a record, while the working
  directory holds another record; the root wins. A second test has a client with no `roots` capability bind the
  working directory.
- **Spec 014's own back channel**: the `roots/list` request goes out between calls, never inside one, so FR-009's
  rule against a request in the middle of a call holds.
- **Read-only state**: from Codex's `codex/sandbox-state` experimental capability when present, else false.
  Reported only (FR-029).

## R9. `contracts.describe` and its resources

- **Decision**: the body reads the schemas bundled in `benchhand_contracts` and nothing else. A schema resource is
  `schema://<dir>/<name>` for `<dir>/<name>.schema.json`. An accepted-values resource is a template
  `values://<dir>/<name>{pointer}`, where the pointer names a property whose schema is an `enum` or a union of
  `const` values. The payload carries the schema's digest from
  `benchhand_core.record.evidence.fingerprints.digest`.
- **Rationale**: the bundled schemas are what every listing already serves (FR-011), so the resource and the
  listing can't disagree. The URI schemes are reversible until the contracts go to `1.0.0`.

## R10. The dependency

- **Decision**: `mcp==2.3.0`, exact, in `packages/benchhand` only. Renovate proposes each bump, and each bump reruns
  B7 and rechecks R1, R2 and R7. The pin and its transitive dependencies (`starlette`, `uvicorn`, `pyjwt`,
  `opentelemetry-api`) wait on the owner's go-ahead at implement, bead `bhn-3ca0.speckit.implement.1`.
- **Facts**: `mcp` 2.3.0 is MIT. Its server middleware interface is marked provisional in 2.x
  (`server/lowlevel/server.py:448`), which is why the pin is exact.
- **Licences**: `tests/test_package_licences.py` checks the new transitive packages when the dependency is added.

## R11. Shutdown

- **Amended at analyze (2026-12-18, security review S6)**: intake stops and the token file is removed at `T`, not
  at cleanup. No log flush holds the exit. A normal stop leaves no child when the server exits; a forced stop
  relies on spec 004's and spec 010's supervisors, each within its own TERM-to-KILL grace after the exit, and the
  tests check each with its own deadline (FR-006, SC-005).
- **Decision**: shutdown and client cancellation are separate paths.
  - A client cancel only drops the response of its call (R4, FR-020).
  - Shutdown starts on end of input, or on SIGTERM, SIGINT or SIGHUP, at instant `T`. It fixes one absolute exit
    deadline: `T` plus `server.shutdown_grace_s`, plus spec 004's stop allowance. The allowance is the longest one
    job stop can take: its TERM-to-KILL grace plus the longer of its stop margin, for a command, and a build job's
    stop allowance, for a build whose provider request ends only after the protocol's cancel grace and its group's
    kill (`packages/benchhand-core/src/benchhand_core/kernel/build_stage.py`, `STOP_ALLOWANCE_S`). That is 2 s
    plus 15.75 s today. It is derived, not a new setting.
  - **Calls.** Intake stops at `T`. The server waits on the in-flight counter until `T` plus the grace. It never
    joins a call's worker thread.
  - **The job thread.** At `T` its queue closes. An operation that hasn't started is never dequeued: its port
    call returns a `shutting-down` outcome, which the body turns into a `refused` envelope with its audit entry.
    One operation may already be running. An active `jobs.cancel` waits on process termination, which can take
    the whole stop allowance (`process.py:113`). The job service's close is the last item the thread takes, after
    that operation.
  - **Cleanup.** At `T` plus the grace, cleanup runs and has until the exit deadline. The job close runs on the
    job thread. The provider host's shutdown (spec 010) runs at the same time on its own thread. The `--http`
    token file is removed. One stderr line goes out per abandoned call, naming only the tool.
  - **Exit.** When cleanup finishes or the exit deadline passes, whichever comes first, the server flushes and
    exits 0 with `os._exit`. The interpreter's join of worker threads at exit would otherwise wait on a blocked
    worker or on the job thread.
  - A second signal moves the exit deadline to now, after the token is removed.
- **What ends a job that cleanup didn't reach**: each job's supervisor kills its whole group when its owner ends,
  however abruptly (`packages/benchhand-core/src/benchhand_core/jobs/supervisor.py:16`). So an exit at the deadline
  still ends every job.
- **What ends a provider that cleanup didn't reach**: spec 010 FR-024 says no provider, and no process in its
  group, outlives the server, however the server ends, including a provider that hangs and doesn't read its input
  (`specs/010-provider-runtime/spec.md:278`). This spec depends on that guarantee for an exit at the deadline and
  for a second signal. It adds no supervisor of its own.
- **Named gaps for the phase checklist** (plan, "Phase 3 checklist"): a call abandoned at the end of the grace has
  no audit entry. An operation refused as `shutting-down` has one.
- **Tests** (B2 and B5):
  - a fixture body that blocks on an event it never gets, with a job and a provider running. On SIGTERM the process
    exits 0 by the exit deadline, the token file is gone, and no process of the session remains (SC-005);
  - a busy job thread. A fixture job ignores TERM, so its `jobs.cancel` holds the job thread for the stop
    allowance, and a `jobs.status` call waits in the queue behind it. On SIGTERM the queued `jobs.status` gets the
    `refused` envelope and never runs. The process exits by the exit deadline, and the job's group is gone;
  - a fixture provider that answers nothing and doesn't read its input. On SIGTERM, and again on a second signal
    right after the first, the process exits by the exit deadline, and 15 s later no process of the provider's
    group remains (010 FR-024).
- **SC-005's 15 s** is the target for the default limits with no blocked call. With a blocked call or job thread,
  the configured exit deadline governs.
- **Rationale**: ADR-0004 and 004 FR-031. The SDK diverts file descriptor 1 to stderr while it serves
  (`server/stdio.py:178`), and the reader of R2 does the same for 0, so a child process can't write to the wire
  (FR-005).

## R12. The budget, at start and at a later binding

- **Amended at analyze (2026-12-18, critique C2, task review T4)**: a binding swaps one snapshot that spec 009's
  edge builder makes for the bound project: configuration, limits with `--limit` on top, registry and chain,
  provider host and budget (FR-056). `bhn-ektj` is closed, so the cross-check below uses the argument bound of the
  chain that snapshot installs, not `MAX_ARGUMENTS_BYTES`. A project file that fails the loader's check refuses the binding;
  a value that only fails the cross-check is ignored for that limit (FR-040). The test of both bounds lowered now
  expects the lowered chain bound to be enforced and the cross-check to pass against it.
- **The startup budget**: the five `server.*` values that spec 009's `resolve_limits` gives from the default, the
  user's file and `--limit`, plus the `--project` folder's file when `--project` binds at start
  (`packages/benchhand-core/src/benchhand_core/config/limits.py:194`). The cross-checks run on it, and a failure of
  a user or `--limit` value is a start error (FR-038). It fixes the SDK's HTTP body cap (R7) and the size of the
  worker pool (R4).
- **A later binding**: when a root, the working-directory fallback or `project.open` binds a project after start,
  the server resolves the limits again with that project's file as the project layer. A project's value overrides the lower layers within the ceiling (FR-040, ADR-0024 amendment; superseded by ADR-0026: a project could once only lower a `server.*` value, and `resolve_limits` ignored a raise). `resolve_limits` refuses an out-of-range value, and the layer below gives that limit.
- **Cross-checks on the new values**: the request bound must still be at least the argument bound the chain
  actually enforces, plus 64 KiB (FR-038). Until spec 009's swap `bhn-ektj` lands, the chain enforces its
  constant `MAX_ARGUMENTS_BYTES` (`packages/benchhand-core/src/benchhand_core/middleware/parse.py:22`), whatever a
  project's file says. So a project's lower `chain.max_arguments_bytes` isn't paired into the transport bound
  before then. Once `bhn-ektj` lands, the enforced bound is the one the registry resolves for the project.
- **An invalid project value**: a project value that breaks a cross-check is ignored like an out-of-range value.
  The finding `settings.limit_out_of_range` names the limit on stderr and, for `project.open`, among its envelope's
  findings (spec 008's envelope, no payload change). The binding itself goes ahead. The fallback is the startup
  value for that limit, which passed the same check against the same enforced bound at start.
- **Atomic swap**: the binding and the new budget are one immutable `SessionState` value, which the session swaps
  under its lock in one assignment. A call reads the state once, when it is admitted, and keeps it to the end. The
  reader reads the request bound in force for each new line or body. The in-flight limiter's `total_tokens` is set
  to the new value in the same swap; a lower value admits no new call until the count is under it, and stops no
  running call. A lower `server.shutdown_grace_s` applies to a shutdown that starts after the swap.
- **Not here**: whether the chain applies a project's lower `chain.max_arguments_bytes` per call belongs to spec 011
  and spec 009's swap (`bhn-ektj`). This spec reads the enforced bound for its check; it doesn't apply it.
- **The two exceptions**: FR-040's rule is plain precedence within the ceiling, and `server.max_request_bytes` and
  `server.max_in_flight_calls` are the only limits that never exceed their startup values. The SDK's body cap (R7)
  and the worker pool (R4) are fixed at start, so a project value above the startup value for either keeps the
  startup value. Every other `server.*` value a project raises within its ceiling applies.
- **Test** (B3): a project file lowers `server.max_request_bytes`, `server.max_in_flight_calls` and
  `server.max_waiting_calls`, and raises `server.shutdown_grace_s` within its ceiling. Before the binding, a request
  between the lowered and the startup bound is read. After a late root binds the project, and again after
  `project.open` binds it in a fresh server, that request is refused at the edge, the in-flight budget is the
  lowered one, and a shutdown that starts after the swap waits the raised grace. A second project file raises
  `server.max_request_bytes` and `server.max_in_flight_calls` above their startup values, and both keep the startup
  values. A project value of `server.max_request_bytes` under the enforced chain bound plus 64 KiB
  keeps the startup value and reports `settings.limit_out_of_range`. A call admitted before the swap finishes
  under the old state.
- **Test** (B3, both bounds lowered): a project file lowers `chain.max_arguments_bytes` to 256 KiB and
  `server.max_request_bytes` to 512 KiB. The chain still enforces 1 MiB. The request bound falls back to the
  startup value with `settings.limit_out_of_range`, and a `tools/call` with 900 KiB of `arguments`, under the
  enforced bound, passes the transport and gets the chain's envelope, not an edge refusal.
