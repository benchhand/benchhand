<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: MCP server

Two kinds of entity: the contracts this spec owns under `contracts/`, and the in-memory state of the server, which
has no contract because nothing outside the process reads it.

## Contracts

### `ProjectOpenInput` and `ProjectOpenPayload`

Source: `contracts/server/project-open.tsp`, new at `0.1.0`, provisional (C1).

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `folder` (input) | the folder to bind | optional; absolute path; a closed object otherwise | FR-027 |
| `root` (payload) | the bound project's folder | absent when no project is bound | FR-027 |
| `source` (payload) | what set it | `option`, `root`, `working_directory` or `project_open` | FR-027 |
| `read_only` (payload) | the host reports a read-only sandbox | boolean | FR-029 |

Refusals are envelopes with status `refused` (FR-028): a folder with no record, and a folder other than the bound
project. The descriptor:

| Field | Value |
| --- | --- |
| name | `project.open` |
| access | `read` |
| stage-gate class | `none` |
| execution mode | `sync` |
| phase | 3 |
| flag | none |
| annotations | read-only, not destructive, idempotent, closed world |

### `DescribeInput` and `DescribePayload`

Source: `contracts/server/contracts-describe.tsp`, new at `0.1.0`, provisional (C2).

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `schema_id` (input) | a published schema's `$id` | required; matches the published `$id` pattern | FR-048 |
| `field` (input) | a JSON Pointer into that schema to an enumerated property | optional | FR-048 |
| `schema_id` (payload) | the schema described | as asked | FR-048 |
| `version` (payload) | its `x-version` | semver | FR-048 |
| `digest` (payload) | sha256 of the schema, from the shared digest helper | sha256 pattern | FR-048 |
| `schema` (payload) | the whole published schema | present without `field` | FR-048 |
| `values` (payload) | the accepted values of `field`, in schema order | present with `field` | FR-048 |

The descriptor is `contracts.describe`, `read`, `none`, `sync`, phase 3, no flag, read-only, idempotent and closed
world. An unknown `$id`, or a `field` that isn't an enumerated property, is `refused` with `flow.guide` as the next
action.

### `ServerSettings`, the `server` table

Source: `contracts/config/benchhand.tsp`, a minor bump (C3). Each field is a limit entry in spec 009's registry,
owner `014-mcp-server` (FR-040). Precedence is plain within the ceiling: each later layer, a project's file included, overrides the earlier ones (ADR-0024, amendment). Superseded by ADR-0026; see FR-040: the earlier `project may raise` flag and the rule that only the user's file or `--limit` could raise a limit are gone. The ceiling is the registry's derived one, 16 times the
default, which matches the spec's numbers.

| Entry | Unit | Default | Minimum | Ceiling | FR |
| --- | --- | --- | --- | --- | --- |
| `server.max_request_bytes` | bytes | 2 MiB | 1 MiB | 32 MiB | FR-038 |
| `server.max_in_flight_calls` | entries | 8 | 1 | 64 (stated) | FR-039 |
| `server.max_waiting_calls` | entries | 64 | 0 | 1024 | FR-039 |
| `server.shutdown_grace_s` | seconds | 10 | 1 | 160 | FR-006 |
| `server.roots_discovery_timeout_s` | seconds | 2 | 1 | 32 | FR-026 |

`server.roots_discovery_timeout_s` sets the one absolute discovery deadline (research R8). Until spec 009's swap
lands, its code default is a constant marked `STUB(bhn-ektj)` (ADR-0024).

`server.max_in_flight_calls` would derive a ceiling of 128. The spec says 64, so the entry states 64 as its
ceiling.
At start the server also refuses a `server.max_request_bytes` below the argument bound the chain enforces plus
64 KiB (FR-038). That bound is the one the binding's chain enforces, from the resolved limits (`bhn-ektj`, closed).
A user or `--limit` value below it is a start error. A project file's value below it is ignored at binding, the
startup value stays, and the finding `settings.limit_out_of_range` reports it (FR-040, FR-056).

## Server state (memory only)

### ServerSession

One per process (FR-025, FR-050).

- `session_id`: 32 random bytes, URL-safe, made at start. It holds no path, time or count.
- `state`: one immutable SessionState, swapped whole under the session's lock (research R12).
- `legacy_profiles`: one ClientProfile per legacy logical MCP session: the stdio connection, or one
  `Mcp-Session-Id` on an HTTP revision before 2026-07-28. Never keyed by TCP connection (plan M7). An entry is removed
  when the SDK ends or expires that session (FR-008).
- `read_only`: none on the session. It lives on each ClientProfile, and `project.open` reports the calling client's
  (FR-029).
- `roots_state`: `pending`, `complete` or `unavailable`, for the root discovery of research R8. The working
  directory binds only once it leaves `pending`.
- `discovery_deadline`: the one absolute instant after which `roots_state` is `unavailable` if still `pending`: the
  client's `initialized`, or its first request on 2026-07-28, plus `server.roots_discovery_timeout_s` from the
  startup budget (research R8).
- `shutting_down`: set once, at the first end signal, with `exit_deadline`: that instant plus
  `server.shutdown_grace_s` plus spec 004's stop allowance (research R11).
- `in_flight`: the count of calls whose workers haven't returned, which shutdown waits on (research R11).

### SessionState

The binding snapshot of FR-056.

- `binding`: the ProjectBinding, or none.
- `edge`: spec 009's edge for that binding: the loaded configuration, the resolved limits, the registry and the
  chain.
- `providers`: the provider host built for that configuration (FR-054).
- `budget`: the RequestBudget in force for that binding.

A call reads the state once, when it is admitted, and keeps it to the end.

### ProjectBinding

- `root`: the resolved folder.
- `source`: as in `ProjectOpenPayload`.

State transitions: unbound → bound, once. Bound → bound accepts only the same folder. Nothing unbinds; the session
ends with the process.

### ClientProfile

- `protocol_version`: the negotiated revision.
- `capabilities`: as advertised.
- `client_info`: name and version.
- `override`: the known-host correction, if any, from one table (FR-008).

On 2026-07-28 a ClientProfile is built from each request's own metadata and lives only for that request, as part
of the call's edge state; the session keeps none. On an earlier revision it is built from `initialize` and kept
in `legacy_profiles` for that logical session.

### RequestBudget

The five `server.*` values in force, and the chain's enforced argument bound they were cross-checked against.

- **The startup budget**: from the default, the user's file and `--limit`, and the `--project` folder's file when
  `--project` binds at start. It fixes the SDK's HTTP body cap and the worker pool's size, and a failed cross-check
  of a user or `--limit` value is a start error (FR-038).
- **At a later binding** (a root, the working directory or `project.open`): *amended at analyze* by FR-040 and
  FR-056. Spec 009's edge builder runs for the bound project with the process's `--limit` values; a file that fails its
  loader's check refuses the binding, and a value that fails only the FR-038 cross-check, against the new chain's bound,
  keeps the startup value for that limit. The older text follows: resolved again with the bound project's
  file as the project layer. A project's value outside the entry's minimum or ceiling, or of the wrong type, is
  refused by the loader's one gate (spec 009 FR-073) with its finding; no new budget is swapped, so the startup
  budget stays. A project value that breaks the FR-038 cross-check is ignored for that limit with
  `settings.limit_out_of_range`, and the startup value stays. A project's value within its ceiling applies (FR-040), except that `server.max_request_bytes` and
  `server.max_in_flight_calls` never exceed their startup values. The new budget and
  the binding are swapped in one SessionState (research R12).

### JobThread

The one thread that owns the job service and its journal connection (research R4, R11).

- `queue`: first in, first out. Closed at the first end signal: an operation not yet started gets the
  `shutting-down` outcome, and its body answers `refused`.
- `active`: the operation running, if any. An active `jobs.cancel` can take spec 004's whole stop allowance.
- The job service's close is the last item the thread takes.

### ToolPorts

What `build_chain`'s `RunInputs` carries to the bodies (research R3, as amended). Each is a protocol defined in `benchhand_core.tools.ports`,
implemented by the edge:

- `ProjectSession`: `binding()` and `bind(folder)`, used by `project.open`;
- `JobServicePort`: the process's job service, used by the job bodies. The service and its journal connection live
  on one job thread that the edge starts. Each port call runs on that thread and returns its answer to the
  calling worker, so an SQLite connection is never used outside the thread that opened it (research R4).
  `jobs.start`'s body is bound only once spec 004's flag `jobs-start` is on its descriptor (ruling D2, C10);
  before that, this spec binds no `jobs.start` body;
- spec 009's `debug call` passes a one-shot session with no binding change after start.

### Baseline table

One row per resource or prompt: its URI or name, the baseline tool, and how its arguments map to the tool's input.
A row is listed only when its tool is in the `mcp` view (FR-030).

| Resource or prompt | Baseline tool | Block |
| --- | --- | --- |
| `schema://<dir>/<name>` | `contracts.describe` | B3 |
| `values://<dir>/<name>{pointer}` | `contracts.describe` | B3 |
| `guide://stage/<stage>` | `flow.guide`, with `stage` set to `<stage>` (ruling D1; current stage only under `STUB(bhn-rfso)` until spec 008's argument lands) | B4 |
| prompt `stage` (`/benchhand:stage`) | `flow.guide`, the same mapping | B4 |
| the record resources | `record.read` (epic `bhn-32ac`) | B4b |

## Telemetry boundary

The fields that may leave the process are spec 011 FR-066's telemetry allowlist: tool name, access, class, status,
finding codes, duration and `cached`. Phase 3 ships no exporter, and the SDK's own span middleware is removed
(research R6).
