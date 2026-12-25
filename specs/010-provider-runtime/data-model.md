<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Data model: Provider runtime

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that [plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape may be copied from here into code (ADR-0017). The field names below are the planned TypeSpec names.

## Wire entities, which have contracts

### Provider protocol changes

Source: `contracts/provider/protocol.tsp`, namespace `Provider.Protocol`. It is at `1.1.0` on `main`, and goes to `1.2.0`. The protocol version stays 1, because every change is additive or narrows a shape that no released provider uses (`docs/contract/versioning.md`, "Version bumps").

| Change | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `InitializeResult.provider.codeDigest` | the provider's code digest, computed once per process | optional; `Sha256` | FR-029 |
| `InitializeResult.runtime` | the provider's runtime report (`common/runtime`'s `RuntimeReport`), such as FreeCAD's version and each addon's commit, sent once per process (spec 015, FR-033; ruling D2; bead bhn-mol-psm3.12). The protocol goes to `1.4.0` | optional; the host keeps it per process and doesn't verify it | FR-029 |
| new scalar `CliCommandName` | a `cli` entry's name, which the manifest and `cli/run` share | `^[a-z][a-z0-9-]*$`, the manifest's pattern today | FR-051, FR-052 |
| `CliRunParams` becomes a model | `projectRoot` and `outDir` as in `HookParamsBase`, and `input` with `command` and `args` | `input.command` is a `CliCommandName`; `input.args` is a list of strings, possibly empty | FR-052 |

`CliRunResult` stays `HookResultBase`. The new examples give a `cli/run` request for `probe` with no arguments, and an `initialize` reply with a code digest.

### Provider manifest changes

Source: `contracts/provider/manifest.tsp`, namespace `Provider.Manifest`. It is at `1.0.0` on `main`. Spec 005's B7 takes it to `1.1.0` in Phase 2, with the FreeCAD `addons`, the `lock` and the scalar `HttpsUrl`. This spec takes it to `1.2.0` in Phase 4 (spec 005's plan, M7: the second change to land takes the next minor).

| Change | Meaning | Rule | FR |
| --- | --- | --- | --- |
| new scalar `ProviderName` | the manifest's `name`, which the CLI arguments also use | the pattern of `name` today, `^[a-z][a-z0-9-]{1,63}$`; no accepted value changes | FR-051 |
| `cli[].name` | the subcommand's name | now `Provider.Protocol.CliCommandName`; no accepted value changes | FR-051 |
| `cli[].access` | what the subcommand may do | optional `"read"` or `"admin"`; default `"read"` | FR-053, A-15 |
| `environment.files`, on the `uv` and `freecad` branches | the pinned upstream files the provider needs | optional; at least one; each a `PinnedFile` | FR-071 |
| `PinnedFile.name` | the file's name in the environment's `files` folder | `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`; unique within the list | FR-071 |
| `PinnedFile.url` | where the builder downloads it | spec 005's `HttpsUrl` | FR-071, 005-M7 |
| `PinnedFile.sha256` | the digest of exactly the file's bytes | `Provider.Protocol.Sha256` | FR-071, 005-M7 |
| `environment.lock`, on the `uv` branch | a lock of the resolved dependency set | optional; spec 005's named `EnvironmentLock`, `path` and `sha256`, by reference (lead decision 010-Q2, ledger 010-M6); required for a built-in provider (FR-034) | FR-030, FR-034, FR-076 |

The schema can't say that two `PinnedFile` entries have different names. The manifest check does, as a finding that names the manifest (FR-001).

**Later, with the first policy provider** (no phase yet): `policy.contribution`, the path of the provider's contribution file inside its package. It is relative, has no `..` and no leading `/`, and is a minor change of its own (FR-072).

### Provider settings

Source: `contracts/provider/settings.tsp`, namespace `Provider.Settings`, model `ProviderSettings`. It is provisional at `0.4.0` (`0.2.0` adds `select`). `env_passthrough` is a minor bump in the PR that builds FR-002 (#217), `0.4.0` adds the host timers and bounds of research R9 in one minor bump (bead bhn-mol-psm3.7), and `PinnedManifest` read as its path is a patch (spec 009 FR-078). It stays at `0.x` while benchhand is pre-release (ADR-0026, cut 13); the earlier move to `1.0.0` with the host in Phase 4 is superseded by ADR-0026; see cut 13. Spec 009 composes it into `benchhand.toml` as the `providers` table (spec 009 FR-062), as it does spec 011's `AuditSettings`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `manifests` | the providers a user or project adds, by manifest file | optional list; each item a non-empty path, relative to the file that holds it, or a `PinnedManifest`, which is read as its path (spec 009 FR-078) | FR-042, FR-074 |
| `select` | the providers a file narrows to, by manifest name | optional list of unique `ProviderName`s. No key in any file means every authorized provider, and an empty list selects none. A project's value overrides the user's. It only narrows the authorized set and authorizes nothing. A refused item is dropped, and the key still counts as set (spec 009 FR-061) | FR-043, FR-074 |
| `env_passthrough` | environment variable names the host forwards to a provider, beside the fixed default set of non-secret names and the `BENCHHAND_*` variables | optional list of unique names. Other names aren't passed and none is refused. No value is replaced or masked (ADR-0026, cut 9) | FR-002, FR-044 |
| `hook_timeout_s`, `long_hook_timeout_s`, `initialize_timeout_s`, `shutdown_timeout_s`, `stderr_ring_bytes`, `stderr_tail_bytes`, `build_timeout_s`, `build_lock_wait_s`, `download_timeout_s`, `download_max_bytes`, `warm_pool_size`, `build_queue_keys`, `request_queue_length` | the host's timers and bounds | optional integers, each with research R9's default and a minimum of 1, or 65,536 for `stderr_ring_bytes`. Each is an entry of spec 009's limit registry, which holds its ceiling (research R9's table) | FR-004, FR-019, FR-022, FR-075 |
| `timeouts` | deadline overrides in seconds | optional map; each key is `<method>` or `<provider>:<method>`; each value an integer of at least 1 and at most the ceiling of its class entry, `providers.hook_timeout_s` or `providers.long_hook_timeout_s`; a project's value overrides the user's within the ceiling (spec 009 FR-074). *Superseded by ADR-0026: it could once only lower a deadline.* | FR-019 |

The key rule of `timeouts` is a `propertyNames` pattern, written as an `@extension` value (`contracts/main.tsp`, conventions).

A `PinnedManifest` is `{ path, sha256 }`: a path and a SHA-256. It is read as its path, and its SHA-256 is ignored: there is no `provider trust` command, no pin check and no `provider.trust_stale` (spec 009 FR-078; ADR-0026). Spec 009 reports `settings.provider_pin_ignored` once per process. Only an entry in the user's file, or an installed plugin, authorizes a provider.

### The provider CLI mount

Source: `contracts/provider/cli.tsp`, namespace `Provider.Cli`. It is new and provisional at `0.1.0`, and stays at `0.x` while benchhand is pre-release (ADR-0026, cut 13; the earlier move to `1.0.0` with the mount in Phase 4 is superseded by ADR-0026). It holds the mount's input models and its two descriptors, in spec 011's form (spec 011, research R2).

`ProviderCliArguments`, which both input models spread:

| Field | Meaning | Rule |
| --- | --- | --- |
| `provider` | the provider whose entry runs | `Provider.Manifest.ProviderName` |
| `command` | the entry's name | `Provider.Protocol.CliCommandName` |
| `args` | the words after the entry's name | optional list of strings; default empty |

This input contract follows the lead's decision 010-Q1: the caller gives `{provider, command, args}`, and the host chooses `projectRoot` and the output folder (FR-053).

The two descriptors are TypeSpec `const`s typed by `Tool.Descriptor.ToolDescriptor`. Each sits on its input model through `@extension("x-tool", …)`, with `@extension("x-tool-payload", Provider.Protocol.CliRunResult)`.

| Field | `provider.cli` (on `ProviderCliReadInput`) | `provider.cli_admin` (on `ProviderCliAdminInput`) |
| --- | --- | --- |
| `title` | Run a provider's diagnostic subcommand | Run a provider's environment subcommand |
| `description` | Starts the named provider in its environment and runs one of its `read` subcommands through the provider protocol's `cli/run` hook. Changes no record file, sealed output, release or flow state. The provider must be installed, and must declare the subcommand with access `read`. | Starts the named provider in its environment and runs one of its `admin` subcommands through `cli/run`. Changes only that provider's own environment, and no record file, sealed output, release or flow state. Runs only from the command line. The provider must declare the subcommand with access `admin`. |
| `access` | `read` | `admin` |
| `stage_gate_class` | `none` | `none` |
| `execution_mode` | `sync` | `sync` |
| `idempotency_key` | none | none |
| `phase` | 4 | 4 |
| `flag` | none | none |
| `cli_command` | none | `benchhand <provider> <admin-cmd>` |
| `annotations` | `read_only` true, `destructive` false, `idempotent` true, `open_world` false | `read_only` false, `destructive` true, `idempotent` false, `open_world` true |
| input contract | `ProviderCliReadInput` | `ProviderCliAdminInput` |
| payload contract | `Provider.Protocol.CliRunResult` | `Provider.Protocol.CliRunResult` |

The admin entry is open-world because an environment subcommand may fetch packages or pinned files. Review checks that hint, since no check can (spec 011 data model).

The admin descriptor's `cli_command` is the mount's command line for an admin entry, `benchhand <provider> <admin-cmd>` (FR-051). The refusal of `provider.cli_admin` on `mcp` or `debug` names that command, because the tool's name isn't a command (spec 011, FR-064; bead `bhn-mol-rk7c.11`).

The tool body refuses an entry whose declared access differs from the descriptor it runs under, with `provider.cli_access_mismatch`. That is a tool-specific rule beyond schema validation, which spec 011's conformance item 6 allows.

## In-process entities, which are not wire shapes

These are Python types. They cross no process boundary as data, and aren't written to disk, so ADR-0017 doesn't apply. What reaches the wire goes through a contract above, or through spec 011's envelope.

### The host (`benchhand_core.providers`)

| Entity | Holds | Notes |
| --- | --- | --- |
| `ProviderHost` | the discovered providers, their connections, the environment builder and the timer thread | `discover()`, `inspect()`, `lease(name)`, `close()`; one per server session |
| `DiscoveredProvider` | the validated manifest model, its source (`builtin`, `settings` or `entry-point`), the manifest's path and its findings | a provider with an error finding isn't used (FR-001, FR-043) |
| `ProviderInspection` | per provider: source, kinds, hooks, environment state, needs, CLI entries and findings | what `inspect()` returns; starts nothing (FR-045) |
| `ProviderLease` | one provider for one piece of work | `call(method, params) -> PendingCall`, `release()`; a non-resident provider stops when its last lease ends (R7) |
| `PendingCall` | one request in flight | `result()`, `cancel()` and a progress callback |
| `HookOutcome` | the validated result, its coverage and its verified artifacts, or a `ProviderFailure` | never raised to the transport (FR-065) |
| `ProviderFailure` | the diagnostic code, a message, the stderr tail (last 4 KiB), the schema path for a contract violation, and `data.fix` for `external-missing` | the calling tool turns it into a finding with a `provider.*` code (R5) |
| `ProviderUse` | name and version from the registered manifest, code digest or none, runtime report or none, and `started` | one per provider a call used; for spec 011's provenance step and spec 008's builder (FR-066, R8) |
| `ProviderFileRead` | a settings, manifest or lock file the host read: a project path, or a named root (`user-config`, `package`, `provider`) and a path under it, and the sha256 of the bytes discovery validated, or the lock's sha256 | the tool reports each settings and manifest file through spec 011's step interface with the sha256 discovery read, and opens each lock through the step-interface opener, whose bytes the host uses (FR-066); no second read compares the bytes, and an edit takes effect after a restart (ADR-0026, 2026-12-20) |
| `UnauthorizedLocation` | a manifest location that spec 009's loader did not authorize: the location as written, the file that named it, and the reason | read-only. The host reads no manifest there, and starts, builds and installs nothing for it. The inspection lists it with the fix of adding it to the user's `providers.manifests`, and `infra.provider.unauthorized` names it (FR-045, FR-074) |
| selection | the provider names of `providers.select` that spec 009's loader hands discovery beside the locations, or no selection when no file sets the key | discovery applies it after precedence, by the registered manifest's name. An unselected provider is inert, and the inspection lists it with `provider.unselected`. A selection authorizes nothing (FR-043, FR-074; spec 009 FR-061) |
| `ManifestIdentity` | Removed (ADR-0026) | `read_manifest_identity()` served `provider trust`, which is gone |
| `TrustStale` | Removed (ADR-0026) | there are no pins to go stale |
| `Connection` | the process, the negotiated version, hooks, features and limits, the code digest, the runtime report, the requests in flight and their ids | one provider process from `initialize` to `exit` |
| `ProviderProcess` | the supervisor and its three pipes, and the stderr ring, `providers.stderr_ring_bytes` (64 KiB) | signals only its own supervisor (FR-025, R3) |
| `Deadlines` | the timer values for one provider | from `ProviderSettings`, the manifest and protocol §8, in R6's order; the host timers are registry entries (R9) |
| `EnvironmentKey` | the sha256 of the interpreter version, the platform tag, the resolved set with each distribution's name, version, wheel sha256 and source, and each pinned file's name and sha256 | R9; FR-030 |
| `EnvironmentState` | the warm-up state, one of `missing`, `running` with its progress line, `stopped` or `finished`; apart from it, availability (`ready`, `prebuilt`, `unavailable`) and the failure with its filtered output tail | read by the inspection; the four warm-up values are spec 009's (FR-036, ledger 009-M6) |
| `WarmStart` | whether a warm-up start reused one that was running | `env.warm` and `doctor --warm` read it (FR-036) |
| `EnvironmentBuilder` | builds one key under its lock, downloads and checks the pinned files | R9, R11 |
| `EnvironmentWarmer` | the background build of every missing key at start | R12 |
| `FreeCADPython` | a protocol: `find() -> interpreter or reason`; the interpreter carries the selection's `status` (`supported`, `deprecated` or `unlisted`) | the FreeCAD runtime (item 28) implements it; the stub finds nothing (R10); the status is FR-077's |
| `Connection.selection` | the `FreeCADInterpreter` a `freecad` process was started under, kept per process like `codeDigest`; `Connection.environment_kind` says whether the process is a `freecad` one | `start_provider(selection=...)` refuses a `freecad` start without one; `send_hook` downgrades every verdict of an unlisted one to UNKNOWN (FR-077) |
| `HookOutcome.findings` | the host's own `provider.<name>` findings on a call that didn't fail, such as `provider.freecad_unlisted` | the tool reports them; they don't change the job's exit status (FR-065, FR-077) |
| `ProviderRequestWork` | one provider request as spec 004's `JobWork` | R15 |

### The runtime (`benchhand_provider`)

The prior work's modules stay: `framing`, `contract`, `context`, `errors`, `provider`, `cli`, and `conformance` with `cases`, `runner`, `session` and `watch`. Two additions:

| Entity | Holds | Notes |
| --- | --- | --- |
| `code_digest(roots, env_key)` | the digest of R14 | computed once per process, before the `initialize` reply (FR-029) |
| `Provider(code_roots=...)` | the provider's code roots | default: the folder of the package that holds the entry module |
| `Provider.at_exit(fn)` | the functions to run before the process exits, in the order registered; returns `fn`, so it also works as a decorator | runs at `exit`, at end of input and after a framing error, on a thread of its own (FR-022). A function that raises is logged to standard error and the next one runs; the exit status stays the protocol's |
| `AT_EXIT_SECONDS` | `1.0`: how long the at-exit functions have, together | exported from `benchhand_provider`; half the host's 2 s post-`exit` wait. Fixed, not a setting and not in the limit registry. No function starts after `AT_EXIT_SECONDS` less a 0.1 s note time; when they run out of time, one line on standard error says so and the process exits with them still running |

### The conformance kit's host half (`benchhand_provider.conformance.fake_provider`)

`fake_provider` is a script that a test starts as a provider. It takes the fault it commits as an argument: each malformed frame, stray bytes on standard output, a hang on `initialize`, a hang on a hook, an ignored cancel, an exit in the middle of a request, and progress for an unknown id (FR-058). It also takes `--spawn-child`, which starts a child that hangs, for SC-003.

## States

### A connection

```text
spawned ─ initializing ─┬─ refused (version, feature or declaration) ─ stopped
                        ├─ initialize timer (60 s) ─ killed ─ provider-timeout
                        └─ ready ─┬─ shutdown ─ exit ─ exited, or killed after 2 s
                                  ├─ framing error or stray byte ─ killed ─ provider-protocol-violation
                                  ├─ deadline before dispatch ─ failed unsent ─ provider-timeout
                                  ├─ deadline ─ cancel ─ grace (5 s) ─┬─ reply in the grace ─ that reply
                                  │                                 └─ no reply ─ killed ─ provider-timeout
                                  └─ exit it didn't ask for ─ provider-exited
```

A kill for one request's timeout or cancel ends that request with its own outcome, and fails every other request in flight with `provider-exited`. Every other way to `killed` or `provider-exited` fails all the requests in flight with that diagnostic and the filtered stderr tail (FR-003, FR-020, FR-023, FR-073).

### A resident provider in one session

```text
available ─ crash ─ restarted on the next lease ─ crash ─ unavailable (hooks give UNKNOWN)
```

A process-group kill after a timeout or a cancel counts as a crash (R7).

### An environment key

The warm-up state, which spec 009's doctor reads:

```text
missing ─ running ─┬─ finished (available: ready)
                   ├─ finished (failed: provider-environment-failed; hooks give UNKNOWN)
                   └─ stopped (a bound of FR-075 passed, or the server ended; partial files removed)
finished (available: prebuilt, found under BENCHHAND_PREBUILT_ENVS with a matching marker)
```

A partial build left by a killed server is `missing` again on the next start (R9). A ready or prebuilt environment is used only when its marker records the complete key and each pinned file's sha256 matches again (FR-039).

## Validation rules beyond the schemas

| Rule | Where | FR |
| --- | --- | --- |
| The `initialize` reply agrees with the manifest: same kinds, no unlisted hook, same needs | `Connection` | FR-007 |
| Each artifact is a regular file opened beneath `outDir` through no link, with the stated size and sha256, checked while it is copied; the caller gets the copy | `HookOutcome` | FR-014, FR-015 |
| No pinned file name repeats | the manifest check | FR-071 |
| A `cli` entry's name appears once in its manifest | discovery | FR-053 |
| A `cli` entry's access matches the descriptor it runs under | the mount's tool body | FR-053 |
| An `admin` entry doesn't run on an environment the host builds, until bead `bhn-oc3v9` | the mount's tool body | FR-039 |
| A manifest appears once by resolved path, a provider name appears once after precedence, and a tie inside one class refuses every tied provider | discovery | FR-043 |
| A manifest location is authorized by the user's file and its path stays under its root at launch | discovery | FR-074 |
| A location on spec 009's unauthorized list is never read, built or started | discovery | FR-074 |
| A lock path is relative, resolves inside the provider's package and is a regular file, and its bytes match its sha256 | the builder | FR-076 |
| A provider's waiting requests stay within `providers.request_queue_length`, and the pool's queue holds one entry per key, at most `providers.build_queue_keys` keys | the host | FR-075 |
| `maxInFlight` is at most 16 | `Connection` | FR-010 |
| A verdict (pass or fail) from a `freecad` process whose selection status isn't `supported` or `deprecated`, a missing status or selection included, is UNKNOWN with a reason, in the outcome, in its result and in a `cli/run` report's `verdict`, with the finding `provider.freecad_unlisted` | `calls.under_selection` | FR-077 |
