<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Implementation Plan: Provider runtime

**Branch**: `specs/010-provider-runtime` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/010-provider-runtime/spec.md`, owner's list item 27. Clarify signed off by the owner on 2026-11-28. The plan-alignment items of the cross-spec ledger are applied to the spec (its Clarifications, "Session 2026-11-28 (plan alignment)").

## Summary

This spec builds both sides of the provider protocol: the runtime package that providers are written on, and the provider host inside the server. The plan builds it in this order:

1. The catalogue's `provider-job` question, settled in Phase 2.
2. The provider settings contract, which spec 009 composes into `benchhand.toml`, first in Phase 3.
3. Everything else in Phase 4:
   - the protocol and manifest contract changes;
   - the runtime package, rebased from the prior work, with the code digest;
   - the provider half of the conformance kit;
   - the host's process and connection core, with the kit's host half as its API test;
   - residency and the per-call provider report;
   - the environments;
   - discovery and inspection;
   - provider-backed jobs over spec 004's `JobWork`;
   - the CLI mount, with its two spec 011 descriptors.

The host is synchronous and thread-based, like the prior work's runtime (research R2). It starts every provider under the job service's supervisor, which is what keeps a provider and its children from outliving a server that is killed outright (research R3). It adds no middleware: a call reaches the host only through a tool body inside spec 011's chain (FR-070).

## Technical Context

**Language/Version**:

- Python 3.12 and later for the host and the CLI (`packages/benchhand-core/pyproject.toml:7`; ruff `target-version = "py312"`).
- Python 3.11 and later for the runtime package (`packages/benchhand-provider/pyproject.toml:7`), because a provider runs in its own interpreter, such as FreeCAD's.
- TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- `benchhand-contracts`: the published schemas, the generated pydantic models and `validation.violations()`.
- `uv`, as a program, for the environment builder. `benchhand doctor` checks that it is there (spec 009).
- The standard library: `subprocess`, `threading`, `fcntl`, `hashlib`, `urllib.request` and `importlib.metadata`.
- Spec 011's `benchhand_core.middleware.digest` (RFC 8785 and sha256) for the environment key. The ledger moves it to spec 011's B1 or B2.
- Spec 004's supervisor, `SupervisedProcess` and `JobWork`.
- One third-party package: msgspec, the JSON codec of the framing (owner, 2026-12-16). The runtime package depends on `benchhand-contracts` and msgspec.

**Storage**:

- No table in `state.sqlite` and no file in the project.
- The environments and the CLI mount's output folders live in the user cache folder, `BENCHHAND_CACHE_DIR` or the platform default, outside every project (A-3; research R9).
- The container image ships prebuilt environments under `BENCHHAND_PREBUILT_ENVS`.

**Testing**: pytest, with the kinds in `docs/testing.md`:

| Kind | Files |
| --- | --- |
| Unit | `packages/benchhand-provider/tests/test_runtime.py` and `test_code_digest.py`; `packages/benchhand-core/tests/providers/test_environment_key.py` and `test_deadlines.py` |
| Contract | `tests/test_provider_contracts.py` (new), and the existing `tests/test_contracts.py`, which needs examples on every protocol object shape |
| API | `packages/benchhand-provider/tests/test_conformance.py` (the provider half); `packages/benchhand-core/tests/api/test_provider_host.py` (the host half), `test_provider_lifetime.py`, `test_provider_residency.py`, `test_provider_environments.py`, `test_provider_discovery.py` and `test_provider_jobs.py`; `packages/benchhand/tests/api/test_provider_cli.py` |
| Architecture | `packages/benchhand-core/tests/test_import_boundary.py` (FR-040, research R21), and the import-linter contracts in `pyproject.toml` with `tests/test_import_contracts.py` |

Every provider in a test is synthetic. The environment tests build real uv environments offline, from wheels of synthetic packages built into a temporary folder, with `--offline` and `--find-links`. They reach no index. No test needs FreeCAD, a kernel or Chromium, so none of them is an end-to-end test (constitution IX).

The prototype cases ported as behaviour:

| Oracle | Behaviour | New test |
| --- | --- | --- |
| `reference/skills/cad-flow/tests/test_process_lifecycle.py:136` | a family that ignores SIGTERM is killed with its group | `test_provider_lifetime.py`, the timeout kill (FR-020) |
| `test_process_lifecycle.py:155` | the group dies when its parent is killed outright | `test_provider_lifetime.py`, SC-003 (FR-024) |
| `test_process_lifecycle.py:174` | a timeout ends the whole family before it reports | `test_provider_host.py`, `provider-timeout` (FR-020) |
| `test_process_lifecycle.py:201` | a process left behind by a finished command is killed | `test_provider_residency.py`, a non-resident provider's child after shutdown (FR-026) |
| `test_process_lifecycle.py:209` | a missing program is reported by name | `test_provider_host.py`, `provider-spawn-failed` as a finding (FR-033) |
| `test_process_lifecycle.py:380` | a worker dies with its parent killed in the middle of a call | `test_provider_lifetime.py`, a kill mid-request (FR-024) |
| `reference/skills/cad-model/tests/test_runner_parallel.py:357` | workers share the runner's process group | `test_provider_residency.py`, a resident provider's children die with its group (FR-028) |
| `reference/skills/cad-record/tests/test_store.py:90` | code digests name explicit files | `test_code_digest.py`, the digest covers the listed roots only (FR-029) |

`reference/skills/cad-model/tests/test_scriptenv.py` isn't ported. It tests the prototype's script-header parsing, which the manifest replaces. The prior work's own tests, `test_runtime.py` and `test_conformance.py` with the fixtures `faulty_provider.py` and `raw_provider.py`, come over with the rebase (research R20).

**Target Platform**: macOS and Linux natively, and Windows through the container (FR-069, A-2). On native Windows the host starts no provider (research R18).

**Project Type**: two library packages and a CLI in the uv workspace, with generated contract outputs.

**Performance Goals**:

- A cold start that builds several environments gives its first response before the builds end, and runs the builds at once, up to the pool bound (SC-006, amended 2026-12-20: a gated builder shows the overlap, and no duration is asserted).
- A provider process computes its code digest once (SC-007).
- The host's own cost per call for a message under 64 KiB, the provider's work excluded, is one serialisation, one walk for the transport limits and two schema checks to send it, and one parse and two schema receives to take it in, counted in `test_provider_host.py` (amended 2026-12-20, bhn-92cn8: counted in passes over the message, no time budget; it was "under 5 ms", an estimate).

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:43`): `C901` at most 10 (`pyproject.toml:48`), and `PLR0912` (12 branches), `PLR0915` (50 statements) and `PLR0913` (5 arguments) at ruff's defaults.
  - The connection's read loop dispatches on the message kind through a table of handlers, not one `if` chain.
  - Requests carry one `HookRequest` value rather than many arguments.
- `just typecheck` reports no errors.
- POSIX only, and no network in tests.
- No secret in a provider's environment, a command line or a log (constitution X; research R17).

**Scale/Scope**: the 8 built-in providers of design plan Phase 4, up to 16 requests in flight per provider, and a few environment builds per machine. No phase before 4 calls a provider.

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The host is inside the server, which is the runner (ADR-0004). It serves tools and owns no tool of its own (A-13). The CLI mount adds read and admin subcommands only, and an admin entry has no MCP tool (FR-053). |
| II. Contracts have one source | Pass | Every new or changed shape is TypeSpec under `contracts/provider/`: the protocol and manifest changes, `ProviderSettings` and the CLI mount's input models and descriptors. The host's types are in-process only. Spec 009 composes `ProviderSettings` into `benchhand.toml` and doesn't copy it. |
| III. Every integration is a provider | Pass | This spec is the provider boundary. Providers run out of process over JSON-RPC on stdio, each in its own environment (FR-002, FR-030, FR-031). The core imports no kernel, FreeCAD or provider code, and a test enforces it (FR-040). GPL tools run only in a provider's process (FR-041, FR-071). |
| IV. Flow is data, gates guide | Pass | The host holds no stage, gate or mode logic. The mount's descriptors are class `none`. |
| V. Results are honest | Pass | A missing hook, a failed environment, an unavailable provider and a native Windows host all give UNKNOWN, never pass (FR-016, FR-027, FR-035, FR-069). Every fault is a named failure, never a crash (FR-065). Exit 2 is kept for start and infrastructure failures (FR-054). |
| VI. Record is the truth | Pass | Environments are disposable caches outside the record (FR-034). A provider writes only under its `outDir`, and the host accepts only listed, verified artifacts (FR-014). The server stays the only writer of the record (FR-015). |
| VII. STEP AP242 | Not applicable | No geometry or exchange format. The hooks that produce STEP are the kinds' specs (FR-063). |
| VIII. Rewrite to the prototype's behaviour | Pass | No prototype code is ported. Eight oracle cases are ported as tests, and `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | The kit drives real processes in both directions. Every provider in a test is synthetic, and no test needs FreeCAD, a kernel or Chromium. |
| X. Public by default | Pass | No test-project data. The allowlisted environment passes no secret (research R17). New files carry SPDX headers. |
| Constraints | Pass | Python in the uv workspace. No Rust: the prior work's Rust provider isn't merged (research R19). Ruff limits as above. No flag (research R22). |

No principle fails, and nothing needs justifying before design.

## Project Structure

### Documentation (this feature)

```text
specs/010-provider-runtime/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
├── quickstart.md    # Phase 1
└── checklists/
```

There is no `contracts/` folder under the spec. Shapes have one source, `contracts/` at the repository root (ADR-0017), and the section [Contracts](#contracts-typespec-under-contracts) lists what this plan adds there.

### Source code (repository root)

```text
contracts/
├── main.tsp                              # imports the two new files
└── provider/
    ├── protocol.tsp                      # changed: codeDigest, CliCommandName, CliRunParams
    ├── manifest.tsp                      # changed: ProviderName, cli access, files, uv lock
    ├── settings.tsp                      # new: Provider.Settings, ProviderSettings
    └── cli.tsp                           # new: Provider.Cli, the mount's inputs and two descriptors

docs/contract/provider-protocol.md        # §5, §7, §8, §9, §11 prose (B3)
docs/contract/versioning.md               # the protocol 1.2.0, manifest 1.2.0 and new provisional entries
docs/architecture/capabilities.yaml       # provider-job settled (B1)

packages/benchhand-provider/
├── src/benchhand_provider/
│   ├── framing.py, contract.py, context.py, errors.py, provider.py, cli.py   # the prior work, rebased
│   ├── digest.py                         # code_digest (FR-029)
│   └── conformance/
│       ├── cases.py, runner.py, session.py, watch.py                         # the provider half
│       └── fake_provider.py              # the host half (FR-058)
├── examples/echo/                        # the reference provider (FR-061)
└── tests/
    ├── test_runtime.py, test_code_digest.py, test_conformance.py
    └── fixtures/faulty_provider.py, raw_provider.py

packages/benchhand-core/src/benchhand_core/providers/
├── __init__.py                           # ProviderHost and the public names
├── host.py                               # ProviderHost: discover, inspect, lease, close
├── process.py                            # ProviderProcess: the supervisor with three pipes, the stderr ring
├── connection.py                         # Connection: initialize, dispatch, ids, maxInFlight, shutdown
├── calls.py                              # PendingCall, HookOutcome, ProviderFailure, artifact checks
├── deadlines.py                          # Deadlines and the timer thread
├── diagnostics.py                        # the provider.* finding codes (research R5)
├── residency.py                          # leases, idle shutdown, the restart rule, ProviderUse
├── discovery.py                          # built-in, settings and entry-point manifests; precedence
├── inspection.py                         # ProviderInspection (FR-045)
├── environments/
│   ├── key.py                            # EnvironmentKey
│   ├── builder.py                        # uv builds, locks, prebuilt folders, pinned files
│   ├── warmer.py                         # EnvironmentWarmer and EnvironmentState
│   └── freecad.py                        # the FreeCADPython protocol and its stub
├── jobs.py                               # ProviderRequestWork (JobWork)
└── builtin/                              # built-in provider manifests, package data (empty until Phase 4 providers)

packages/benchhand-core/tests/
├── providers/test_environment_key.py, test_deadlines.py
├── api/test_provider_host.py, test_provider_lifetime.py, test_provider_residency.py,
│   test_provider_environments.py, test_provider_discovery.py, test_provider_jobs.py
└── test_import_boundary.py

packages/benchhand/src/benchhand/provider_commands.py   # the mount (FR-051 to FR-054)
packages/benchhand/tests/api/test_provider_cli.py

tests/test_provider_contracts.py
```

**Structure decision**: no new package. The runtime and the kit are in `benchhand-provider`, the host is the `benchhand_core.providers` subpackage, and the mount is one module of the CLI (research R1).

**Provider exit (FR-022)**: `Provider.run()` serves until `exit` or end of input, runs the functions registered with `Provider.at_exit` and then calls `os._exit` with the protocol's status, so hook threads and a blocked writer never hold up the exit. The functions run in order on one daemon thread and have `AT_EXIT_SECONDS` (1.0 s, exported by `benchhand_provider`) together: half the host's 2 s wait before it kills the process group. That is a constant, not a setting, and it has no entry in spec 009's limit registry. No function starts at or after `AT_EXIT_SECONDS` less 0.1 s, the time kept for the note. When they haven't finished, one line on standard error says they ran out of time, and the process exits with them still running. The first user is the FreeCAD runner (spec 015), which ends its job's process group there.

## Contracts (TypeSpec under `contracts/`)

The fields are in [data-model.md](data-model.md). This section lists the models, their files and their versions.

**Changed, in contracts this spec owns**:

| File | Namespace | Change | Version, and migration note |
| --- | --- | --- | --- |
| `contracts/provider/protocol.tsp` | `Provider.Protocol` | `InitializeResult.provider.codeDigest`, optional `Sha256` (FR-029); new scalar `CliCommandName`; `CliRunParams` becomes a model whose `input` has `command` and `args` (FR-052) | `1.1.0` to `1.2.0`, protocol version 1. Migration: none for hosts. A provider may add `codeDigest`. `CliRunParams` narrows an open `input`, which is allowed before the first release (`docs/contract/versioning.md`, "Version bumps"), and no provider implements `cli/run` yet. |
| `contracts/provider/manifest.tsp` | `Provider.Manifest` | new scalar `ProviderName`, the `name` pattern. `cli[].name` references `CliCommandName`. `cli[].access` is optional, default `read` (FR-053, A-15). `environment.files` on the `uv` and `freecad` branches lists `PinnedFile`s, each with `name`, `url` (spec 005's `HttpsUrl`) and `sha256` (FR-071). `environment.lock` on the `uv` branch takes spec 005's lock shape (question Q2). | `1.1.0` (after spec 005's B7) to `1.2.0`. Migration: none. Every `1.1.0` manifest is still valid, and an absent `access` means `read`. |

**New, in this spec**:

1. `contracts/provider/settings.tsp`, namespace `Provider.Settings`, root `ProviderSettings`: `manifests`, `select`, `env_passthrough` and `timeouts` (FR-002, FR-019, FR-042, FR-044). Provisional `0.1.0`, and it stays `0.x` while benchhand is pre-release (ADR-0026, cut 13; the earlier `1.0.0` with the host in Phase 4 is superseded by ADR-0026). **Early deliverable**: spec 009's `benchhand.toml` contract composes it as the `providers` table.
2. `contracts/provider/cli.tsp`, namespace `Provider.Cli`: `ProviderCliArguments`, the input models `ProviderCliReadInput` and `ProviderCliAdminInput`, and the consts `providerCliRead` and `providerCliAdmin`, typed by `Tool.Descriptor.ToolDescriptor`. Each input model carries `x-tool` and `x-tool-payload` (spec 011, research R2). Provisional `0.1.0`, and it stays `0.x` while benchhand is pre-release (ADR-0026, cut 13; the earlier `1.0.0` with the mount in Phase 4 is superseded by ADR-0026). The input contract waits on question Q1.

**Later, with the first policy provider** (no phase): `Provider.Manifest` gains `policy.contribution`, a minor change of its own (FR-072).

**Changes asked of contracts other specs own**: the finding locator for host diagnostics (spec 008, mismatch M3). Nothing else.

**Generated** (never written): the published schemas, the pydantic models, the TypeScript types and validators, the fixtures, the reference pages, and the two tools' entries in spec 011's `registry.json` with their bundled schemas.

**Prose**: `docs/contract/provider-protocol.md` gains the prior work's two amendments (§8, `request-cancelled` means the work has stopped; §9, a receiver drops undefined properties before it validates), the host's reaction to stray progress (§5, A-5), the new manifest fields (§7) and the kit's host-half faults by name (§11).

## Tool descriptors (spec 011)

This spec owns two tools, the two descriptors of the `benchhand <provider> <cmd>` mount. Their values are in [data-model.md, The provider CLI mount](data-model.md#the-provider-cli-mount):

| Name | Access | Class | Mode | Key | Phase | Flag | Payload |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `provider.cli` | `read` | `none` | `sync` | none | 4 | none | `Provider.Protocol.CliRunResult` |
| `provider.cli_admin` | `admin` | `none` | `sync` | none | 4 | none | `Provider.Protocol.CliRunResult` |

The host owns no tool. The provider-backed jobs of FR-047 run under the descriptors of the tools that start them, which their own specs declare (research R15). `env.doctor` and `env.warm`, which present and run the warm-up, are spec 009's (spec 009 FR-054).

## Build order and phases

Each block is one feature bead at the tasks step. A block that needs another spec's contract blocks on that spec's contract feature only, with a stub swap bead (the beads ledger rule).

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Catalogue: `provider-job` settled** | 2 | spec 011 B1, which edits the same entries for FR-067 and FR-068 | none |
| **B2. `ProviderSettings` contract** (early deliverable for spec 009) | 3, first | nothing | none. Spec 009 composes it once it lands. |
| **B3. Protocol and manifest contracts** (early deliverable for items 28, 29, 30 and spec 011's provenance) | 4, first | spec 005 B7 (manifest `1.1.0`, `HttpsUrl` and the lock shape); questions Q1 and Q2 | none |
| **B4. Runtime package** | 4 | B3 | none |
| **B5. Kit, provider half, and the reference provider** | 4 | B4 | none |
| **B6. Host core and the kit's host half** | 4 | B3, B4. Only the swap waits on spec 004's pipes mode (M2). The findings wait on spec 008 B1 and the locator of M3 (related) | `ProviderProcess` starts the supervisor script itself; **swap** to `SupervisedProcess` with pipes when spec 004 adds it. |
| **B7. Residency and the provider report** | 4 | B6 | none. Spec 008's builder **swaps** its empty provider uses for `ProviderUse` (its M10), and spec 011's stamp fills its provider list. |
| **B8. Environments** | 4 | B3, B6; spec 011 B1 or B2 for `digest.py` (related). Only the swap waits on item 28's FreeCAD locator, and the locator protocol is an early task of its own | `FreeCADPython` finds nothing, so `freecad` providers give UNKNOWN; **swap** to item 28's locator. |
| **B9. Discovery and inspection** | 4 | B2, B3, B8; spec 009's `benchhand.toml` reader | `discover()` takes a `ProviderSettings` value; **swap** to spec 009's reader, which merges the user's and the project's file. |
| **B10. Provider-backed jobs** | 4 | B7; spec 004 B8 (`JobWork`) and B5 (`ResultFinaliser`) | none |
| **B11. CLI mount and its descriptors** | 4 | B7, B9; spec 011 B1 (descriptor contract) and B2 (`Chain.call`); spec 009's CLI app and printer; question Q1 | none |
| *Later.* **Policy contribution field** | none yet | the first policy provider's spec | none (FR-072) |

What each block holds:

- **B1**: `docs/architecture/capabilities.yaml` drops `provider-job` from `provider-host`'s open questions and from the list, citing the owner's clarify answer and the lead's decision 004-Q2. A check that spec 011's B1 gave `provider-host` phase 4 and dropped it from `no-phase` (FR-067), and moved `benchhand <provider> <cmd>` to `read` and `admin` (FR-068). `just capabilities` regenerates.
- **B2**: `settings.tsp`, its examples, and `tests/test_provider_contracts.py` for the key pattern of `timeouts`.
- **B3**: the protocol and manifest changes of [Contracts](#contracts-typespec-under-contracts), with examples on every new shape, the prose of `provider-protocol.md`, and the `versioning.md` entries.
- **B4**:
  - the prior work rebased, without `research/rust-echo-provider/` (research R19, R20);
  - `cli/run` typed as B3 defines it;
  - `digest.py` and `Provider(code_roots=...)` (FR-029, research R14);
  - the Windows refusal (research R18);
  - FR-055 and FR-056.
- **B5**:
  - the provider half's cases, generated from the schema's examples (FR-057, FR-059);
  - `examples/echo` as the reference provider (FR-061);
  - the faulty and raw fixtures (US3, SC-011);
  - a `just provider-conformance` recipe that CI runs for every built-in provider (FR-060).
- **B6**:
  - `process.py`, `connection.py`, `calls.py`, `deadlines.py` and `diagnostics.py`;
  - `fake_provider.py`, the kit's host half (FR-058), with `test_provider_host.py` checking each reaction, and `test_provider_lifetime.py` for FR-024 and SC-003;
  - `test_import_boundary.py` (FR-040);
  - FR-001 to FR-025 and FR-065.
- **B7**: `residency.py`, with leases, idle shutdown, the restart rule and `ProviderUse` (FR-026 to FR-028, FR-064, FR-066).
- **B8**:
  - `environments/`: the key, the uv builder with its lock and cross-server flock, prebuilt folders, the pinned files, the warm-up and its state, the system kind, and the FreeCAD seam (FR-030 to FR-039, FR-071);
  - `test_provider_environments.py`, with offline builds (SC-004 to SC-006, SC-014).
- **B9**: `discovery.py` and `inspection.py`: built-in package data, settings, entry points, precedence, the subcommand-name refusal, and an inspection that starts no process (FR-042, FR-043, FR-045, FR-046, SC-009).
- **B10**: `jobs.py`, `ProviderRequestWork`, with progress and cancel (FR-047 to FR-050, SC-010).
- **B11**:
  - `cli.tsp` with the two descriptors;
  - `provider_commands.py`: mounting, the chain call, the outDir in the cache, exit codes, and the access check (FR-051 to FR-054);
  - `test_provider_cli.py`, with the byte-for-byte check of SC-013.

**Phases**:

- **Phase 2**: B1 only, a catalogue edit. No code of this spec merges in Phase 2. Its review gate runs `just capabilities` and the read-only `benchhand record migrate <copy>/hw` dry run on a mktemp copy of a real record.
- **Phase 3**: B2, because spec 009's `benchhand.toml` contract composes it. `env.doctor` reports the provider checks as UNKNOWN with the reason that the host isn't built yet (spec 009's edge case), until B9 lands. Its review gate validates a `benchhand.toml` with a `providers` table against the published schema, beside a mktemp copy of a real record.
- **Phase 4**: B3 to B11. B3 comes first, because items 28, 29 and 30 write their hooks and providers against it, and spec 011's stamp needs `codeDigest`. Its review gate waits on every task of the spec, the swaps and the two earlier gates included.

**Other specs' work that builds on this one**:

- **Phase 4, spec 011**: the provenance step fills `providers` from `ProviderUse`.
- **Phase 4, spec 008**: the envelope builder takes `started` for `warm`.
- **Phase 4, spec 009**: `env.doctor` presents `ProviderHost.inspect()`, and `env.warm` runs the warmer in the foreground.
- **Phase 4, items 28, 29 and 30**: the FreeCAD locator, the kernel hooks and providers, and the resident kernel, each on B6 to B8.
- **Phase 4, the fact cache**: it keys facts by `codeDigest`.

## Spec 011 conformance

The checklist (spec 011's conformance items), item by item:

| # | Item | Result | How |
| --- | --- | --- | --- |
| 1 | Each owned tool is a descriptor with every field | Pass | `provider.cli` and `provider.cli_admin`, with name, title, description, access, class, input and payload contracts, mode, key field, phase, flag and annotations ([data model](data-model.md#the-provider-cli-mount)). |
| 2 | Building, checking and record tools are `none` | Pass | Both descriptors are `none`. The host has no tool. |
| 3 | Read tools change nothing; admin is CLI-only; provider subcommands are `read` or `admin`, one descriptor per access | Pass | `provider.cli` runs only `read` entries, and `provider.cli_admin` only `admin` entries. The tool body checks the entry's declared access (data model). The outDir is in the user cache, and no artifact enters the record (FR-053, SC-013). The admin descriptor is never an MCP tool (spec 011 FR-007). |
| 4 | The result is the envelope; contracts in TypeSpec; shared shapes reused | Pass | The payload is `Provider.Protocol.CliRunResult`, and the input is `Provider.Cli`. Findings are spec 008's `Finding`. No quantity appears. |
| 5 | Descriptions say what and the preconditions | Pass | Both descriptions name the action, what it never changes, and what must hold first. Neither says when to use it. |
| 6 | No validation, stage, audit, provenance, cache or telemetry of its own; no cutting | Pass | FR-070. The host's message validation is the provider protocol's own (FR-009), not argument validation. The access check and the name refusal are tool-specific rules. Long output goes through spec 008's builder. |
| 7 | Stage rules come from spec 001 | Pass | No stage, gate or mode logic anywhere in the host or the mount. |
| 8 | Every input file and provider is reported | Pass | Every call reports its providers through `ProviderUse`, with the name and version of the registered manifest (FR-066, spec 011 FR-066). The tool body reports each settings and manifest file through spec 011's step interface with the sha256 discovery read, and opens each lock through its opener, which reports it as a tool input. These are every settings and manifest file, built-in manifests included under the `package` root, and the lock a call reads to build a missing environment. The host and the builder use the bytes of that handle and never open the path again, and an edited manifest or settings file takes effect only after a restart (2026-12-20). A call that fails before negotiation reports the files read so far (FR-066, spec 011 FR-051 and FR-065; analyze, critique C4). No tool here seals, freezes or releases. |
| 9 | A job's work passes the chain with its tool's descriptor; the key follows spec 004 | Pass | The mount is `sync`. A provider-backed job is started from the body of the tool that owns it, inside the chain, with that tool's key (FR-047, research R15). |
| 10 | A refusal is an envelope; the first actionable finding first; the chain stamps and audits | Pass | A `ProviderFailure` is a value that the tool turns into findings, never an exception to the transport (FR-065). The order is spec 008's builder's. |
| 11 | No audit entry as an input | Pass | The host reads no audit. |
| 12 | Descriptor vocabularies in the catalogue; no writing tool `gate: unspecified` | Pass | B1 checks that spec 011's B1 moved `benchhand <provider> <cmd>` to `read` and `admin`, class `none` (FR-068). |

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 001 at `8d8879c2`;
- 003 at `4b19d4c0`;
- 004 at `d1f45543`;
- 005 at `abc75413`;
- 008 at `b3ad71e7`;
- 009 at `99c500f2`;
- 011 at `418f1f26`.

**Consistent**:

- Spec 011:
  - FR-007 and FR-019 give the mount one descriptor per access and the host phase 4;
  - FR-023 and research R11 start a job from its tool's body;
  - FR-049 and research R10 take the providers and their code digests from this host;
  - its data model's `ToolReport.provider(name, version, code_digest)` matches `ProviderUse`.
- Spec 004, after the lead's 004-Q2 and 004-Q3: `JobWork` (research R18) and `JobKinds` fit B10. The cancel path, TERM then grace then KILL, matches FR-049.
- Spec 005: B7's `HttpsUrl`, `addons` and `lock` are what FR-032 and FR-071 reuse, and its M7 says this spec takes the next minor.
- Spec 008: its `ProviderUse` input for `warm` (data model) is what B7 reports, after 008-M10.
- Spec 009:
  - FR-052 and FR-053 leave running the mount to this spec;
  - FR-054 declares `env.doctor` and `env.warm`;
  - FR-061 and FR-062 own `benchhand.toml` and compose "the provider list and the deadline overrides of spec 010", which is `ProviderSettings`.
- Spec 001: its M13 asks for the manifest field of FR-072, and M10 reports policy contribution files as providers.
- Spec 003: its M12 is applied; `artifact-placement` is the owner's open question (A-9).

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | 004 | Its `JobWork` (research R18) is shaped like `SupervisedProcess`: an identity, `exited()`, `terminate(grace)` and an exit status. A provider request has no process of its own. Several jobs can share one resident provider's identity, and the request can end while the process lives. | If the service judged a running job by its process's liveness, a finished request would look running, and a job on a crashed provider would end two jobs. | Spec 004's B8 says that `exited()` decides "done" during a session, that several jobs may share one identity, and that identity is judged only after a restart. Not blocking: it is how research R15 uses the seam. |
| M2 | 004 | `SupervisedProcess` fixes standard input to `/dev/null` and merges standard error into the output file (`benchhand_core/jobs/process.py:62-64`). A provider needs three pipes. | B6 can't use the class as it is. | Spec 004 adds a pipes mode to `SupervisedProcess`. Until then, B6 starts the supervisor script itself, the swap of the block table. |
| M3 | 008 | Its B1 finding needs exactly one of `path` and `argument` (data model, "Rules beyond the fields"). A host diagnostic such as `provider.timeout`, and a doctor check such as a missing FreeCAD, is about neither a project file nor a tool argument. | Every provider failure finding would fail validation. | Spec 008 lets a finding carry neither when it names its `subject`, here `<provider>` or `<provider>:<kind>/<id>`. Question Q3. It blocks B6's findings, and lands in spec 008's B1, which is Phase 2. |
| M4 | 009 | FR-006 maps every `error` envelope to exit 1. FR-005 and this spec's FR-054 exit 2 for an infrastructure error, such as a provider that can't start. | A provider subcommand that can't start its provider would exit 1. | Spec 009's FR-006 says that an `error` whose first finding is an infrastructure code exits 2, and names this spec's start and transport codes (research R16). |
| M5 | 003, 011 | A-3 puts the environments in a per-user cache. The ledger's 003-M11 names only the user state folder. | Two specs could pick two platform folders. | The helper that names the user state folder names the user cache folder beside it. This spec reads `BENCHHAND_CACHE_DIR` first. Not blocking. |
| M6 | 005 | Question Q2 (a) reuses spec 005's `lock` shape on the `uv` branch. Its data model writes it inline on the `freecad` branch. | A second inline copy of one shape. | Spec 005 declares the lock as a named model, such as `EnvironmentLock`, in B7. Only if Q2 is (a). |
| M7 | 24, not written | The host is synchronous (research R2). FR-012 sends `$/log` to MCP logging only when the client asked. FR-024's clean path needs the server to close the host on end of input and on SIGTERM. | Without these the host can't serve the server, and a clean exit would rely on the supervisor's kill. | **Requirements on spec 24**: wait on `PendingCall` from a worker thread, hand the host the client's logging level, and call `ProviderHost.close()` before it exits. |
| M8 | 28, not written | The `freecad` kind needs a `FreeCADPython` locator (research R10). | `freecad` providers give UNKNOWN until it exists. | **Requirement on item 28**: implement `FreeCADPython.find()`, which returns the interpreter of a supported FreeCAD, with its selection status, or the reason it can't, with the fix. The host downgrades every verdict of an `unlisted` selection, or one with no known status, to UNKNOWN (FR-077, `bhn-dfpt`). |

**Fixes to this spec, for its analyze step** (all applied at analyze, `analyze.md`):

| # | Where | Fix |
| --- | --- | --- |
| S1 | FR-065 | The finding code is `provider.<name>`, not the diagnostic code itself, because of the finding code pattern (research R5). |
| S2 | FR-063 | Except the `cli` kind, whose params and result FR-051 to FR-054 own. `CliRunParams` gains `command` and `args` (B3). |
| S3 | FR-053 | The mount's input contract, after question Q1. |
| S4 | A-10 | Spec 009 owns `benchhand.toml` (its FR-061). This spec defines `ProviderSettings`, which spec 009 composes. |
| S5 | FR-067 | Also settle the open question `provider-job` (B1). |
| S6 | A-11 | The Rust echo provider isn't merged (research R19). |
| S7 | Key entities | Add the provider settings and the provider report (`ProviderUse`). |

## Constitution Check (after design)

| Principle | Result | What the design added |
| --- | --- | --- |
| I | Pass | Two descriptors for the mount, and the admin one is never an MCP tool. The host is a library the server's tools call. |
| II | Pass | Two new contracts and two changed ones, all TypeSpec. `ProviderSettings` is composed by spec 009, not copied. The mount's descriptors are `const`s the compiler checks. |
| III | Pass | The supervisor keeps each provider in its own process group (research R3). Discovery reads third-party manifests without importing their packages (research R13). The import test enforces FR-040 (research R21). |
| IV | Pass | No stage logic. |
| V | Pass | Every UNKNOWN path has a named `provider.*` reason (research R5). A resident provider's second crash marks it unavailable, never silently retried (research R7). |
| VI | Pass | Built-in providers ship a lock, so a deleted environment rebuilds to the same set (research R9, question Q2). A third-party provider without a lock can resolve a newer transitive version after a delete. Its environment key and code digest then change, so the stamp shows it. The outDirs of the mount are in the cache. |
| VII | Not applicable | |
| VIII | Pass | Oracle cases ported, as listed under Testing. |
| IX | Pass | The kit tests the host with real processes. Environment builds are real and offline. No test checks a mock against itself. |
| X | Pass | The environment allowlist passes no proxy or secret (research R17). |
| Constraints | Pass | The read loop dispatches through a table, and requests are one value, for the ruff limits. No Rust and no flag. |

## Questions

The lead settled all three on 2026-11-28 (cross-spec ledger): Q1 as (a), Q2 as (a) with spec 005's named `EnvironmentLock`, and Q3 as (a). The analyze step applied them (FR-053, FR-034, FR-065).

1. **Q1, the mount's input contract (S3).** FR-053 names the `cli/run` params as the mount's input, but `projectRoot` and `outDir` are the host's to choose (FR-013), and the params don't name the provider.
   - (a) The input is `{provider, command, args}`. The host picks `projectRoot` and an outDir in the cache, and sends `cli/run` with `input: {command, args}`.
   - (b) The input is the `cli/run` params as FR-053 says, plus the provider's name. The tool must then check that the caller's outDir lies outside the record.

   **Recommendation: (a).** The caller can't point a provider at the record, and there is nothing to check.
2. **Q2, a lock for `uv` environments (M6).** FR-034 says a deleted environment rebuilds with no change to any result. A resolution from `dependencies` can pick a newer transitive version later.
   - (a) The `uv` branch gains an optional `lock`, spec 005's lock shape. Every built-in provider ships one, generated in CI.
   - (b) No lock. A rebuild resolves again, and the environment key and code digest show any change.
   - (c) Built-in providers ship a lock file beside the manifest by convention, with no manifest field.

   **Recommendation: (a).** It is one optional field, it reuses spec 005's shape, and it makes FR-034 hold for every provider that ships one.
3. **Q3, a finding about no file and no argument (M3).** Spec 008's B1 finding has exactly one of `path` and `argument`.
   - (a) A finding may have neither when it has a `subject`. The host's findings use the provider, or the qualified hook, as their subject.
   - (b) A third locator, `provider`, beside `path` and `argument`.
   - (c) Host failures carry the manifest's path. A built-in manifest has no project path, so this fails for every built-in provider.

   **Recommendation: (a).** It also covers spec 009's doctor checks, such as a missing FreeCAD, with no new field.

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`, which is optional. It was not run. To run it: `/speckit.agent-context.update`.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| Two descriptors for one CLI mount | Spec 011 FR-007 fixes a descriptor's access, and the mount serves `read` and `admin` entries (A-15). | One descriptor per provider entry would make the generated registry depend on the installed providers. |
| B6 starts the supervisor script directly, until spec 004's pipes mode | FR-024 needs the supervisor, and `SupervisedProcess` has no pipes today (M2). | Its own process-group code would be a second implementation of the kill rules that `test_job_process.py` guards. |
