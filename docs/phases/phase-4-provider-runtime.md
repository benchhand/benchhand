# Phase 4: the provider runtime against a copy of a real record

Status: run for the owner's review gate (bead `bhn-hmx5`, spec 010, `specs/010-provider-runtime/quickstart.md` sections 11 and 12). Written 2026-12-20 against `main` at `d36e066cf`. The run used a copy of the public lamp-arm reference record. `reference/` was only read (`git status` is clean). This page gives counts, digests, exit codes, times and bead ids. It holds no file name, value or line from the record (constitution X).

Phase 4 of spec 010 is the provider runtime: discovery, the host, environments and warm-up, jobs, and the `benchhand <provider> <command>` mount. This gate runs the built code on a record copy, the way `docs/phases/phase-3-provider-runtime.md` did for the settings table.

## Verdict

- **`benchhand doctor --json` ran and started no provider, but it doesn't report providers.** Exit 1, verdict `unknown`, because the required Chromium check is `unknown` (the render provider isn't installed). The envelope validates against the published envelope schema (0 violations). Its provenance lists no provider (`providers: []`) and its `warm_reason` is `no provider ran`. The report has six checks and none of them is a provider's manifest, environment state or needs. `DoctorService` has a check for each provider's environment (`provider.environment.<name>`), but the `env.doctor` tool doesn't pass it the providers (F1).
- **`benchhand doctor --warm` doesn't exist.** Exit 2, `No such option: --warm`. No warm-up ran from the command line, so no first-response time, completion time or slowest build comes from it (F2). The warm-up's own acceptance test measured the numbers instead (below). They are information only, as the owner decided on 2026-12-20: there is no 20% pass or fail.
- **`benchhand freecad probe` exits 1 with `unknown`.** FreeCAD is the only built-in provider, and this machine has no FreeCAD, so the host refused before it started a process: `provider.external_missing` on `freecad:cli/run`. The envelope validates against the published envelope schema (0 violations). It carries no payload, so there is no provider result to show (F3).
- **The record copy is unchanged.** The hash of `design/` is equal before and after. The project folder's hash differs by one file, the chain's own audit under `.benchhand/`, which the first host call wrote (see [The hashes](#the-hashes)).
- **The host's per-call overhead is under the 5 ms goal.** A 59 KiB message takes 2.95 to 3.00 ms out and 2.12 to 2.15 ms in, best of the benchmark's runs, over 3 runs. Information only.
- **`just check` exited 1 on the first run and 0 on the second.** The first run's one failure is a known load flake, fixed in PR #787, which hasn't landed. The failing test passes alone (exit 0). See [just check](#just-check).
- **No product code was changed.** The brief says to record the three findings below and fix nothing, so the PR adds this page only.

## The copy

- **The record:** `reference/examples/lamp-arm/hw`, copied with `cp -R` as in the Phase 2 record-validation run, then migrated the way `tools/cel_smoke/cel_smoke/records.py` does it (`migrated_record`). The migration's dry run is `ready` with 10 changed files and no refusal. Its changes were written over the copy, which went under `<work>/migrated/design/`. That is the layout the loader reads, and `read_evaluation_record` read it with 0 findings. The record has 40 files. The project root is `<work>/migrated`, and `design/` is the record.
- **Where:** one `mktemp -d -p` folder under `/local/home/sjors/dev/wt/hmx5`. Nothing was committed from it, and the run deleted it at the end.
- **Why not the test project's record:** the lamp-arm fixture is public and the brief names it. Phase 3 used the test project's `hw/`.

## Commands and exit codes

`<copy>` is the project root. Every `benchhand` command ran as `uv run benchhand … --project <copy>` from this worktree, with the dev install (`uv sync --all-packages`). The wall time includes `uv run`.

| # | Command | Exit | Wall |
|---|---|---|---|
| 1 | `cp -R reference/examples/lamp-arm`, then the migration above (`uv run python prep.py <work>`) | 0 | |
| 2 | the hash of `<copy>` and of `<copy>/design` (the hash, before) | 0 | |
| 3 | `uv run benchhand doctor --json --project <copy>` | **1**, verdict `unknown` | 1.93 s |
| 4 | `uv run benchhand doctor --warm --project <copy>` | **2**, `No such option: --warm` | 1.93 s |
| 5 | `uv run benchhand freecad probe --project <copy> --json` | **1**, verdict `unknown` | 1.89 s |
| 6 | `uv run python val.py`: `violations()` of `benchhand_contracts.validation` against the envelope schema, on the output of commands 3 and 5 | 0, 0 violations each | |
| 7 | `uv run pytest -s -p no:cacheprovider packages/benchhand-core/tests/api/test_provider_environments.py -p no:xdist` (the warm-up numbers) | 0 | 151.5 s |
| 8 | `uv run pytest -s -m bench packages/benchhand-core/tests/api/test_provider_host.py -k host_overhead`, three times | 0, 0, 0 | 3.5 s |
| 9 | the hash of `<copy>` and of `<copy>/design` (the hash, after), then `diff` of the two lists | 0, the one difference below | |
| 10 | `just check` with `TMPDIR` in a `mktemp -d -p` folder, first run | **1**, `test` failed on a known flake (PR #787) | 16 min |
| 11 | `uv run pytest -p no:xdist -k test_tool_bounds` on the one failing test | 0 | 7.5 s |
| 12 | `just check`, second run | 0 | 16 min |
| 13 | `uvx slopvac@2.18.1 lint` on this page and on the PR body | see the checklist | |

Commands 3 to 5 each ran twice, once to read the output and once timed. Their exit codes and output were the same, apart from the doctor's `elapsed_ms` (32 then 31).

## `doctor --json`

The envelope's `status` is `ok` and its `verdict` is `unknown`. The payload is a `DoctorReport` of `unknown` status in 31 ms.

| Check | Required | Status |
|---|---|---|
| `uv` | yes | `pass` |
| `config` (`benchhand.toml`) | yes | `pass` |
| `chromium` (the render provider) | yes | `unknown`, the render provider isn't installed |
| `viewer.threejs` | no | `unknown`, the viewer isn't installed |
| `freecad` | no | `warn`, no supported FreeCAD found |
| `fea.solver` | yes | `skip`, the project's profile doesn't enable FEA |

Exit 1 follows from the required `unknown` check (`cli/doctor.py`: an `unknown` required check never passes). No finding, no next action, and `provenance.providers` is empty.

Whether it started a provider: the provenance lists none, and no `freecad` process was running afterwards. Starting one would have needed a FreeCAD, which isn't installed.

## `doctor --warm`

The option doesn't exist in `packages/benchhand/src/benchhand/cli/doctor.py`. Typer exits 2 with `No such option: --warm`, and the command printed nothing on stdout. The warm-up exists as a service (`providers/environments/warmer.py`, `env/providers.py`: `warm_provider`) and `setup` steps call it. Nothing on the command line starts it.

The warm-up's acceptance test (quickstart section 7) runs the real warmer on synthetic wheels, offline with `--find-links`. The brief's "same offline conditions" are those. In command 7 it printed:

| What | Time |
|---|---|
| Warm-up start answered (FR-036) | 0.002 s |
| First response (SC-006) | 0.002 s |
| Warm-up completion | 10.588 s |
| Slowest single build | 10.550 s |
| The test's bound (slowest build plus 20%) | 12.659 s |

Information only: the warm-up finished 0.04 s after the slowest build, with three missing environments built in parallel. The test passed with the rest of its file.

## `freecad probe`

FreeCAD is the only provider under `benchhand_core/providers/builtin/`. The `sheet-flatmat`, `kernel` and `echo` providers aren't built in, and nothing in this copy names their manifests. The envelope, redacted to its shape:

```json
{
  "status": "ok",
  "verdict": "unknown",
  "warm": true,
  "warm_reason": "no provider ran",
  "findings": [
    {"code": "provider.external_missing", "severity": "error", "message": "<text>", "action": "<text>", "subject": "freecad:cli/run"}
  ],
  "next_actions": [],
  "guidance": "<text>",
  "provenance": {
    "tool": "provider.cli",
    "benchhand_version": "0.0.0",
    "contracts": {"input": {"id": "<url>", "version": "0.1.1"}, "payload": {"id": "<url>", "version": "1.5.0"}},
    "arguments_sha256": "<digest>",
    "inputs": [{"root": "package", "path": "providers/builtin/freecad/benchhand-provider.toml", "sha256": "<digest>"}],
    "providers": [],
    "cached": false
  }
}
```

It validates against `https://benchhand.github.io/benchhand/contracts/envelope/envelope.schema.json` with 0 violations. The finding names the missing FreeCAD: `FREECADCMD` isn't set, and neither the managed install, `PATH` nor the usual places have one. The envelope has no `payload`, so no `CliRunResult` to check against `provider/protocol.schema.json`. The quickstart's other outcome, exit 2 with `infra.provider.spawn_failed`, didn't occur: the host never reached a spawn.

## The host's overhead per call

The bench test `test_connection_host_overhead_for_a_60_kib_message_is_under_5_ms` (marker `bench`, the plan's goal and spec 010 SC-002) measures the host's work on one 59 KiB message: framing out and in, best of its runs. It ran three times, serially, with a load average of 7 at the end.

| Run | Out (ms) | In (ms) |
|---|---|---|
| 1 | 3.00 | 2.15 |
| 2 | 2.95 | 2.13 |
| 3 | 2.97 | 2.12 |

Each is under the 5 ms goal. Information only. This is the connection's framing, not a full call through the chain. The chain's own per-call overhead is in `docs/phases/phase-2-tool-chain.md`.

## The hashes

The hash is the sha256 of the sorted list of `sha256sum` lines, one per file, as `find . -type f | sort | xargs sha256sum`.

| What | When | Hash | Files |
|---|---|---|---|
| The record, `design/` | Before | `5de5984f686c979a1718098ac6dec41b1cbf492bad5ce19375735184ef63eb3a` | 40 |
| The record, `design/` | After | `5de5984f686c979a1718098ac6dec41b1cbf492bad5ce19375735184ef63eb3a` | 40 |
| The project folder | Before | `c7100d336f7aad2e96ced9ee59eb474a370874dc5c0dd2c1f5e4a69df68f7e2f` | 40 |
| The project folder | After | `de506449090a22d7655451be75253a9ef82b786b5e196658edff8aaed3ec81c1` | 41 |

The record is unchanged. The project folder gained one file, `.benchhand/logs/audit/2026-12-20.jsonl`: the chain's audit of the host calls (its digests, codes and status, never the record). It is the host's own state, outside `design/`, and `diff` of the two lists shows nothing else.

## just check

Run with `TMPDIR` in a `mktemp -d -p` folder, never `/tmp`, as the brief says. Both runs started from the same code.

- **First run: exit 1.** 18 of 19 recipes passed. `test` failed: 19,223 passed, 26 skipped, 1 xfailed, **1 failed**, in 475 s. The failure is `packages/benchhand-core/tests/cel/test_rule_lists.py::TestCompileBounds::test_tool_bounds[timeout-cel.compile.timeout-COMPILE_TIMEOUT_SECONDS]`. It fails on `assert time.monotonic() - started < 10`, a wall-time bound, while `test-fuzz` (957 s) and `test-wheel` ran beside it. The lead identified it as a known load flake, fixed in PR #787, which hasn't landed. Run alone, the same test passes: exit 0 (command 11).
- **Second run: exit 0.** It was already running when the lead's note to run only the one test arrived, and it finished before the note was read. All 19 recipes passed: `test` in 658 s, `test-fuzz` 954 s, `test-wheel` 185 s, `typecheck` 117 s, and the rest under 100 s. Its `test` summary line wasn't kept, because a passing recipe's log isn't printed.

No product code or test was changed.

## Open stub beads of spec 010

`bd list --label spec-010 --label stub --status open --json` returns **0 beads**. The spec's stub beads are closed: a list without the status filter finds 7, and all 7 are closed (`bhn-1jr5`, `bhn-j2yg`, `bhn-oqqf`, `bhn-mol-psm3.10`, `bhn-gicu`, `bhn-iqe2`, `bhn-k9ib`). The only open beads with `spec_id` `010-provider-runtime` are the spec's epic `bhn-cy83` and its molecule `bhn-mol-abu4`.

The code still carries `STUB(` markers that name provider-related beads. `git grep -n 'STUB(' -- packages providers tools` finds these:

| Bead | Status | Where |
|---|---|---|
| `bhn-6t0` | open (`phase-4`, no `spec-010` label): resident kernel providers and `warm` in results | `middleware/failures.py:87` |
| `bhn-funs` | closed | `middleware/provenance.py:88` |
| `bhn-mol-psm3.1` | closed | `providers/connection.py:144` |
| `bhn-iqe2` | closed | `providers/process.py:205` |
| `bhn-ut5o` | closed | `providers/environments/builder.py:99`, `warmer.py:59`, `config/provider_limits.py:53` |
| `bhn-rfso.2` | closed | `flow/loader.py:110` |

Five of these six markers name closed beads (`bhn-funs`, `bhn-mol-psm3.1`, `bhn-iqe2`, `bhn-ut5o`, `bhn-rfso.2`), so their comments are stale or their work moved. I read `bd` only and wrote nothing.

## Findings

| # | Where | Finding |
|---|---|---|
| F1 | `benchhand_core/env/tools.py`, `env/doctor.py` (`PROVIDER_NAMES_CHECK_ID`, `ENVIRONMENT_CHECK_PREFIX`) | `doctor --json` has no row for any provider. The service can report each provider's environment, and the tool body runs it over the Phase 3 sources only. The brief's expected output, each provider's manifest, environment state and needs, isn't shown. |
| F2 | `packages/benchhand/src/benchhand/cli/doctor.py` | `doctor` has no `--warm`. The brief and the bead ask for it. Spec 009's doctor and spec 010's warm-up are both built, and the command doesn't connect them. |
| F3 | `providers/builtin/freecad/benchhand-provider.toml` | The only built-in provider needs a FreeCAD that the machine doesn't have, so its probe can't pass here. The bead said "the echo provider until the Phase 4 providers land". No built-in provider runs on a machine without FreeCAD, so the probe's envelope has no payload and the host's `cli/run` path isn't covered by this run. `sheet-flatmat` and `kernel` aren't built in. |

## Known gaps

- **No provider ran.** The probe stopped at the host's FreeCAD check, and doctor started nothing. The run says nothing about a started provider's output.
- **The warm-up times come from the acceptance test.** The command gives none. They are 10.6 s on synthetic wheels. A real environment build may differ.
- **One copy of one public record.** It has no sealed folders, binary files or `.cad/`. The test project's record wasn't used.
- **`just check` exit 0 took a rerun.** The first run failed on a load flake whose fix (PR #787) hasn't landed.

## Validation checklist for the lead

1. `docs/phases/phase-4-provider-runtime.md` is the only file this branch adds: `git diff --stat origin/main...HEAD`.
2. `uvx slopvac@2.18.1 lint docs/phases/phase-4-provider-runtime.md` exits 0 with 0 errors.
3. Read the commands table against `specs/010-provider-runtime/quickstart.md` sections 11 and 12.
4. Decide F1 to F3: file beads, or fix `doctor` (providers and `--warm`) before the gate closes.
5. Decide the gate: the acceptance sentence asks for `doctor --warm` times, a probe envelope with a result, and `just check` exit 0. The last holds on the second run; the first two don't.
