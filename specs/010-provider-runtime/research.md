<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Research: Provider runtime

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

Each entry states what was decided, why, and what else was weighed. The plan has no open "needs clarification" item. Three choices wait on the owner or the lead, and the plan says which (plan, Questions).

## R1. Where the code goes

- **Decision**:
  - The provider side, the runtime and both halves of the conformance kit go in `packages/benchhand-provider` (`benchhand_provider`), as the catalogue's `provider-runtime` capability and the package's own description say (`packages/benchhand-provider/pyproject.toml:6`).
  - The host goes in `packages/benchhand-core`, in a new subpackage `benchhand_core.providers`. The core already depends on `benchhand-provider` and describes itself as holding the provider host (`packages/benchhand-core/pyproject.toml:6-8`).
  - The CLI mount goes in `packages/benchhand`, in `benchhand.provider_commands`, which spec 009's CLI app adds to its command tree.
- **Rationale**: no new package. The host and the runtime share the framing and message validation, and the core already depends on the runtime package, so the host imports those modules from it. The runtime package is benchhand's own code and not a provider's, so FR-040 still holds (R21).
- **Alternatives**: a separate `benchhand-provider-host` package. It adds a wheel and a release step for code that only the core uses.

## R2. Threads in the host, not asyncio

- **Decision**: the host is synchronous and uses threads. Each connection has a reader thread for standard output, a drain thread for standard error, and a writer lock. One timer thread per host fires deadlines. A hook call returns a `PendingCall`, which has a blocking `result()`, `cancel()` and a progress callback. Spec 24's async server waits on it from a worker thread.
- **Rationale**:
  - The prior work's runtime is thread-based (`benchhand_provider/provider.py`, on the prior branch), and the host mirrors it.
  - The job service is synchronous (`benchhand_core/jobs/service.py`), and so is the CLI mount.
  - The core has no event loop today, and one would be needed for asyncio subprocess pipes.
- **Alternatives**: an asyncio host. The CLI and the job service would each need an event loop for it, and it gives spec 24 nothing that a worker thread doesn't.

## R3. Starting a provider so that it can't outlive the server

- **Decision**:
  - The host starts each provider under the job service's supervisor script (`benchhand_core/jobs/supervisor.py`), with three pipes: standard input, standard output and standard error.
  - The supervisor puts the provider in a process group of its own, held by an anchor. It kills the group when the provider ends, when the server ends however abruptly, or when it is asked to stop. When the supervisor itself is killed outright, the anchor kills the group.
  - The host signals only that supervisor, which it started and still holds (FR-025). It never signals a recorded pid.
  - The supervisor's start report tells `provider-spawn-failed` from a provider that started (FR-033).
- **Rationale**: FR-024 needs the group to die when the server is killed outright, with a provider that doesn't read its input. The supervisor already does that, and `test_job_process.py` covers it. The prototype's oracle cases are the same behaviour (plan, Testing).
- **What has to change**: `SupervisedProcess` fixes standard input to `/dev/null` and merges standard error into its output file (`benchhand_core/jobs/process.py:65-67`). Spec 004 adds a pipes mode to it (plan, mismatch M2). Until then, B6's `ProviderProcess` starts the supervisor script itself, with the same arguments, and swaps to the pipes mode when it lands.
- **Alternatives**:
  - `start_new_session=True` alone. A SIGKILL of the server then leaves the group running.
  - `PR_SET_PDEATHSIG`. It exists only on Linux.

## R4. One framing and one validator for both sides

- **Decision**: the host uses the runtime package's framing (`benchhand_provider.framing`) and its contract module (`benchhand_provider.contract`). The contract module strips the properties the schema doesn't define, then validates with `benchhand_contracts.violations()`. A violation becomes a typed failure that carries the schema path (FR-009).
- **Rationale**: one implementation of protocol §1 and §9, tested once, and the kit's host half then checks the same code from the other side.
- **Alternatives**: a host copy of the framing code. It would be two readers of one protocol, and they could drift apart.

## R5. Finding codes for host diagnostics

- **Decision**: a host diagnostic keeps its protocol §10 name, such as `provider-timeout`, as its diagnostic code. The envelope finding that the calling tool makes from it drops the `provider-` prefix and reads `-` as `_`. A start or transport failure is under `infra.`, so spec 009's exit table gives it 2 (analyze, critique C3; lead decision 009-Q2):
  - `infra.provider.timeout`, `infra.provider.exited`, `infra.provider.protocol_violation`, `infra.provider.output_invalid`, `infra.provider.spawn_failed`, `infra.provider.declaration_mismatch` and `infra.provider.environment_failed`;
  - the refusals at load: `infra.provider.manifest_invalid`, `infra.provider.manifest_changed` (removed, see the note below), `infra.provider.version_unsupported`, `infra.provider.feature_missing`, `infra.provider.platform_unsupported` and `infra.provider.unauthorized`.
    - Note on `infra.provider.manifest_changed`: ADR-0026 removed it, because no second read compares manifest bytes. Since the owner's decision of 2026-12-20, the server keeps what discovery found at its start. An edited, created or removed manifest or settings file takes effect only after a restart. The presence and link re-checks are gone too.
  - for a provider's own errors, `provider.` plus its `data.code`, such as `provider.external_missing` and `provider.input_unsupported`;
  - the host's other UNKNOWN reasons and refusals: `provider.hook_missing`, `provider.unavailable`, `provider.name_collision`, `provider.cli_name_taken`, `provider.cli_access_mismatch` and `provider.cli_admin_shared_env`.

  The codes are constants in `benchhand_core.providers.diagnostics`, which is how spec 011 keeps its chain codes (spec 011, research R7).
- **Rationale**: `Finding.code` must match `^[a-z][a-z0-9]*(\.[a-z0-9_]+)+$` (`contracts/common/finding.tsp:18`), and `provider-timeout` doesn't. FR-065's "the diagnostic code as the finding's code" can't hold as written. Analyze rewords it (plan, fix S1).
- **Alternatives**: widening the finding code pattern. That is spec 008's contract, and a hyphen in one segment would be the only one in the catalogue.

## R6. Timers and where a deadline comes from

- **Decision**:
  - All timers use the monotonic clock. A hook's deadline comes from the first of these that names it:
    1. the user's `benchhand.toml`, as `<provider>:<method>`;
    2. the user's `benchhand.toml`, as `<method>`;
    3. the manifest's `timeouts`;
    4. the class default: `providers.long_hook_timeout_s` for `solver/solve`, `collision/sweep` and `cad-app/*`,
       and `providers.hook_timeout_s` for every other hook (R9).
  - The project's `benchhand.toml`, by the same two key forms, follows plain precedence for that deadline (spec 009 FR-074; ADR-0026). Every value, from any
    source, must be within its class entry's ceiling, or it is refused with `settings.limit_out_of_range`.
  - The cancel grace (5 s) and the wait after `exit` (2 s) are the protocol's (§2, §8) and can't be configured.
    The `shutdown` reply timer is a registry entry (R9).
  - The deadline starts once the provider's environment is ready, before the wait for a `maxInFlight` slot. The slot wait counts against the deadline (edge case), and the environment wait doesn't (FR-037, A-8). A deadline that passes before dispatch fails the request unsent. A reply during the cancel grace ends the request with that reply. A kill fails the other requests in flight with `provider-exited` (analyze, critique C2; FR-019, FR-020, FR-023).
- **Rationale**: FR-019. A project's file is data from a clone, so it may shorten a deadline and never lengthen
  one (ADR-0024, decision 5). `ProviderSettings` carries the overrides (data model).
- **Alternatives**: one global override. A project that needs a longer `solver/solve` would then lengthen every hook.

## R7. Residency, leases and the restart rule

- **Decision**:
  - A caller takes a `ProviderLease` for the work that needs a provider, makes its calls, and releases it.
  - A provider that isn't resident starts with the first lease. It is shut down through `shutdown` and `exit` once no lease is held and no request is in flight (FR-026, A-6).
  - A resident provider starts with its first lease and stays up until the host closes.
  - The host counts crashes of each resident provider process: an exit that it didn't ask for. The first crash fails the pending requests with `provider-exited`, and the next lease starts the provider again. The second marks it unavailable for the session, and its hooks give UNKNOWN with `provider.unavailable` (FR-027).
  - A process-group kill that a timeout or a cancel causes counts as a crash of a resident provider. Children that a provider starts are inside its group, and don't count (FR-028).
- **Rationale**: "the work that needed it has ended" needs a scope that is wider than one request. A tool that builds ten parts holds one lease, and so does a job.
- **Alternatives**: an idle timer. It keeps processes alive that nothing will use, and its length is a guess.

## R8. The host's report for each call

- **Decision**: each call returns, beside its outcome, a `ProviderUse` for every provider it used: name, version, code digest when the provider reports one, and `started`, which is true when the provider process started for this call. The calling tool passes name, version and digest to spec 011's `CallState.report.provider(...)` (spec 011, research R10), and `started` to spec 008's envelope builder as its `ProviderUse` input (spec 008 data model, `ProviderUse`).
- **Rationale**: FR-066, and the lead's item 008-M10. A host-reported UNKNOWN for a hook that no provider declares reports no provider.
- **Alternatives**: having the host call the provenance step itself. FR-070 forbids it.

## R9. The uv environment and its key

- **Decision**:
  - **Resolution.** The builder resolves a manifest's `requires-python` and `dependencies` with `uv pip compile --generate-hashes` into a resolved set: one exact pin per line, sorted, each with the sha256 of its wheel and its source, the configured index or a manifest source. It finds the interpreter with `uv python find`. When none is installed, a build and the warmer's build job run `uv python install --no-bin <spec>` once, under a lock and the build's limits and with uv's own download settings, then find again. The find, the install and the second find share one deadline, and only the lock wait is left out of it. A preflight installs nothing and fails naming `uv python install <spec>`, as does an install that fails or is stopped (bhn-w4kce).
  - **The key** is the sha256 of the RFC 8785 JSON of the interpreter's exact version, the platform tag, the resolved set and each pinned file's name and sha256. The resolved set holds each distribution's name, version, wheel sha256 and source. Two providers whose keys are equal get one environment (FR-030, SC-005). Sets that conflict, pinned files that differ, or equal versions with a different wheel hash get two (FR-031; analyze, security review S4).
  - **A shipped lock.** A manifest may name a lock of the resolved set, which the builder uses in place of a resolution (question Q2). Every built-in provider ships one, generated in CI and kept current by the drift check. Without a lock, the builder resolves once and keeps the resolved set in the cache under the sha256 of the declared dependencies.
  - **The build.** `uv venv` and `uv pip sync` build the environment into `<cache>/envs/<key>.partial-<random>`. The finished folder is renamed to `<cache>/envs/<key>`. A marker file written last records the key.
  - **One build per key across servers.** The builder holds `fcntl.flock` on `<cache>/envs/<key>.lock` while it builds. A second caller, in the same server or another, waits for the lock and then finds the finished folder (FR-038). On the next build, a partial folder whose lock is free is removed (edge case: the server killed mid-build).
  - **Prebuilt environments.** The builder looks for `<key>` first under `BENCHHAND_PREBUILT_ENVS`, which the container image sets to a read-only folder. It uses that folder, or a ready one in the cache, only when its marker records the complete key and each pinned file's sha256 matches again before launch. A shared or prebuilt environment takes no `admin` subcommand (FR-039).
  - **Bounds.** One build, the lock wait and each download have a time limit, a download has a byte cap, and the warm-up pool has a size. The queue in front of the pool holds one entry per key, at most 16 distinct keys across all providers, and each provider's queue of waiting requests has a length; a request past either bound gets `provider-busy`. The starting values are estimates, the defaults of the registry entries below, measured at the Phase 4 gate. A build has 15 minutes, and the lock wait 15 minutes. A download has 10 minutes and 2 GiB. The pool holds 4 builds, its queue 16 keys, and each provider's queue 64 requests (FR-075).
  - **The registry** (ADR-0024; owner, 2026-11-29). Each bound above and each host timer, apart from the cancel grace and the wait after `exit` (R6), is an entry of spec 009's limit registry, a field of the `providers` table (`ProviderSettings`, FR-044). Precedence is plain within each ceiling (009 FR-074). Superseded by ADR-0026; see 009 FR-074: a project's file could once lower each one and raise none, and the "Project may raise" column below, all "no", is history. No default changes. The ceiling is 16 times the default (ADR-0024, decision 7), except that the stderr tail can't pass the ring:

    | Name | Default | Ceiling | Project may raise | FR |
    | --- | --- | --- | --- | --- |
    | `providers.initialize_timeout_s` | 60 | 960 | no | FR-019, protocol §8 |
    | `providers.hook_timeout_s` | 300 | 4,800 | no | FR-019, protocol §8 |
    | `providers.long_hook_timeout_s` | 3,600, for `solver/solve`, `collision/sweep` and `cad-app/*` | 57,600 | no | FR-019, protocol §8 |
    | `providers.shutdown_timeout_s` | 5 | 80 | no | FR-022 |
    | `providers.stderr_ring_bytes` | 65,536 (64 KiB); minimum 65,536 | 1,048,576 (1 MiB) | no | FR-004 |
    | `providers.stderr_tail_bytes` | 4,096 (4 KiB) | 65,536, the ring's minimum | no | FR-004, FR-073 |
    | `providers.build_timeout_s` | 900 (15 minutes) | 14,400 | no | FR-075 |
    | `providers.build_lock_wait_s` | 900 (15 minutes) | 14,400 | no | FR-038, FR-075 |
    | `providers.download_timeout_s` | 600 (10 minutes) | 9,600 | no | FR-075 |
    | `providers.download_max_bytes` | 2 GiB | 32 GiB | no | FR-075 |
    | `providers.warm_pool_size` | 4 | 64 | no | FR-036, FR-075 |
    | `providers.build_queue_keys` | 16 | 256 | no | FR-075 |
    | `providers.request_queue_length` | 64 | 1,024 | no | FR-075 |

    A method's own deadline in the manifest's or the settings' `timeouts` (FR-019) is bounded by its class entry's ceiling, and a project's value overrides the user's within that ceiling (009 FR-074; superseded by ADR-0026: it could once only lower it) (R6). The protocol's framing limits, its 1 MiB before `initialize`, its `maxInFlight` cap of 16, its 5 s cancel grace and its 2 s wait after `exit` (protocol §1, §2, §8) are fixed, because both ends must agree on them.
  - **The cache root** is `BENCHHAND_CACHE_DIR`, or else the platform's user cache folder. It is per user and outside every project (A-3, FR-034). Nothing lists or deletes environments, and deleting one costs a rebuild.
- **Rationale**: FR-030 to FR-039. A lock makes a rebuild after a delete give the same set, which is what FR-034 needs. Without one, a newer transitive version could be resolved.
- **Alternatives**:
  - Keying by the declared dependencies. Two providers that declare the same set in different words would then build twice.
  - `--exclude-newer` with a fixed date per provider version. The manifest has no date to take it from.

## R10. The FreeCAD and system kinds

- **Decision**:
  - `freecad`: the host asks a `FreeCADPython` locator for the interpreter of a supported FreeCAD. It runs the manifest's command with that interpreter, and sets `FREECADCMD` for the provider. The locator, the version gate and the managed install are the FreeCAD runtime's (item 28). Until it lands, the stub locator answers "not found", so the provider's hooks give UNKNOWN with the external need named (`external-missing`'s host-side reason). The locator also hands on the selection's status (`supported`, `deprecated` or `unlisted`), which the host keeps per process and applies by turning every verdict of an unlisted one, or one with a missing or unknown status, into UNKNOWN (FR-077, `bhn-dfpt`). Spec 005's addons and lock are installed by spec 015's `freecad` environment build under this spec's builder policy (FR-032, FR-076; 2026-12-03: amended per spec 015 clarify Q1, owner sign-off).
  - `system`: the host runs the command as found on `PATH`, and builds nothing (FR-033). The supervisor's start report gives `provider-spawn-failed`, and the diagnostic names the command.
- **Rationale**: FR-032 keeps FreeCAD's inside out of this spec. The locator is the one seam.
- **Alternatives**: finding FreeCAD in the host. It would duplicate item 28.

## R11. Pinned upstream files

- **Decision**: a `uv` or `freecad` environment may list `files`, each with a `name`, a `url` (spec 005's `HttpsUrl`) and a `sha256`. The builder downloads each file into `<env>/files/<name>` with the standard library's HTTPS client. It streams the bytes through sha256, and keeps the file only when the digest matches. A mismatch or a failed download fails the build with `provider-environment-failed`, and the partial file is deleted (FR-071, SC-014). The host passes the folder to the provider as `BENCHHAND_PROVIDER_FILES`. A `system` provider has no environment, so it can't list files.
- **Rationale**: RULE-44 and CAD-libraries D-17: the provider's environment holds the GPL file, and benchhand never rehosts it. Keeping the list inside `environment` follows spec 005's `addons`, and keeps FR-033's "builds no environment" true.
- **Alternatives**: a top-level `files` list. A `system` provider would then need a files-only environment, against FR-033.

## R12. Warm-up and its state

- **Decision**: when the server starts, the host's `EnvironmentWarmer` finds the missing environment keys of the discovered, authorized providers and builds them on a bounded thread pool, one build per key. It returns at once (FR-036). Each key's warm-up state is `missing`, `running` (with the build tool's last output line, filtered, as progress), `stopped` or `finished`, spec 009's four values. Availability (`ready`, `prebuilt` or `unavailable`) and the failure with its filtered output tail are reported apart. A warm-up start reports whether it reused a running one. The inspection of R13 reads it, and spec 009's `env.doctor` and `env.warm` present it. A lease on a provider whose build is running waits for that build (FR-037).
- **Rationale**: IR-209 and SC-006: the builds overlap, so a cold start costs about the slowest build.
- **Alternatives**: building on first use only. The first tool call would then wait minutes.

## R13. Discovery and precedence

- **Decision**:
  - **Built-in providers**: their manifests ship as package data of `benchhand_core.providers.builtin`. The provider code itself is installed into its environment from the manifest's `dependencies`.
  - **Providers listed in `benchhand.toml`**: `ProviderSettings.manifests`, paths to manifest files, relative to the file that lists them.
  - **Providers that installed packages register**: the entry-point group `benchhand.providers`. The host finds the entry point's distribution with `importlib.metadata` and reads `benchhand-provider.toml` from the distribution's installed files (`Distribution.locate_file`). It imports nothing, so a dotted entry point can't import its parent package, which `importlib.util.find_spec` would. The host never loads the entry point (FR-040, FR-042).
  - **Collisions**: the same manifest listed through two paths is one provider: discovery drops the repeat by resolved path first (FR-043). Then the built-in provider wins, then `benchhand.toml`, then an entry point. Every other provider of that name is refused with `provider.name_collision`, which names both sources. A tie inside the winning class refuses every tied provider, and the finding names each source (FR-043, A-7).
  - **Authority**: built-in and package-registered providers are authorized. A listed manifest location is authorized only when the user's file names it, which spec 009's loader decides. At launch, discovery checks each location as written, with its `..` parts collapsed, and refuses one that ends outside its root. A link is then followed, even out of the root (FR-074; spec 009 FR-061).
  - **The unauthorized list**: spec 009's loader also hands over, read-only, each location it did not authorize and its reason, as `UnauthorizedLocation` values. Discovery reads no manifest at those locations and gives them no authority. The inspection lists them, and a hook that no authorized provider serves gives UNKNOWN with `infra.provider.unauthorized`, naming each listed location, with the fix of adding the location to the user's `providers.manifests` (FR-074).
  - **The manifest identity read** (Removed by ADR-0026, with `provider trust`) (owner, 2026-11-29): `read_manifest_identity(location, root)` serves spec 009's `provider trust`. It resolves the location under its root as launch does, refusing `..` or a link out. It opens the manifest once, as a regular file with no link followed, validates it against the manifest contract, and returns a `ManifestIdentity`: the location, the `name` and the SHA-256 of the bytes read. It opens no other file, imports nothing, resolves nothing and starts nothing (FR-074).
  - **The pin check** (Removed by ADR-0026: a pinned entry is read as its path, and its sha256 is ignored) (lead review rulings, 2026-11-29): an authorized location from the user's file may carry a `PinnedManifest` SHA-256. Discovery already hashes the bytes it validates (`ProviderFileRead`), so at launch and in `inspect()` it compares that digest with the pin. A mismatch gives a `TrustStale` entry and `provider.trust_stale`, and the provider isn't started. The fix is `benchhand provider trust <location>`, which shows the new identity and replaces the pin after the user confirms. The environment key's wheel hashes cover the code a manifest pins by wheel (R9). A local source tree edited after trust isn't covered, which FR-045 names as the limit of the single-user trust model.
  - **`cli` entry names** repeated within one manifest are refused with `provider.cli_name_taken`. The provider's other entries stay (FR-053). A provider named like a core command is spec 009's rule.
  - **Inspection**: `ProviderHost.inspect()` reads and validates every manifest and reports each provider's source, kinds, hooks, environment state, external needs and CLI entries, each unauthorized location with its reason, and the findings. It starts no process (FR-045, SC-009).
- **Rationale**: ADR-0006 asks for addable providers. Reading a file by package location keeps third-party code out of the host's process.
- **Alternatives**: `ep.load()`. It imports the provider's package into the server.

## R14. The code digest

- **Decision**: the runtime computes the digest once, when the provider process starts and before it answers `initialize` (FR-029). It is the sha256 over a sorted list with one entry per file: the file's path relative to its code root, then the sha256 of its bytes. The list covers every regular file under the provider's code roots, leaving out `__pycache__` and `*.pyc`, and then the environment key that the host passes in `BENCHHAND_ENV_KEY`.
  - A provider names its code roots when it builds its `Provider`. The default is the folder of the package that holds the provider's entry module.
  - The digest is sent as `InitializeResult.provider.codeDigest` (data model). The host keeps it for the life of that process.
  - The byte encoding (pinned by the known-answer tests in `test_code_digest.py`): one sha256 over, for each file sorted by the bytes of its relative path (`/` as separator) and then by its root's ordinal, the ordinal (decimal, over the distinct roots from 0), a NUL byte, the path, a NUL byte, the file's lowercase hex sha256 and a line feed; then the trailer `env-key`, a NUL byte and the environment key in UTF-8. No `BENCHHAND_ENV_KEY` counts as the empty key; a key with NUL is refused. The ordinal makes moving a file between roots change the digest. A root named twice counts once.
  - A symbolic link to a regular file inside its root is listed under the link's path with its target's bytes. `__pycache__` folders are left out, and so are sockets and pipes.
  - **No digest** (fix round 1): `codeDigest` is optional in the contract, and a consumer never treats an absent digest as a match. The digest fails closed, and `initialize` omits it, in these cases:
    - a root can't be scanned: it is missing, is inside a zip archive, loops, or holds a folder that can't be searched;
    - a link dangles, leaves its root, or leads to a folder or to something that isn't a regular file;
    - a file can't be read;
    - a `*.pyc` file sits outside `__pycache__`, so it is a sourceless module.
- **Rationale**: IR-206 and edit-loop gain 1: the digest is paid once per process, and a test counts the computations (SC-007). The environment key is part of the digest because a result depends on the pinned libraries as well as the provider's own files. The prototype's oracle `reference/skills/cad-record/tests/test_store.py:90` (digests name explicit files) becomes "the digest covers the listed roots only".
- **Alternatives**: the host hashing the provider's files. The host doesn't know where a third-party provider's code lives inside its environment.

## R15. Provider-backed jobs over `JobWork`

- **Decision**: `ProviderRequestWork` implements spec 004's `JobWork` (spec 004 research R18, lead decision 004-Q2):
  - `identity` is the provider supervisor's process identity. Several jobs may share it when a resident provider serves them.
  - `exited()` is true when the request has its answer, or has failed.
  - `terminate(grace)` sends `$/cancelRequest`, waits the grace period, and then kills the provider's group. When the kill ends a resident provider, its other requests fail with `provider-exited` (FR-049).
  - The exit status maps to the job's outcome. A result is `succeeded`, a provider error or a host diagnostic is `failed`, and `request-cancelled` or a kill after a cancel is `cancelled`.

  Each `$/progress` for the request goes to `JobService.report_progress` (FR-048). The job's launcher takes the lease when spec 004's service launches the work, after the row is confirmed, and the work releases it once, when the request ends. A start that never launches takes none: a replay, a refused kind, a start whose confirmation was dropped, or one the service's close overtook. A dropped call or a gone client doesn't end the request (FR-050). The job's `ResultFinaliser` is the calling tool's, and turns the hook result into the envelope (spec 004 data model).
- **Rationale**: one job lifecycle, one cancel path and one identity rule, as the lead decided.
- **Alternatives**: a job kind whose command starts its own provider. FR-047 rules it out, and a resident provider couldn't serve the job.

## R16. The CLI mount

- **Decision**:
  - At start, the CLI reads the inspection of R13 and mounts each accepted `cli` entry as `benchhand <provider> <name>`, with its summary as the help text (FR-051).
  - Running an entry builds the arguments `{provider, command, args}` and calls `Chain.call` (spec 011) with the descriptor for the entry's access: `provider.cli` for `read`, `provider.cli_admin` for `admin` (A-15).
  - The tool body takes a lease, makes a fresh `outDir` under the user cache folder (`<cache>/cli/<random>`), and calls `cli/run` with `input: {command, args}`. It accepts no artifact into the record (FR-053).
  - The CLI prints the envelope with spec 009's printer, and the exit status comes from spec 009's table (its FR-006). A start or transport failure gives `error` with an `infra.provider.*` finding first, so it exits 2 (R5). A fail, and an UNKNOWN that isn't an infrastructure failure, exit 1 (FR-054; mismatch M4; analyze, critique C3).
- **Rationale**: FR-051 to FR-054. The input contract is the user's arguments, not the `cli/run` params, because `projectRoot` and `outDir` are the host's to choose (FR-013, FR-053, lead decision 010-Q1).
- **Alternatives**: one descriptor per provider entry. The registry would then change with the installed providers, which spec 011's generated registry can't do.

## R17. The provider's environment variables

*Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md). FR-002 now passes a fixed default set of names, `providers.env_passthrough` and `BENCHHAND_*`, with no refusal and no value replacement. The text below stays as history.*

- **Current decision** (FR-002): inherited variables are the default set `PATH`, `HOME`, `USER`, `LANG`, `LC_*`, `TZ`, `TMPDIR`, `TERM`, `DISPLAY`, `WAYLAND_DISPLAY`, `XDG_*`, `SSL_CERT_FILE` and `SSL_CERT_DIR`, the names in `providers.env_passthrough` and `BENCHHAND_*`. Host-set runtime variables are separate and need no passthrough entry: `BENCHHAND_ENV_KEY`, `BENCHHAND_PROVIDER_FILES` when the environment has pinned files, `FREECADCMD` for a `freecad` environment (R10) and `QT_QPA_PLATFORM=offscreen` in the container (design plan §8). A host-computed value overrides an inherited variable of the same name. The earlier allowlist below is history.

- **Decision**: the allowlist is fixed (A-4):
  - `PATH`, `HOME`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TZ` and `TMPDIR`, when set;
  - the variables the host sets: `BENCHHAND_ENV_KEY`, `BENCHHAND_PROVIDER_FILES` when the environment has files, `FREECADCMD` for a `freecad` environment, and `QT_QPA_PLATFORM=offscreen` inside the container (design plan §8).

  No proxy variable and no secret is passed. The environment builder's subprocesses get an allowlist of their own, the provider's plus the `uv` cache and index settings, and a proxy setting reaches only the downloader (analyze, security review S5; FR-076).
- **Rationale**: it answers the specify reviewer's question 4. `FREECADCMD` is a host-set variable, so A-4 stays as written. Proxy URLs can carry credentials (constitution X).
- **Alternatives**: a manifest field that asks for variables. It would be a new trust decision, which ADR-0003 avoids.

## R18. Windows

- **Decision**: the host checks the platform once, with the job service's `require_posix()`. On native Windows it starts no provider. Every hook gives UNKNOWN with `provider.platform_unsupported`, whose action names `benchhand mcp --container` (FR-069). The runtime package refuses to start on Windows with the same message.
- **Rationale**: the owner's clarify answer 3, and spec 004 A-12.

## R19. The Rust echo provider

- **Decision**: it stays on the prior branch and isn't merged, not even under `research/`. The kit's case for a provider written without the runtime package (SC-011, US3 scenario 4) uses the prior work's `raw_provider.py` fixture, a Python provider that speaks the protocol on its own.
- **Rationale**: ADR-0012 and the constitution's constraints rule out Rust in the product, and CI would need a Rust toolchain. The finding it proved, that a provider without the runtime passes the kit, is recorded here and kept by the Python fixture.
- **Alternatives**: merging it under `research/` with no CI. Nothing would keep it current.

## R20. Taking over the prior work

- **Decision**: B4 and B5 rebase the 7 commits of `pi-subagents/task-4-a307ae9-5a16-s0-t0` (tip `92099ba4a2887e449b60cbe6283b77b73b2344cb`) onto `main`, leave out `research/rust-echo-provider/`, and keep the code where it matches the contract. The two prose amendments (protocol §8 on `request-cancelled`, §9 on dropping undefined properties) land in B3.
- **Rationale**: A-11. The branch predates the spec and is 283 commits behind `main`. Its 21 kit cases are the starting point of the provider half.

## R21. The import boundary

- **Decision** (amended by bead `bhn-nwazt`, owner decision 2026-12-20): two checks hold the boundary.
  - `packages/benchhand-core/tests/test_import_boundary.py` imports every `benchhand_core` module in a fresh interpreter, and fails if `sys.modules` then holds `OCP`, `cadquery`, `build123d`, `FreeCAD`, `FreeCADGui`, `Part`, `gmsh`, any top-level module of a built-in provider's package, any module of `benchhand_provider` the host doesn't share, or a module from a provider environment.
  - The import-linter contracts in `[tool.importlinter]` (`pyproject.toml`), run by `just import-lint` and so by `just check`, fail on a static import of those names from `benchhand_core`. They also keep the packages in their layers and stop the command line reaching a tool body except through the gate (spec 011 FR-022).

  `benchhand_core` may import `benchhand_provider.contract`, `framing` and `errors`, and the conformance kit.
- **Rationale**: FR-040 and constitution III. The runtime probe sees what a static graph can't (a lazy attribute such as `from benchhand_provider import Provider`, or a module found on a provider environment's path). The contracts see an import in a branch the probe never runs.
- **Alternatives**: a hand-written `ast` walker. It was the first design (one test did the job); the contracts replace it, rule by rule.

## R22. No feature flag

- **Decision**: no flag. The host has no caller until the Phase 4 tools use it, and the mount lists only the entries that installed providers declare.
- **Rationale**: the constitution's flag rule is for behaviour that ships unready. Nothing here is reachable before it is complete.
