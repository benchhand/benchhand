# ADR-0035: Metrics are local by default and OTLP is opt-in; the profilers are dev-only

Status: accepted 2027-01-02. The owner approved the design; the lead chose the variables, the file bound and the buckets under the owner's rule for reversible changes. Source: the owner's approval of bead `bhn-rtqgr` on 2027-01-02, and the owner's rulings of the same day that profiling is no MCP tool and that performance work follows `docs/performance.md` beside CodSpeed. It applies [ADR-0026](0026-threat-model.md) to telemetry.

## Context

The profiling pass of bead `bhn-s4anb` found where a lamp build's time went with py-spy, run by hand through `uvx`. A build's own record of its time is the job's `timing` (bead `bhn-b6npy`) and the stage lines of its log (bead `bhn-u5t3d`). Both describe one job, and nothing counts cache hits or provider waits across builds. CodSpeed measures fixed benchmarks in CI (`docs/testing.md`), not a user's real builds.

A CAD tool that sends a user's data off the machine without being asked breaks their trust, and a user's part numbers, paths and version names are their design. So telemetry has to be useful on the machine first, and say exactly what it records.

## Decision

1. **The core records on the OpenTelemetry API only.** `benchhand_core.telemetry` holds the instruments, and `opentelemetry-api` is the core's one new dependency. Without an SDK every call is a no-op, so a library user of the core gets nothing it didn't set up. The app package, `benchhand`, depends on `opentelemetry-sdk` and sets it up in `benchhand mcp` (`benchhand.metrics`). An import contract keeps every other core module off OpenTelemetry, and the ast-grep rule `no-import-otel-sdk-in-libraries` keeps the SDK and its exporters out of every library package.
2. **Four boundaries, no decorators.** The instruments sit at boundaries that exist already, never on a function:
   - the build's stage clock: a histogram of each stage's seconds, by `stage` and `provider`;
   - the part cache and the result cache: a hit counter and a miss counter, by `kind` (`part`, `sweep`, `pair`, `fea`);
   - the provider request path, in the connection: a histogram of the wait before a request's first byte, for a slot and the write lock, and one of the time from that byte to its end. Both are by `provider` and `hook`;
   - the job service: a counter of the jobs that ended, by `kind` and `status`.
3. **What is never recorded.** An attribute holds a name the code fixes. A stage, a cache kind and a job status take only the values of a closed list their owning module gives; a provider, a hook and a job kind are names a manifest or a registered tool declares, checked to be a lowercase word of at most 64 characters with no slash, space or colon. Any other value is recorded as `other`. The word check alone would pass a plain project or version name, so the guarantee rests on the closed lists and on callers passing only declared names: no path, URL, version name, project name, part number or user text is ever an attribute, and no attribute's count of values grows with a design. The SDK's resource is fixed (`service.name=benchhand`), so `OTEL_RESOURCE_ATTRIBUTES` adds nothing to an OTLP export.
4. **Local by default.** Every 30 s, and at shutdown, the server appends each point of the interval as one JSON line to `.benchhand/metrics.jsonl` of the bound project, beside `jobs.sqlite`. The points are deltas. Before the next lines would take it past 4 MiB the file is renamed to `metrics.1.jsonl`, replacing the one before, so each holds at most 4 MiB, in whole lines. One writer at a time holds `metrics.lock` for the size check, the rotation and the write, and a write that fails part way is cut back. `.benchhand` and the file are opened with no link followed, and a file that isn't a regular one is refused. The last export at shutdown waits only for what is left of the exit deadline, and is dropped past it. With no project bound the points are dropped. `BENCHHAND_METRICS=off` turns the file off.
5. **OTLP only when asked.** `BENCHHAND_METRICS_OTLP=1` adds an OTLP over HTTP exporter, configured by the standard `OTEL_EXPORTER_OTLP_*` variables. Its package, `opentelemetry-exporter-otlp-proto-http`, isn't a dependency: the user adds it (`uv tool install benchhand --with opentelemetry-exporter-otlp-proto-http==1.46.2`). Without it the server logs the fix and keeps the metrics local. A general `OTEL_EXPORTER_OTLP_ENDPOINT` in the environment turns nothing on by itself.
6. **Metrics never fail a build.** Recording swallows every error. A failed export logs one warning and drops its points. An export, and the flush at shutdown, is bounded at 5 s. `benchhand jobs timing` still reads the journal and the kept result; the metrics add to it and replace nothing.
7. **The profilers are dev-only.** py-spy, memray, pyinstrument and VizTracer are pinned in the workspace's `dev` group, never in a shipped package. `task profile -- <command>` runs py-spy with `--subprocesses --idle --native` to a speedscope file and an SVG, and memray, pyinstrument or a VizTracer timeline of the host and its subprocesses when asked, into the git-ignored `profile/`. Profiling is no MCP tool: the profilers need rights to trace a process, and their output is large. The agent gets the guide topic `performance` instead, and `docs/performance.md` is the development guide.

## Alternatives

- **No metrics, the job's `timing` alone.** It answers one build and can't show a cache that never hits or a provider that is always busy across builds.
- **OTLP by default, to a local Collector.** A user with no Collector gets failed exports, and one with a remote endpoint set for another tool would send their data without choosing to.
- **A benchhand setting in `benchhand.toml`.** A project file travels with the design, so a shared project could turn export on for everyone who opens it. An environment variable stays with the user.
- **An MCP tool that profiles.** Ruled out by the owner: the tracing rights, the size of the output and the dev-only dependencies.

## Consequences

- A user who asks where their time went can read `.benchhand/metrics.jsonl`; nothing leaves the machine unless they set both the variable and the exporter package.
- A new instrument is one function in `benchhand_core.telemetry` and one call at a boundary, with its attributes checked by the same rule. A test with the SDK's `InMemoryMetricReader` holds the instruments and their attributes.
- The core's dependency set grows by `opentelemetry-api` and its own small dependencies; the app's by `opentelemetry-sdk`.
