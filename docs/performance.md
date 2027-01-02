# Performance

How to find and fix where benchhand spends its time, for agents and people working on benchhand itself. [ADR-0035](adr/0035-local-metrics-dev-profilers.md) records the metrics and the dev-only profilers; [testing.md](testing.md#codspeed-benchmarks) describes the CodSpeed benchmarks.

An agent that uses benchhand to design a part reads the guide topic `performance` instead (`benchhand prime performance`): it explains a build's `timing` and the metrics file, and leaves profiling to development.

## The tools

| Question | Tool |
| --- | --- |
| Did a change make the benchmarked code slower? | CodSpeed's pull-request comment: the simulation set, CPU instructions on x64, not memory |
| Did it slow code that reads files, starts processes or runs a kernel? | CodSpeed's wall-time set, with the `bench:macro` label or a `macro_test` dispatch |
| Where did one real build's time go, stage by stage? | `benchhand jobs timing <job_id>`, or `jobs.result`'s `timing` |
| Across builds: which stages are slow, does the cache hit, do providers queue? | `.benchhand/metrics.jsonl` |
| Where does one command spend wall time, as a readable call tree? Async code? | `task profile -- --pyinstrument <command>` |
| Where is a running or hung process stuck, with no code change? | `py-spy dump --pid <pid>` |
| Which functions burn the time of a whole workload, subprocesses and native frames included? | `task profile -- <command>` (py-spy) |
| Lowest overhead on a long-lived process? | py-spy, attached with `py-spy record --pid <pid>` |
| What allocated the memory that is still live? | `task profile -- --memray <command>` |
| Concurrency, serial waits: the timeline of one build across the host and its providers? | `task profile -- --viztracer <command>` (VizTracer), opened with `vizviewer` |
| Python 3.15, no install? | `python -m profiling.sampling` |

The table follows the `lang-python-profiling` skill. Scalene, Austin and `python -X perf` answer the questions that skill lists for them; none is a dependency here, so run one through `uvx` when its question comes up.

## Before a release: optimise

Do this before a stable release and before an rc cut, after the candidate's code is in. It is manual: the release workflow runs no tests.

1. **Before the cut, read CodSpeed on the candidate's commit.** The tag's own report doesn't exist until the tag is pushed, so review the candidate first: the simulation set's results on `main` at that commit, and the wall-time set dispatched on it (`gh workflow run codspeed.yml -f macro_test=true`). List each benchmark that regressed past CodSpeed's noise against the previous release, and each that is slow for what it does.
2. **Profile each one's path.** Run the public entry point the benchmark calls, on the same input, under `task profile -- python -m pytest tests/benchmarks/<file>.py -k <name>` (add `--codspeed` only when CodSpeed's own runner is wanted). Read the py-spy speedscope file for the functions with the most wall time.
3. **Measure a real build.** Build a fixture that stands for real work, such as `tests/fixtures/lamp-fdm-full` or `tests/fixtures/threaded-fdm`, through `benchhand mcp`, then read `benchhand jobs timing <job_id>` and the project's `.benchhand/metrics.jsonl`: the slow stages, the cache hit and miss counts, and the provider request waits. Profile the slow stage with `task profile`.
4. **Fix one thing at a time**, with the same workload before and after, and put both timings in the pull request. A fix that changes what a check credits is not a speed fix.
5. **After the tag, compare the release run.** The push of the tag `rc/v*` runs both sets as a release run, which CodSpeed compares with the previous release's run. A regression found only here goes to the next rc.

## A change's impact

- **The pull-request comment.** A pull request that changes `packages/`, `tests/benchmarks/`, a manifest or the workflow runs the simulation set on x64, and CodSpeed comments with the benchmarks it changed. A regression past the noise needs a reason in the pull request or a fix.
- **The wall-time set.** When the change touches what the simulation can't count, such as the filesystem, a subprocess, the provider round trip, a kernel or the storage seal, run this set too. Add the `bench:macro` label to a same-repository pull request, or dispatch the workflow with `macro_test` (`gh workflow run codspeed.yml -f macro_test=true`). `gen: gen2` confirms a Gen 1 result on x64.
- **A real build.** For a change to the build's stages, the cache or the provider host, compare `benchhand jobs timing` of one fixture's build before and after, on the same machine.

## When to add a benchmark, and to which set

Add one when a change makes code hot that no benchmark covers, or when a regression slipped past the sets. Call a public entry point on a small fixed input, with every file read in a fixture.

- **Simulation set** (`tests/benchmarks/test_bench_*.py`): CPU work only, such as a rule, a CEL evaluation, a contract validation or a walk of a record already read. It runs on every relevant pull request.
- **Wall-time set** (`tests/benchmarks/walltime/`): work whose cost is a system call, a file or a process, which the simulation can't see. Each test carries a `# walltime-justified:` line naming that cost.

## The metrics file

`benchhand mcp` appends the core's metrics to `.benchhand/metrics.jsonl` of the bound project every 30 s and at shutdown, one JSON line per point, as deltas: `metric`, `unit`, `attributes`, `at` and `start`, and a histogram's `count`, `sum`, `min`, `max`, `bounds` and `counts` or a counter's `value`. The metrics are `benchhand.build.stage.duration`, `benchhand.cache.hits` and `benchhand.cache.misses`, `benchhand.provider.request.wait` and `benchhand.provider.request.duration`, and `benchhand.jobs.ended`. Attributes hold names the code fixes: a stage, a cache kind or a job status from a closed list, and a provider, a hook or a job kind as its manifest or tool declares it; never a path, a part, a version or a folder name. The file holds whole lines only: a write that fails part way is cut back, and one writer at a time, across servers, holds `metrics.lock` beside it. Before the next lines would take it past 4 MiB, the file moves to `metrics.1.jsonl`, so each file holds at most 4 MiB; a line that can't fit an empty file is dropped. The folder and the file are never followed through a link, so the metrics stay in the project's own `.benchhand`. The last export at shutdown takes only what is left of the server's exit deadline, and is dropped when it can't finish in that time.

- `BENCHHAND_METRICS=off` turns the file off.
- `BENCHHAND_METRICS_OTLP=1` also exports over OTLP, configured by the standard `OTEL_EXPORTER_OTLP_*` variables, once `opentelemetry-exporter-otlp-proto-http` is installed beside benchhand (`uv tool install benchhand --with opentelemetry-exporter-otlp-proto-http==1.46.2`). Its points carry the fixed resource `service.name=benchhand`: `OTEL_RESOURCE_ATTRIBUTES` and `OTEL_SERVICE_NAME` aren't read. Nothing leaves the machine otherwise.

## `task profile`

`task profile -- [--memray] [--pyinstrument] [--viztracer] <command> [args...]` runs the workload from the checkout's environment and writes into a folder of its own, `profile/<UTC stamp>-<random>/`, so two runs in the same second never share one; git ignores `profile/`:

- `py-spy.speedscope.json` and `py-spy.svg`: `py-spy record --subprocesses --idle --native`, one run per file, so the workload runs twice. Open the first in [speedscope](https://www.speedscope.app).
- with `--memray`, `memray.bin` and `memray.html`, its flamegraph.
- with `--pyinstrument`, `pyinstrument.html`, one call tree.
- with `--viztracer`, `viztracer.json`: one timeline of the host and each Python process it starts, a provider included, since VizTracer follows subprocesses by default. Open it with `vizviewer profile/<run>/viztracer.json`. VizTracer traces every call, so the workload runs slower under it; read the order and overlap of the spans, not their length.

memray, pyinstrument and VizTracer run a Python program, so the command is then `python` with its arguments or a console script such as `benchhand`. py-spy starts the workload as its own child, so it needs no extra rights on Linux or macOS; attaching to a running process with `--pid` may need `sudo` or a relaxed `kernel.yama.ptrace_scope`.

## Never assert a time

A test never fails on a time. CodSpeed's benchmarks record how the code performs and never fail on one ([testing.md](testing.md#codspeed-benchmarks)), and the job's `timing` and the metrics only record. A test asserts behaviour instead, such as which stages ran, what the cache supplied or which metric a build recorded. The one exception is the `bench` marker's wall-time budgets of the plan, which `task bench` runs on a quiet machine, and a CodSpeed benchmark replaces one where its comparison is the better guard.
