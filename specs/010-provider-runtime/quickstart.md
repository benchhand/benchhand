<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Quickstart: validating the provider runtime

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Data model**: [data-model.md](data-model.md)

Each scenario names its commands and the outcomes to expect, not code. The test files are the ones in [plan.md, Project Structure](plan.md#source-code-repository-root). Every provider here is synthetic.

## Prerequisites

- The tools that `mise.toml` pins: `mise install`.
- The Python workspace: `uv sync --all-packages`.
- The TypeSpec toolchain: `pnpm --dir contracts install --frozen-lockfile`.
- macOS or Linux. On Windows, run the scenarios inside the container.

## 1. The catalogue settles `provider-job` (B1; FR-067, FR-068)

```sh
just capabilities
uv run pytest tests/test_capability_catalogue.py
```

Expected: `provider-host` has phase 4 and lists neither `no-phase` nor `provider-job` among its open questions. `benchhand <provider> <cmd>` has access `read` and `admin`, class `none`. The check passes.

## 2. The contracts compile and generate (B2, B3; FR-029, FR-044, FR-053, FR-071)

```sh
just contracts
just contracts-check
uv run pytest tests/test_provider_contracts.py tests/test_contracts.py
```

Expected:

- `provider/settings.schema.json` and `provider/cli.schema.json` exist, and `provider/protocol.schema.json` and `provider/manifest.schema.json` each carry `x-version` `1.2.0`.
- Every new example validates, and each has at least one invalid mutation in the fixtures.
- A `timeouts` key such as `Kernel/Build` is refused. `kernel/build` and `kernel-build123d:kernel/build` are accepted.
- A manifest from `main` still validates.
- Spec 011's `registry.json` lists `provider.cli` and `provider.cli_admin` with the values of the data model.

## 3. A provider built on the runtime passes the kit (B4, B5; US3; FR-055 to FR-061; SC-001, SC-011, SC-012)

```sh
uv run pytest packages/benchhand-provider/tests
just provider-conformance
```

Expected:

- The reference provider: every case passes or doesn't apply, and the exit status is 0.
- Each faulty fixture fails the case it targets, with exit status 1.
- The raw provider, which doesn't use the runtime, passes the same cases as the reference provider.
- A run with no manifest reports the cases that need one as incomplete, with exit status 2.
- `test_code_digest.py`: over five requests the digest is computed once, and it changes when a file under a code root changes, and not when a file outside the roots changes.

## 4. The host survives every provider fault (B6; US1, US2; FR-001 to FR-025, FR-065; SC-002, SC-012)

```sh
uv run pytest packages/benchhand-core/tests/api/test_provider_host.py
```

Expected, each reaction at its own trigger, with the host still serving the next call (amended 2026-12-20, bhn-92cn8: no allowance on top of the protocol's timers, and a reaction to a detected fault has no timer):

| Fault from `fake_provider` | Reaction |
| --- | --- |
| a malformed frame, or a stray byte on standard output | when the host reads it, the group is killed; pending calls fail with `provider.protocol_violation` |
| a hang on `initialize` | when the timer ends (60 s, shortened in the test), killed; `provider.timeout` |
| a hang on a hook | at the hook's deadline, `$/cancelRequest`, the grace period, the kill; `provider.timeout` |
| an ignored cancel | killed when the grace period ends |
| an exit in the middle of a request | when the host sees the exit, `provider.exited`, with the last 4 KiB of standard error |
| progress for an unknown id | dropped and logged; the request goes on |
| an unlisted hook in the `initialize` reply | the provider isn't used; `provider.declaration_mismatch` |
| a listed artifact with the wrong size or digest | `provider.output_invalid` |
| a reply that breaks the schema | a failure with the schema path; no value coerced |

A hook that no provider declares gives UNKNOWN with `provider.hook_missing`. None of these reaches the transport as an exception.

## 5. Nothing outlives the server (B6; US2 scenario 5; FR-024; SC-003)

```sh
uv run pytest packages/benchhand-core/tests/api/test_provider_lifetime.py
uv run pytest packages/benchhand-core/tests/test_import_boundary.py
```

Expected:

- A server process with a hung provider that started a child is killed with SIGKILL. Once the supervisor's grace period and KILL have run, no process of that provider's group runs, in one run (amended 2026-12-20, bhn-92cn8: it was "10 s later"; amended 2026-12-20, `bhn-4ryy0`: one run, not 20).
- The same holds for a kill in the middle of a request.
- The import test passes. It fails if a test module adds `import cadquery` to a core module.

## 6. Resident providers start once and restart once (B7; US5; FR-026 to FR-029, FR-066; SC-007)

```sh
uv run pytest packages/benchhand-core/tests/api/test_provider_residency.py
```

Expected:

- Five calls to a resident provider start one process.
- After a kill, the next call restarts it. After a second kill, its hooks give UNKNOWN with `provider.unavailable`.
- A non-resident provider gets `shutdown` and `exit` when its last lease ends, and a child it left is killed with its group.
- Each call's `ProviderUse` names the provider, its version and its code digest, and `started` is true only on the call that started the process.

## 7. Environments are isolated, shared and warmed in parallel (B8; US4; FR-030 to FR-039, FR-071; SC-004 to SC-006, SC-014)

```sh
uv run pytest packages/benchhand-core/tests/api/test_provider_environments.py
```

The test builds wheels of synthetic packages into a temporary folder, and runs every build with `--offline` and `--find-links` to it. Expected:

- Two providers that pin different versions of one synthetic package each report their own version, from two environments.
- A third provider with the first one's resolved set adds no build.
- A fourth provider with the first one's versions but a different wheel hash gets its own key and its own environment.
- A cold start with two missing keys returns before the builds end, and the builds are in flight at once (SC-006, amended 2026-12-20: shown with a gated builder, not a duration).
- A build that fails gives `infra.provider.environment_failed` with the build output. That provider's hooks give UNKNOWN, and the others answer.
- A deleted environment is rebuilt on the next lease, with the same key and the same result.
- A pinned file served with the wrong bytes, from a local HTTPS server whose test certificate the builder is told to trust, fails the build, and the file isn't kept.
- Two builders in two processes for one key run one build.

## 8. Discovery and inspection start nothing (B9; US7; FR-042 to FR-046; SC-009)

```sh
uv run pytest packages/benchhand-core/tests/api/test_provider_discovery.py
```

Expected:

- A provider listed in `ProviderSettings.manifests` is found beside a built-in one.
- An invalid manifest is reported with its path and the schema path, and isn't used.
- Two providers with one name: the built-in one is used, and a `provider.name_collision` finding names both sources.
- Two `cli` entries with one name in a manifest are both refused with `provider.cli_name_taken`, and the provider's other entries stay. A provider named like a core command, such as `doctor`, is spec 009's rule: it isn't mounted, and doctor shows the finding.
- A manifest location that only the project's `benchhand.toml` names is listed with its reason and the fix of adding it to the user's `providers.manifests`, and nothing is installed, built or started for it.
- A `PinnedManifest` entry in the user's file is read as its path. Its sha256 is ignored, a later change to the manifest doesn't refuse it, and `settings.provider_pin_ignored` appears once per process (spec 009 FR-078).
- The inspection of every provider starts zero processes, counted by the test.

## 9. A long call runs as a job (B10; US6; FR-047 to FR-050; SC-010)

```sh
uv run pytest packages/benchhand-core/tests/api/test_provider_jobs.py
```

Expected:

- A slow call started as a job returns a handle. Its status shows the provider's progress fraction and message.
- Cancelling it sends `$/cancelRequest`. A provider that honours the cancel ends the request with its reply, and one that ignores it is killed when the grace period ends. Either way the job ends `cancelled`, once the answer is written and the work is reaped (amended 2026-12-20, bhn-92cn8: it was "within the grace period plus 1 s"; the grace period times the reply and the kill, not the job's status).
- A job on a resident provider starts no process, and the provider is still up afterwards.
- Dropping the starting call leaves the request running.

## 10. A provider subcommand diagnoses and writes nothing (B11; US8; FR-051 to FR-054; SC-013)

```sh
uv run pytest packages/benchhand/tests/api/test_provider_cli.py
```

Expected:

- `benchhand --help` lists `<provider> probe` with its summary.
- `benchhand <provider> probe` runs `cli/run` through the chain, prints the envelope and exits 0 on a pass, and 1 on a fail or UNKNOWN.
- With the provider's command missing, it exits 2 and prints `infra.provider.spawn_failed` and the end of the log.
- After the run, the hashes of every file under the project's record, sealed output, releases and flow state are the same as before.
- An `admin` entry runs only under `provider.cli_admin`, and has no MCP tool in the registry.

## 11. The Phase 4 review gate: a copy of a real record

With the built-in providers of Phase 4 installed, on a copy of a real project record:

```sh
benchhand doctor --json            # each provider's manifest, environment state and needs; starts no provider
benchhand doctor --warm            # builds the missing environments in parallel
benchhand <provider> probe         # one built-in provider's diagnostic
```

Record the commands and their output in `docs/phases/phase-4.md`: the warm-up times, the probe's envelope, and an unchanged hash of the record before and after.

## 12. Everything together

```sh
just check
```

Expected: exit 0.
