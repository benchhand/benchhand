<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Feature Specification: Provider runtime

**Feature Branch**: `specs/010-provider-runtime`

**Created**: 2026-11-28

**Status**: Draft

**Owner's spec list**: item 27, "Provider runtime"

**Capabilities**: `provider-runtime`, `provider-environments` and `provider-cli` (planned, Phase 4), and `provider-host` (planned, no phase yet)

**Input**: User description: "Provider runtime: the generic runtime that every provider is built on, and the host side that speaks to it. It covers the provider environments and the protocol behaviour of `docs/contract/provider-protocol.md` (protocol 1, contract 1.1.0). Long provider calls run as jobs of spec 004. A kernel's methods (item 29) and the FreeCAD runtime (item 28) are not part of it."

## Current state

**On `main`:**

- **The contract.** `contracts/provider/protocol.tsp` is at contract version 1.1.0, protocol version 1. `contracts/provider/manifest.tsp` is at 1.0.0. Both have published schemas and generated models in `benchhand-contracts`. The prose rules are in `docs/contract/provider-protocol.md`. The catalogue marks `provider-protocol-contract` as built.
- **The runtime package.** `packages/benchhand-provider` exists as a stub that holds only a docstring.
- **The host.** `benchhand-core` has no provider host. It has the job service (`benchhand_core/jobs/`), which runs a command under a supervisor in a process group of its own. Spec 004 changes that service.
- **The docs.** The user docs site already has a "Writing a provider" guide. It describes the runtime and the conformance kit as they will be at the first release.
- **Nothing else.** No environment builder, provider discovery, CLI mount, resident provider or code digest exists.

**Prior work, not merged.** Branch `pi-subagents/task-4-a307ae9-5a16-s0-t0`, tip `92099ba4a2887e449b60cbe6283b77b73b2344cb`, holds 7 commits on `b3fab8dd528b12dd1ee5c5faf35d43627539bea0`, which is now 283 commits behind `main`. It was built before this spec, and `docs/phases/phase-0-1.md` lists it as an unmerged branch for Phase 4. It contains:

- **A provider-side runtime.** It covers framing, `initialize` negotiation, typed hook registration and dispatch validated in both directions, cancellation, progress, artifacts and protocol errors. It also has a guard that keeps stray writes off standard output.
- **The provider half of the conformance kit.** `benchhand-provider conformance -- <command>` drives any provider command as a fake host would, in 21 cases. It exits 0, 1 or 2 for pass, fail and incomplete.
- **A reference echo provider** with its manifest, and test fixtures that break the protocol on purpose, each of which fails the kit.
- **A Rust echo provider** under `research/`. It shows that a provider written without the runtime package passes the kit.
- **Two prose amendments to the protocol.** Section 8 says `request-cancelled` means the work has stopped. Section 9 says that a receiver drops the properties a schema doesn't define before it validates the rest.

The branch has no host side, no host half of the kit, no environments, no discovery, no CLI mount and no code digest.

## Clarifications

### Session 2026-11-28

- Q: Does this spec deliver the provider host, and in which phase? → A: Yes, in Phase 4, beside the runtime it speaks to. The catalogue's `no-phase` question then covers the provider host no more (A-1, FR-067).
- Q: How does a long provider call become a job? → A: As a spec 004 job whose work is one request on a connection that the host keeps open. Spec 004 gains that job kind, and this spec depends on it (FR-047 to FR-050).
- Q: Does the runtime need native Windows support? → A: No. It runs natively on macOS and Linux, and Windows runs benchhand through the container (A-2, FR-069).
- Q: May a provider-declared CLI subcommand write to the design record? → A: No. It runs diagnostics, or administers the provider's own environment, and never writes the design record (FR-051 to FR-054, FR-068).
- Q: Who downloads a GPL tool's pinned upstream file and checks its sha256? → A: The environment builder, from a list of URLs and sha256 digests in the provider's manifest. The manifest contract gains that list as a minor change (FR-071, A-16).

### Session 2026-11-28 (plan alignment)

- The lead's decisions and the other plans' findings, applied at the plan step:
  - a provider-backed job runs through spec 004's `JobWork` seam (004-Q2, FR-047);
  - the host's report says whether each provider started for the call (008-M10, FR-066);
  - the pinned-file list reuses spec 005's URL and sha256 types (005-M7, FR-071);
  - `artifact-placement` is the catalogue's open question, not spec 003's (003-M12, A-9, A-14);
  - a policy provider's manifest names its contribution file (001-M13, FR-072).

### Amendment 2026-12-03

- 2026-12-03: amended per spec 015 clarify Q1 (owner sign-off). The addon and lock install of the `freecad` kind is owned by spec 015's environment build, which reuses the builder policy of FR-076 (FR-032).
- 2026-12-20: amended per the owner's decision (bhn-i4rs0) to drop numeric timing budgets. SC-006 states the cause, which is overlap and an early first response, and no longer a wall-clock bound.
- 2026-12-20: amended per the same decision (bhn-92cn8). SC-002, SC-003 and SC-010 keep the protocol's triggers and timers (FR-003, FR-019, FR-020, FR-023, FR-024, FR-049), which are behaviour, and drop the fixed allowances added on top of them ("plus 1 s", "10 s later"), which were performance estimates of the host's own overhead. SC-002 names what triggers each reaction, and SC-010 makes `cancelled` the eventual outcome of the job, not a guarantee at the grace deadline.
- 2026-12-25: amended per the owner's decision (bead bhn-tiz66) and the lead's ruling on PR #1291. FR-066 says that the server keeps what discovery found at start. A call still checks the content and the identity of each file discovery read and refuses a changed, deleted or relinked one until a restart. A manifest or `benchhand.toml` that appears where discovery found none is no longer refused: a restart picks it up.
- 2027-01-01: amended per bead bhn-krsec, which narrows the 2026-12-25 entry. A changed settings file is loaded again at the next call, and the host takes it with no restart when it validates, launches every provider as before and holds every limit's value. A change to a provider's launch (its manifest, the provider locations and selection, `env_passthrough`) stays refused, and the finding now names the changed file and the provider or setting and says the change applies when the benchhand server restarts; live adoption of such a change is bead bhn-6esof. A changed limit is refused the same way, naming the limit, since the server binding and the build read every limit at start (PR #1784 review r1). An invalid settings file is refused naming the file and the error.
- 2027-01-05: amended per bead bhn-6esof, which takes up the live adoption the 2027-01-01 entry left to it. A change to how a provider is launched (its manifest as parsed, its path and source, the provider locations and selection, `[providers] env_passthrough`) is no longer refused until a restart. It goes through an admission barrier: the host queues it, admits no new build, lease or warm-up under the old launch, and adopts it once the work admitted before has ended, nested leases, cache writes and solver credit included. A nested lease of admitted work never waits. A caller held back past the bounded wait is refused with "the change applies when the running build ends", and the change stays queued. The launch digest covers a digest of the passed-through values, never the values. Each part-cache key holds the launch digest of every provider it names, so an entry made under another launch, or stored before launches were keyed, is a miss. An `env_passthrough` that hands a provider an import-path variable gets no pinned-wheel credit. The doctor and setup judge one snapshot of the host, taken inside one admission; a change taken or queued while they run makes a passing provider check read `unknown`, the call carries no stamp, the plan is refused, and a step is never reported done. A cache hit refused as it commits takes back only the files its publication made. A changed limit stays refused until the benchhand server restarts, naming the limit, as the 2027-01-01 entry says, and `[providers] timeouts` stays live.

### Session 2026-11-28 (analyze)

- The review findings, the lead's decisions and the other specs' handoffs, applied at the analyze step (`analyze.md`):
  - the hook timer, the cancel grace and the requests a kill displaces (critique C2; FR-019, FR-020, FR-023);
  - the mount's exit status comes from spec 009's table, and infrastructure failures carry `infra.provider.*` codes (critique C3, lead decisions 009-Q2 and 010-Q1; FR-053, FR-054, FR-065);
  - the file report and the registered manifest name and version (critique C4, spec 011 FR-065 and FR-066; FR-066);
  - the four warm-up states, the reuse signal, locked rebuilds and the tie rule (critique C5 to C7; FR-034, FR-036, FR-043);
  - execution authority, the verified-byte handoff, the disclosure filter (superseded by ADR-0026), the complete environment key, the builder policy, the bounds and the code digest's level of assurance (security review S1 to S7; FR-014, FR-015, FR-029, FR-030, FR-039, FR-073 to FR-076);
  - the provider id on spec 004's `JobWork` (spec 004 analyze, "For other specs"; FR-047).

### Session 2026-11-29 (owner decisions)

- The owner's answers in Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`, applied here:
  - `benchhand provider trust <location>` authorizes a manifest location in the user's file. It shows the location, the manifest's name and its SHA-256, and writes only after the user confirms in a terminal. The manifest identity read it uses is the one read allowed at a listed location, and the fix for an unauthorized location names the command (FR-045, FR-074; spec 009 FR-078);
    Superseded (ADR-0026): there is no `provider trust` command. The fix names the user's `providers.manifests`;
  - the starting limits of FR-075 and the host timers become entries in spec 009's limit registry, with their defaults unchanged and a hard ceiling each (ADR-0024; research R9);
  - lead review rulings, 2026-11-29: `provider trust` pins the manifest's SHA-256, and launch and the inspection refuse a changed manifest with `provider.trust_stale` (FR-045, FR-046, FR-074). A project's file may lower these limits and raise none of them.
    Superseded (ADR-0026): there are no pins and no `provider.trust_stale`, and a project's file follows plain
    precedence for limits (spec 009 FR-074).

### Session 2026-12-06 (lead ruling, gap bhn-fw0s)

- A project selects providers by name with `providers.select`; selection only narrows. (FR-074; spec 009 FR-061)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A tool call reaches a provider and gets an honest result (Priority: P1)

A tool asks the host to run a hook, for example a kernel build. The host finds the provider that declares the hook, starts it from its manifest in its own environment and negotiates the protocol. It sends the request and checks the reply against the contract. It also checks the files that the reply lists. The caller gets the result, its coverage and the verified artifacts. When no provider declares the hook, the caller gets UNKNOWN coverage, never a pass.

**Why this priority**: Every Phase 4 capability reaches its integration this way (ADR-0006). Without it, no kernel, check, solver or renderer runs.

**Independent Test**: Install a synthetic provider, call one of its hooks through the host, and read the result and the verified artifact. Then call a hook that no provider declares, and read the UNKNOWN coverage.

**Acceptance Scenarios**:

1. **Given** a provider whose manifest declares `kernel/build`, **When** the host is asked to run that hook, **Then** the host starts the provider, completes `initialize` and `initialized`, sends the request and returns the provider's result.
2. **Given** a reply that lists an artifact, **When** the file exists under the request's `outDir` with the stated size and digest, **Then** the artifact is accepted. **When** the path, size or digest differs, **Then** the call fails with `provider-output-invalid`.
3. **Given** no provider that declares a hook, **When** the hook is asked for, **Then** the result is UNKNOWN coverage with a reason that names the missing hook.
4. **Given** a provider's `initialize` reply that declares a hook its manifest doesn't list, **When** it loads, **Then** the provider isn't used and the diagnostic is `provider-declaration-mismatch`.
5. **Given** a reply that doesn't match the contract, **When** the host reads it, **Then** the call fails with a typed error that carries the schema path, and no value is coerced.

---

### User Story 2 - A provider that misbehaves can't hang or corrupt the server (Priority: P1)

A provider hangs, prints to standard output, ignores a cancel, crashes in the middle of a request or leaves children behind. The server stays up. Each pending call fails with a named diagnostic and the end of the provider's log. No provider process, and no child of one, outlives the server, however the server ends.

**Why this priority**: The server is the runner for the whole harness session (ADR-0004). A provider fault that takes down the session or leaves FreeCAD or Chromium running is the failure the prototype's separate servers had.

**Independent Test**: Run the host half of the conformance kit. Its fake provider commits each fault in turn, and the host's reaction is checked against the protocol. Then kill the server outright while a fake provider hangs, and count the processes left.

**Acceptance Scenarios**:

1. **Given** a provider that writes bytes outside a frame to standard output, **When** the host reads them, **Then** the host kills the provider's process group and fails every pending request with `provider-protocol-violation`.
2. **Given** a hook that runs past its deadline, **When** the deadline passes, **Then** the host sends `$/cancelRequest`, waits the cancel grace period, kills the process group and fails the request with `provider-timeout`.
3. **Given** a provider that exits during a request, **When** the host sees it exit, **Then** the request fails with `provider-exited`, and the diagnostic shows the last 4 KiB of the provider's standard error.
4. **Given** a provider that never answers `initialize`, **When** 60 s pass, **Then** the host kills it and reports `provider-timeout`.
5. **Given** a provider that hangs, doesn't read its input and has started a child process, **When** the server process is killed outright, **Then** the provider and its child have both ended once the supervisor's TERM, grace period and KILL (FR-024) have run.

---

### User Story 3 - A provider author proves a provider with the conformance kit (Priority: P1)

An author writes a provider on the runtime package, or in another language. They run the conformance kit against the provider's command. The kit plays the host. It sends early requests, unknown methods, invalid params, a version range with no overlap, a cancel and the contract's own example messages. It checks every reply against the schema and the manifest, and reports each case as pass, fail, incomplete or not applicable.

**Why this priority**: Kernels, process checks and policy get full docs and conformance kits first (ADR-0006). The kit is how a built-in provider proves itself in CI, and how a third party proves theirs.

**Independent Test**: Run the kit against the reference provider (every case passes or doesn't apply, exit 0). Then run it against each deliberately faulty fixture (each fails the case it targets, exit 1).

**Acceptance Scenarios**:

1. **Given** the reference provider, **When** the kit runs, **Then** every case passes or doesn't apply, and the exit status is 0.
2. **Given** a provider that answers a request before `initialize` with anything but `not-initialized`, **When** the kit runs, **Then** that case fails and the exit status is 1.
3. **Given** a kit run with no manifest or no hook inputs, **When** a case needs them, **Then** the case is reported incomplete and the exit status is 2.
4. **Given** a provider written without the runtime package, **When** the kit runs against its command, **Then** it is judged by the same cases.
5. **Given** a change to the schema's examples, **When** the kit is rebuilt, **Then** its valid and invalid messages follow the change, and nobody edits them by hand.

---

### User Story 4 - Each provider runs in its own environment, built once and shared (Priority: P2)

Two kernel providers pin incompatible versions of the same geometry library. Each gets its own environment, built from its manifest, and the two never share a process. Two providers with the same dependency set share one environment. On the first start, the host builds every missing environment in the background and in parallel. The server answers its client before the builds finish. A failed build names the provider and shows the build tool's output, and only that provider's hooks become UNKNOWN.

**Why this priority**: Isolation is the reason providers are processes (ADR-0013). A cold first start took about 4 minutes in the prototype because the environments were built one after the other (IR-209).

**Independent Test**: Install two synthetic providers whose pins conflict, and a third that has the same set as the first. Start cold. Check that two environments are built, that their builds overlap in time, that each provider reports its own pinned version, and that one failed build leaves the other providers working.

**Acceptance Scenarios**:

1. **Given** two providers whose dependency sets differ, **When** both run in one session, **Then** each runs in its own environment and process, and each reports the versions it pinned.
2. **Given** two providers whose resolved dependency sets are equal, **When** their environments are prepared, **Then** one environment is built and both use it.
3. **Given** a cold start with several missing environments, **When** the host warms them, **Then** the builds run in parallel, the server's own start doesn't wait for them, and each build's progress can be read.
4. **Given** an environment whose build fails, **When** one of its hooks is asked for, **Then** the result is UNKNOWN coverage, the diagnostic is `provider-environment-failed` with the build output, and the other providers still work.
5. **Given** a deleted environment, **When** its provider is next needed, **Then** the environment is rebuilt, and the results are the same as before.

---

### User Story 5 - A resident provider stays warm for the session (Priority: P2)

A renderer, or a kernel that imports its library once, declares itself resident. It starts once and serves every request of the session. When it crashes, the host restarts it once. When it crashes a second time, the host marks it unavailable and its hooks report UNKNOWN. Each provider process reports its code digest once, at start, and the host keeps that value for the session.

**Why this priority**: The prototype paid about 3 s of import per build (IR-207) and 2.61 s of code hashing per check (IR-206). The fast edit loop (item 30) depends on both being paid once.

**Independent Test**: Call a resident synthetic provider five times and count its process starts and its code-digest computations. Kill it twice and read the state of its hooks after each kill.

**Acceptance Scenarios**:

1. **Given** a resident provider, **When** five requests run in a session, **Then** the provider process starts once.
2. **Given** a resident provider that crashes once, **When** its next request arrives, **Then** the host restarts it and the request runs.
3. **Given** a resident provider that crashes a second time in the session, **When** its hooks are asked for, **Then** they report UNKNOWN coverage with a reason that says the provider is unavailable.
4. **Given** a provider process, **When** it serves several requests, **Then** its code digest is computed once and appears in its `initialize` reply.
5. **Given** a non-resident provider, **When** its work ends, **Then** the host shuts it down through `shutdown` and `exit`.

---

### User Story 6 - A long provider call runs as a job (Priority: P2)

A solver run or a sweep can take minutes. The tool returns a job handle from the job service (spec 004). The job's work is one request on a connection that the host keeps open, and the request keeps running under the protocol's own timers. The provider's `$/progress` notifications show as job progress. Cancelling the job cancels the request, and kills the provider when it doesn't stop within the grace period.

**Why this priority**: Work that can run past about 30 s must return a job handle (ADR-0018). Spec 004 owns the job lifecycle, and this story is the bridge from a provider request to it.

**Independent Test**: Start a slow call on a synthetic provider through a job, read its progress, cancel it, and check that the provider got `$/cancelRequest` and that the job ends `cancelled`. Repeat with a provider that ignores the cancel, and check that its process group is killed when the grace period ends.

**Acceptance Scenarios**:

1. **Given** a tool whose descriptor allows a job (spec 011), **When** it runs a hook whose work can run past about 30 s, **Then** it returns a job handle. The request keeps running on the host's connection to the provider.
2. **Given** a running provider-backed job, **When** the provider sends `$/progress` with a fraction, **Then** the job's status shows that fraction and message.
3. **Given** a running provider-backed job, **When** the job is cancelled, **Then** the host sends `$/cancelRequest`, and the job ends `cancelled` once the provider stops or the grace period ends.
4. **Given** the client that started the job disconnects, **When** the server still runs, **Then** the provider request keeps running.
5. **Given** a resident provider that serves a provider-backed job, **When** the job ends, **Then** the provider stays up for the session, and no process was started for the job.

---

### User Story 7 - A third-party provider is found and checked without starting it (Priority: P3)

A user adds a provider by listing it in `benchhand.toml`, or by installing a package that registers it. The host finds it with the built-in providers. `benchhand doctor` reads every manifest, validates it and reports each provider's kinds, hooks, environment state and external needs, without starting any provider.

**Why this priority**: Built-in providers come first, but integrations must be swappable and addable without touching the core (ADR-0006).

**Independent Test**: List a synthetic third-party provider in a project's `benchhand.toml`, run the manifest inspection and count the processes started. Add a second provider with the same name as a built-in, and read the finding.

**Acceptance Scenarios**:

1. **Given** a provider listed in `benchhand.toml`, **When** the host loads its providers, **Then** that provider is available beside the built-in ones.
2. **Given** an invalid manifest, **When** it is read, **Then** the provider isn't used, and the finding names the manifest and the schema path that failed.
3. **Given** any set of providers, **When** the manifests are inspected, **Then** no provider process is started.
4. **Given** two providers with the same name, **When** they are loaded, **Then** only one is used, and a finding names both sources.

---

### User Story 8 - A provider adds a CLI subcommand (Priority: P3)

A provider's manifest declares a subcommand, for example `probe`. `benchhand <provider> probe` appears in the CLI help with its summary. Running it starts the provider and calls its `cli/run` hook through the protocol, and the exit status follows the result. A subcommand runs diagnostics, or administers the provider's own environment. The host refuses an `admin` subcommand of a provider whose environment it builds (FR-039). It leaves the design record as it was.

**Why this priority**: The design plan puts provider-declared subcommands in Phase 4. The FreeCAD probe (item 28) is the first user.

**Independent Test**: Install a synthetic provider that declares one subcommand, read the CLI help, run the subcommand, and check its output and exit status. Then compare the project's design record, sealed output and flow state before and after the run.

**Acceptance Scenarios**:

1. **Given** a manifest that declares a `cli` entry, **When** the CLI's help is shown, **Then** the entry is listed under the provider's name with its summary.
2. **Given** that subcommand, **When** it runs, **Then** the provider is started in its environment and its `cli/run` hook is called through the protocol.
3. **Given** a provider that can't start, **When** its subcommand runs, **Then** the command exits 2 and prints an `infra.provider.*` finding first, with the end of the provider's log.
4. **Given** any provider subcommand, **When** it runs, **Then** the design record, the sealed output, the releases and the flow state are byte for byte unchanged.

---

### Edge Cases

- A provider prints a banner to standard output during its imports, before its first frame. That is a framing error. The runtime package offers a way to claim standard output before the imports run.
- A provider sends `$/progress` for an id that isn't in flight, or with a fraction lower than the last one. The host drops it and logs it, and the request goes on.
- A provider answers a request id that was never sent. The host ignores the answer and logs it.
- A provider declares `maxInFlight` above 16. The protocol schema allows 1 to 16, so the host doesn't cap the value: the `initialize` reply is a protocol violation, the host kills the provider's process group and the load stops with `provider-protocol-violation` (FR-009).
- The host and the provider share no protocol version. The provider answers `protocol-version-unsupported` with its own range, and the host reports the provider as incompatible and names both ranges.
- A provider requires a feature that the host doesn't offer. The load stops with `required-feature-missing`.
- A provider writes a file outside its `outDir`, or a file in `outDir` that its reply doesn't list. The host doesn't accept it.
- A resident provider is busy at its `maxInFlight` when a new request arrives. The request waits for a slot, and the wait counts against its deadline. When the provider's queue is full, the request fails at once with `provider-busy` (FR-075).
- An environment build is still running when a request for that provider arrives. The request waits for the build, within the build's own bound (FR-075).
- Two servers on the same machine need the same environment at the same time. It is built once, and the second server waits for that build.
- The server is killed while an environment build runs. The next start finds the partial environment and builds it again.
- A FreeCAD provider runs where no supported FreeCAD is installed. Its hooks answer `external-missing` with the fix that the FreeCAD runtime gives (item 28).
- A `system` provider's command isn't on the path. The start fails with `provider-spawn-failed`, and the diagnostic names the command.
- A provider-declared subcommand repeats another entry's name in the same manifest. Every entry with that name is refused, and the provider's other entries stay. A provider named like a core `benchhand` command is spec 009's rule.
- A provider's stderr fills faster than the host reads it. The host keeps the last 64 KiB, and the provider never blocks on a full pipe.
- benchhand runs natively on Windows instead of through the container. The host refuses to start providers, and every hook reports UNKNOWN with a finding whose fix names the container.
- A pinned GPL tool file's download doesn't match its sha256. The environment build fails with `provider-environment-failed`, and the file isn't used.

## Requirements *(mandatory)*

### Functional Requirements

**Starting a provider and negotiating**

- **FR-001**: The host MUST read and validate a provider's manifest against the published manifest schema before it starts anything. A manifest that fails validation MUST keep the provider out of use, with a finding that names the manifest and the schema path (protocol §7, ADR-0017, Constitution V).
- **FR-002**: The host MUST start each provider as a separate process in a new process group, with the project root as its working directory (protocol §2 step 1). Its environment MUST hold, from the host's own environment, only these inherited variables: the fixed default set `PATH`, `HOME`, `USER`, `LANG`, `LC_*`, `TZ`, `TMPDIR`, `TERM`, `DISPLAY`, `WAYLAND_DISPLAY`, `XDG_*`, `SSL_CERT_FILE` and `SSL_CERT_DIR`, the names the user lists in `providers.env_passthrough`, and the `BENCHHAND_*` variables. It MUST also hold the runtime variables the host sets itself, which don't depend on any passthrough entry: `BENCHHAND_ENV_KEY`, `BENCHHAND_PROVIDER_FILES` when the environment has pinned files, `FREECADCMD` (the interpreter of the supported FreeCAD) for a `freecad` environment (FR-032), and `QT_QPA_PLATFORM=offscreen` inside the container (design plan §8). A value the host computes overrides an inherited variable of the same name, so the `BENCHHAND_*` wildcard never replaces `BENCHHAND_ENV_KEY` or `BENCHHAND_PROVIDER_FILES`. Other inherited names aren't passed, and none is refused. No value is replaced or masked (ADR-0026, cut 9).
- **FR-003**: The host MUST read frames as protocol §1 defines them, including the limits on headers, message size, nesting depth, duplicate keys and integers, and the 1 MiB limit before `initialize`. Any framing error, and any byte outside a frame on standard output, MUST be fatal: the host kills the provider's process group and fails its pending requests with `provider-protocol-violation` (protocol §1).
- **FR-004**: The host MUST read the provider's standard error continuously and keep the last part of it, default 64 KiB (registry entry `providers.stderr_ring_bytes`; ceiling 1 MiB). It MUST show its tail when the provider fails, default 4 KiB (registry entry `providers.stderr_tail_bytes`; ceiling 64 KiB), bounded as FR-073 says, and MUST NOT parse standard error as data (protocol §1).
- **FR-005**: The host MUST send `initialize` first, with its version range, its hook kinds, its features and its limits. It MUST then send `initialized`, and MUST NOT send a hook request before both have completed (protocol §2, §3).
- **FR-006**: The host MUST stop a load on `protocol-version-unsupported` or `required-feature-missing`, and MUST report the reason, with both version ranges where they apply. It MUST skip a missing optional feature silently (protocol §3).
- **FR-007**: The host MUST check the `initialize` reply against the manifest: the same kinds, no hook that the manifest doesn't list, and the same external needs. A mismatch MUST keep the provider out of use, with `provider-declaration-mismatch` (protocol §3).
- **FR-008**: The host MUST call only the hooks that a provider declared, and MUST name them in diagnostics as `<provider>:<kind>/<id>` (protocol §3).
- **FR-009**: The host MUST validate every message that it sends and receives against the published protocol schema. A receiver MUST drop properties that the schema doesn't define before it validates the rest. A violation MUST give a typed error with the schema path, and MUST NOT be coerced (protocol §9, design plan §6a, ADR-0017; the section 9 wording of the prior work).
- **FR-010**: Request ids MUST be integers that count up from 1 and are never reused on a connection. The host MUST ignore and log a response to an unknown id. It MUST keep at most the provider's `maxInFlight` requests pending. A `maxInFlight` above 16 is a protocol violation (FR-009), never a value to cap (protocol §8).

**Notifications, results and artifacts**

- **FR-011**: The host MUST pass `$/progress` about an in-flight request to that request's caller. It MUST drop and log a progress notification for an id that isn't in flight, or one whose fraction decreases, and the request MUST go on. Progress MUST NOT extend a deadline (protocol §5, assumption A-5).
- **FR-012**: The host MUST write `$/log` notifications to its own log, and MUST NOT send them on the MCP stream unless the client asked for logging. Both sinks MUST apply FR-073. It MUST drop any other notification method from a provider and log it once. It MUST answer a request from a provider with `invalid-request` (protocol §5).
- **FR-013**: Every path in a request MUST be absolute. Each request MUST name its own `outDir` (protocol §4, §6).
- **FR-014**: The host MUST resolve each listed artifact under the request's host-owned `outDir` and require a regular file. It MUST check the size and sha256 when listed, hashing the bytes once as it copies them into storage that the host controls. A path outside `outDir`, a file that isn't regular, or a size or digest that differs MUST fail the call with `provider-output-invalid`. The host MUST NOT accept a file outside `outDir`, or a file that the result doesn't list (protocol §6; ADR-0026).
- **FR-015**: The provider host MUST hand its caller inside the server the verified copy of each artifact, never the provider's path. A provider that rewrites a file after its reply then can't change what the caller gets. The server stays the only writer of the record (protocol §6). Which of its components places the artifacts is decided outside this spec. That owner MUST take the verified copy (catalogue open question `artifact-placement`; ADR-0023 "Two open items"; assumption A-9; security review S2).
- **FR-016**: A result with `status: "unknown"`, or the error `input-unsupported`, MUST become UNKNOWN coverage with its reason. A hook that no available provider declares MUST give UNKNOWN coverage, which the host reports itself. These results MUST NOT count as pass (protocol §4, design plan §6, RULE-05, Constitution V).
- **FR-017**: The error `external-missing` MUST reach the caller as a finding that carries the provider's `data.fix` (protocol §10).
- **FR-018**: The host MUST raise its own diagnostics with the codes that protocol §10 names: `provider-timeout`, `provider-exited`, `provider-protocol-violation`, `provider-output-invalid`, `provider-spawn-failed`, `provider-declaration-mismatch` and `provider-environment-failed`. The host MUST NOT put them in a protocol message (protocol §10).

**Timeouts, cancellation, shutdown and crashes**

- **FR-019**: The host MUST own every timer, with the defaults of protocol §8. The `initialize` timer is default 60 s (registry entry `providers.initialize_timeout_s`; ceiling 960). A hook's deadline MUST come from the manifest's `timeouts` entry for its method, or else from its class default. A hook's class default is 300 s (registry entry `providers.hook_timeout_s`; ceiling 4,800). For `solver/solve`, `collision/sweep` and `cad-app/*` it is 3,600 s (registry entry `providers.long_hook_timeout_s`; ceiling 57,600). The `timeouts` of the user's `benchhand.toml` MAY set a method's deadline up to its class ceiling. A project's `benchhand.toml` follows plain precedence, as spec 009 FR-074 says for every limit. A value above the class ceiling from any source is refused with `settings.limit_out_of_range` (protocol §8; spec 009 FR-073; lead ruling, 2026-11-29). The deadline MUST start once the provider's environment is ready and before the request waits for a `maxInFlight` slot, so the slot wait counts against it and the environment wait doesn't (FR-037). A deadline that passes before the request is sent MUST fail the request with `provider-timeout` without sending it (critique C2).
- **FR-020**: When a hook passes its deadline after the request was sent, the host MUST send `$/cancelRequest` and wait the cancel grace period of 5 s, which protocol §8 fixes and no setting changes. A reply that arrives during the grace, a result or an error, MUST end the request with that reply. When no reply arrives within the grace, the host MUST kill the provider's process group and fail the request with `provider-timeout` (protocol §8; critique C2).
- **FR-021**: A provider MUST send `request-cancelled` only once its work has ended, and MUST send nothing more about that request. A provider that can't stop MUST leave the request pending, and the host kills the process group when the grace period ends (protocol §8; the section 8 wording of the prior work).
- **FR-022**: Shutdown MUST follow protocol §2: `shutdown` with a reply timer, default 5 s (registry entry `providers.shutdown_timeout_s`; ceiling 80), then `exit`. The host then kills the process group if the provider hasn't exited 2 s after `exit`, a wait that protocol §2 fixes and no setting changes. A provider MUST exit as soon as its standard input closes (protocol §2, §8). The SDK's `Provider.at_exit(fn)` registers a function with no arguments that ends what the provider's own hooks started, such as child processes and their scratch files. At `exit`, at end of input and after a framing error, the runtime MUST call the registered functions in the order registered, on a thread of their own, and MUST then exit at once with the protocol's status, hooks still running. The functions have `AT_EXIT_SECONDS` together, an exported constant of 1.0 s: half the host's 2 s wait, fixed and not a setting. The last 0.1 s of it is kept for a note, so no function starts at or after `AT_EXIT_SECONDS` less 0.1 s. A function that raises anything, `SystemExit` included, MUST be logged to standard error and MUST NOT stop the next one or change the exit status. When the functions haven't finished by then, the runtime MUST write one line on standard error that says they ran out of time, and exit without the rest. Neither a function nor that line may hold up the exit. A provider that registers no function exits as before.
- **FR-023**: When a provider exits, the host MUST fail its pending requests with `provider-exited`, and the diagnostic MUST carry the end of its standard error under FR-073. When the host kills a provider's group because of one request's timeout or cancel, that request MUST end with its own outcome, and every other request in flight on the provider MUST fail with `provider-exited` (protocol §1, §2; critique C2).
- **FR-024**: The supervisor MUST clean up a provider's process group when the server exits or crashes. It sends TERM, waits a grace period, then sends KILL, and reaps. It MUST signal only the children it still owns. A descendant that leaves the group isn't tracked. This MUST hold for a provider that hangs and doesn't read its input. Shutdown MUST NOT wait for pipe EOF (protocol §2, ADR-0004, design plan §8 "Inside the container"; ADR-0026).
- **FR-025**: The host MUST signal only process groups that it started and still holds. It MUST NOT signal a process by a recorded process id (the job service's identity rules; spec 004 FR-015).

**Residency and lifetimes**

- **FR-026**: A provider declared `resident = true` MUST stay up for the host's whole session. A provider that isn't resident MUST be shut down once it has no request in flight and the work that needed it has ended (protocol §2, assumption A-6).
- **FR-027**: The host MUST restart a resident provider at most once per session. A second crash MUST mark it unavailable, and its hooks MUST then report UNKNOWN coverage with a reason (protocol §2).
- **FR-028**: The restart rule MUST count crashes of the provider process only. Child processes that a resident provider starts for its own work are the provider's concern, and the process-group kill of FR-024 MUST reach them (edit-loop note, gain 2; bead bhn-s57).
- **FR-029**: The runtime MUST compute a provider's code digest once per provider process and report it in the `initialize` reply. The host MUST keep it for that process and give it to its consumers: the provenance stamp of spec 011 and the fact cache. The contract gains the field as a minor change (IR-206, bead bhn-4d2, edit-loop note gain 1, protocol §9, spec 011 FR-049). The digest is provenance that the provider reports, and nobody attests it: the host doesn't verify it, and adds no launch-time hash check (FR-046). A consumer MUST NOT treat an absent digest as a match, and a tool that seals, freezes or releases hashes the bytes it uses (spec 011 FR-051; security review S7). Each consumer owns that rule's acceptance in Phase 4. Spec 011's provenance step stamps an absent digest as absent. The fact cache treats an absent or differing digest as no cached fact. The host's side is that a provider that reports no digest gets none in `ProviderUse`, with no stand-in value. The same holds for the runtime report of spec 015 (FR-033): the provider MAY send it in the `initialize` reply as `runtime`, the host keeps it for that process on `ProviderUse` without verifying it, and a provider that sends none gets none, with no stand-in value.

**Environments**

- **FR-030**: For `environment.kind = "uv"`, the host MUST build the provider's environment from `requires-python` and `dependencies`, or from the manifest's lock when it names one. The environment key MUST cover every build input: the interpreter's exact version, the platform tag, the resolved dependency set, and the name and sha256 of each pinned file (FR-071). The resolved set MUST name each distribution by its name, its version and the sha256 of the wheel that the install checks. It MUST also name the distribution's source: the configured index or a manifest source. Two sets with equal versions and a different wheel hash have different keys. Providers whose keys are equal MUST share one environment, and providers whose pinned files or wheel hashes differ MUST NOT (protocol §7, design plan §6; security review S4).
- **FR-031**: Providers whose dependency sets conflict MUST run in separate environments and separate processes, and MUST never share an interpreter (ADR-0013, protocol §7).
- **FR-032**: For `environment.kind = "freecad"`, the host MUST run the provider under the Python of a supported FreeCAD. Finding FreeCAD, gating its version and the managed install belong to the FreeCAD runtime (item 28). So does installing the provider's addons and locked packages: spec 015's `freecad` environment build does it, into a disposable folder for each environment key, under this spec's builder policy (FR-076), with no `setup` step. The manifest's addon shape belongs to spec 005 (protocol §7, ADR-0005, spec 005 FR-031).
- **FR-077**: `FreeCADPython.find()` MUST hand on the selection's status with the interpreter: `supported`, `deprecated` or `unlisted`. The host MUST keep that status for each `freecad` provider process, as it keeps `codeDigest`, and MUST report UNKNOWN for every verdict of an `unlisted` process, in a hook result and in a `cli/run` probe, even when the job succeeded. The downgrade belongs to the host, and the provider only reports. The rule MUST fail closed: a missing status, or one the host doesn't know, counts as `unlisted`. The manifest's `environment.kind` says whether a provider is a `freecad` one, never the presence of a selection: the host MUST refuse to start a `freecad` provider without a selection, with `infra.provider.environment_failed` and nothing spawned, MUST treat a `freecad` process without a selection as `unlisted`, and MUST leave the verdicts of any other kind as they are. In a `cli/run` probe the report's `verdict` MUST be `unknown` as well as the coverage. Each verdict the host downgrades MUST carry the finding `provider.freecad_unlisted` with the successful result, not as a failure, so the call and its job still succeed (FR-065). The reason MUST say that the selection isn't known to be supported or deprecated, and names `--allow-unsupported` only when the host knows it was used. (Lead ruling, 2026-12-03, review round 2 of spec 015, option A; spec 015 FR-052; bead `bhn-dfpt`, review round 1 of PR #606.)
- **FR-033**: For `environment.kind = "system"`, the host MUST run the manifest's command as found, and MUST build no environment. A command that can't be started MUST give `provider-spawn-failed`, and the diagnostic MUST name the command (protocol §7, §10).
- **FR-034**: Environments MUST be disposable caches outside the design record. Deleting the environment of a provider that ships a lock MUST cost a rebuild from the same inputs. That rebuild MUST NOT change any result. A provider without a lock MAY resolve a different set on a rebuild. Its environment key then changes, and the host MUST report the new key. The stamp then shows the change, and the old result isn't claimed reproducible. Every built-in `uv` provider MUST ship a lock. A check in CI MUST refuse a built-in `uv` manifest without one. A lock stays optional for third-party providers (Constitution VI, lead decision 010-Q2, critique C6, and the catalogue's `provider-environments`, which retires the prototype's `clean_envs.py`).
- **FR-035**: A failed build MUST give `provider-environment-failed` with the end of the build tool's output, bounded as FR-073 says. That provider's hooks MUST report UNKNOWN coverage, and the other providers MUST keep working (protocol §10, RULE-05).
- **FR-036**: On the first start, the host MUST warm the missing environments of the authorized providers (FR-074) in the background and in parallel, within the bounds of FR-075. The server MUST answer its client before the warm-up ends. The doctor report MUST be able to read, for each environment, its warm-up state, one of `missing`, `running`, `stopped` or `finished`, with its progress, and apart from that state its availability and its failure when it has one. Starting a warm-up while one runs MUST reuse the running one and report that it did (design plan §8 "First start", IR-209, edit-loop note gain 6, bead bhn-wav; spec 009 FR-024; ledger 009-M6; critique C5).
- **FR-037**: A request for a provider whose environment build hasn't finished MUST wait for that build. The wait MUST NOT be charged to the hook's deadline, and is bounded by FR-075 instead (assumption A-8).
- **FR-038**: Only one build of an environment key MUST run at a time, across the servers on one machine. A second caller MUST wait for that build, within FR-075's lock-wait bound, and then use it (FR-030; edge case).
- **FR-039**: The host MUST reuse a ready or prebuilt environment, such as one in the container image, only when its marker records the same complete key. No subcommand MAY change an environment the host built. Environment-changing admin commands aren't supported yet. The host can't show that a built environment is private to its provider across processes, sessions and projects. So it MUST refuse every `admin` subcommand of a provider of any kind but `system`, with `provider.cli_admin_shared_env`, and start nothing. The host builds no environment for a `system` provider, so its `admin` subcommands run. Bead `bhn-oc3v9` owns admin subcommands on a private environment (design plan D2 and §8, ADR-0026, lead ruling 2026-12-19 on PR #685).

**The process boundary for GPL tools**

- **FR-040**: The host and the core MUST NOT import a provider's code or any package of a provider's environment. A check in `just check` MUST fail when the host or core reaches provider code or a provider environment (Constitution III).
- **FR-041**: GPL and AGPL tools MUST run only inside a provider's process or a container, never in the host's process. The runtime MUST offer no way to load a provider in process (RULE-44, CAD-libraries D-17).
- **FR-071**: A provider's manifest MUST be able to list the pinned upstream files it needs, each with its URL and sha256. The URL MUST use spec 005's `Provider.Manifest.HttpsUrl` and the digest `Provider.Protocol.Sha256`, so the manifest has one URL rule. The environment builder MUST download each file into the provider's environment and check its sha256 before the provider is used. A mismatch or a failed download MUST fail the build with `provider-environment-failed`, and the file MUST NOT be used. benchhand MUST NOT rehost the file. The manifest contract gains the list as a minor change (RULE-44, CAD-libraries D-17, owner decision clarify 2026-11-28, A-16). The builder's own policy is FR-076.

**Discovery and inspection**

- **FR-042**: The host MUST find the built-in providers that ship with the package, the providers listed in `benchhand.toml` and the providers that installed packages register. It MUST find a registered package's manifest from the package's installed metadata, without importing the package or its parent packages (design plan §6, FR-040). Finding a provider gives it no authority to run: FR-074 says which providers may run.
- **FR-043**: Before it applies any name precedence, the host MUST drop a repeat of one manifest: two listings that resolve to the same manifest file, by their resolved path, count as one provider. When two providers have the same name, the host MUST use one of them by a stated precedence, and MUST give a finding that names both sources. When the tie is inside the winning source class, such as two listed manifests or two registered packages with one name, the host MUST refuse every tied provider, and the finding MUST name every conflicting source (assumption A-7; critique C7).
- **FR-044**: The provider settings of `benchhand.toml`, which are the provider list, the selection, `providers.env_passthrough` (FR-002) and the deadline overrides, MUST have one contract source in `contracts/`, with generated models (Constitution II, ADR-0017). Adding `providers.env_passthrough` is a minor bump of `provider/settings`, made in the PR that builds FR-002 (ADR-0026, cut 13).
- **FR-045**: The host MUST offer an inspection that reads and validates every discovered manifest. It reports each provider's kinds, hooks, environment state (FR-036) and external needs, and each location that a project's file names and that isn't runnable, with its reason and the fix of FR-074. It starts no provider process, installs nothing, downloads nothing and builds no environment. The doctor report (item 25) presents it. (Protocol §7, design plan §8; ADR-0026.)
- **FR-046**: The host MUST NOT verify a provider's content hash before it runs the provider. The protocol has no trust step (ADR-0013, ADR-0003, ADR-0026). A `PinnedManifest` entry's sha256 is ignored (009 FR-078).
- **FR-072**: A policy provider's manifest MUST be able to name its contribution file, by a path inside the provider's package. The host MUST read that file without starting the provider. The manifest contract gains the field as a minor change when the first policy provider is planned, and Phase 2 doesn't need it (spec 001's plan, M13). The read MUST start no provider. The path MUST resolve inside the provider's package and name a regular file. The spec that adds the field MUST test each of those refusals, and that the read starts no process.

**Long provider calls as jobs**

- **FR-047**: A tool whose provider call can run past about 30 s MUST return a job handle. Its execution mode is in its descriptor (spec 011). The job MUST be a spec 004 job whose work is one request on a connection that the host keeps open, and not a command that starts a provider of its own. The request MUST be that job's work through spec 004's `JobWork` seam, so a provider-backed job has the same lifecycle, cancel path and identity rules as every other job, and this spec depends on that seam. The work MUST name its provider through the seam's provider id, the provider's manifest name, which the job kind's registration approves, and MUST report exit status 0 for success and 1 for failure (spec 004 FR-054 and FR-058). The job's start MUST pass the spec 011 chain with the descriptor of the tool that runs it, and its idempotency key MUST follow spec 004. The job's result MUST pass the chain's finaliser that the starting call built (spec 011 FR-062) (ADR-0018, spec 011 FR-023, protocol §8, owner decision clarify 2026-11-28, lead decision 004-Q2).
- **FR-048**: A provider-backed job's progress MUST come from the request's `$/progress` notifications (protocol §5, `docs/architecture/data-flow.md` sequence b).
- **FR-049**: Cancelling a provider-backed job MUST send `$/cancelRequest` for its request, then apply FR-020's grace period and kill. The job MUST end `cancelled`. When the kill ends a resident provider, its other pending requests MUST fail with `provider-exited` (FR-023; protocol §8, spec 004 FR-047).
- **FR-050**: A provider request MUST keep running under the protocol's timers when the starting call is dropped or the client disconnects, and MUST end when the server ends. A resident provider MUST keep serving other requests while a job's request runs, within its `maxInFlight` (protocol §2 and §8, spec 004 FR-029 and FR-031).

**Provider-declared CLI subcommands**

- **FR-051**: Each `cli` entry of a manifest MUST be mounted as `benchhand <provider> <name>`, and MUST be listed in the CLI help with its summary. The summary MUST say what the subcommand does and its preconditions (protocol §7, design plan §7, ADR-0001, spec 011 FR-005).
- **FR-052**: Running such a subcommand MUST start the provider in its environment and call its `cli/run` hook through the protocol. It MUST NOT call provider code in the CLI's own process. It MUST pass the spec 011 chain as a read-only or admin command (design plan §7, RULE-44, spec 011 FR-022).
- **FR-053**: A provider subcommand MUST run diagnostics (access `read`) or administer the provider's own environment (access `admin`), with stage-gate class `none`. It MUST NOT change the design record, the sealed output, the releases or the flow state. The host MUST choose its `cli/run` request's `projectRoot` and an `outDir` outside them, and MUST accept none of its artifacts into them. Each `cli` entry MUST declare its access, and the manifest contract gains that field as a minor change. The mount MUST be described by tool descriptors in `contracts/`, execution mode `sync`, no idempotency key and phase 4. Their input MUST be the caller's `{provider, command, args}`, with no host-owned path, and their payload the `cli/run` result. An `admin` entry MUST have no MCP tool (owner decision clarify 2026-11-28, ADR-0001 amendment, Constitution I, spec 011 FR-002, FR-006 and FR-007, A-15, lead decision 010-Q1). Each entry's name MUST be unique in its manifest: the host MUST refuse every entry whose name repeats, with `provider.cli_name_taken`, and keep the provider's other entries. A provider whose name equals a core `benchhand` command is spec 009's rule (spec 009 FR-053).
- **FR-054**: A subcommand's result MUST be the envelope, printed by the CLI, and its exit status MUST come from spec 009's shared table (spec 009 FR-006), with no list of its own. A provider that can't start, a timeout and a protocol error MUST give status `error` with an `infra.` finding first (FR-065), so the command exits 2. A failing result, and an UNKNOWN result that isn't an infrastructure failure, give exit 1. The hook's coverage and the mount's envelope status are separate: the mount turns an infrastructure failure into `error`, where a check tool reports the same failure as UNKNOWN coverage (RULE-08, RULE-05, spec 011 FR-010 and FR-031, lead decisions 009-Q1 and 009-Q2; critique C3).

**The runtime package and the conformance kit**

- **FR-055**: The runtime package MUST give a provider author these parts (catalogue `provider-runtime`; the prior work):
  - framing and `initialize` negotiation;
  - typed hook registration and dispatch, validated in both directions;
  - a cancellation signal, progress and logs;
  - artifacts with their digests;
  - the protocol errors;
  - a guard for standard output.
- **FR-056**: The runtime package MUST enforce the provider's side of the protocol:
  - no notification before `initialized`;
  - progress only for an in-flight request, with a fraction that doesn't decrease;
  - exactly one answer per request;
  - `request-cancelled` only after the work has stopped;
  - writes only under the request's `outDir`.

  (Protocol §2, §4, §5, §8.)
- **FR-057**: The kit's provider half MUST drive any provider command as a fake host. It MUST send the requests that protocol §11 lists and check every reply against the schema and the manifest. It MUST report each case as pass, fail, incomplete or not applicable, and exit 0, 1 or 2 (protocol §11; the prior work).
- **FR-058**: The kit's host half MUST be a fake provider that commits each fault that protocol §11 lists:
  - each malformed frame;
  - stray bytes on standard output;
  - a hang on `initialize` and a hang on a hook;
  - an ignored cancel;
  - an exit in the middle of a request;
  - progress for an unknown id.

  A test MUST check that the host reacts as protocol §1, §2 and §8 say (protocol §11).
- **FR-059**: The kit's valid and invalid messages MUST be generated from the `examples` in the published schema (protocol §11, design plan §6a).
- **FR-060**: Every built-in provider MUST pass the kit in CI. A provider's own conformance test MAY run outside the end-to-end tests (design plan, Verification; Constitution IX).
- **FR-061**: A reference provider that passes the kit MUST ship as the example for provider authors (the "Writing a provider" guide; the prior work).
- **FR-062**: A change to the protocol or manifest contract MUST follow `docs/contract/versioning.md`. A new hook, feature, optional field or error code is a minor change, and a removal or retype needs a new major protocol version (protocol §9, Constitution II).

**Boundaries with the specs that use the runtime**

- **FR-063**: The host MUST carry each kind's hook params and results as the contract defines them, and this spec MUST NOT define the params or results of any kind except `cli`, whose params and result FR-051 to FR-054 own. The kernel interface (item 29), the FreeCAD runtime (item 28) and the other kinds' specs define them (the owner's boundary for this spec; plan fix S2).
- **FR-064**: The runtime MUST give a resident kernel what the fast edit loop (item 30) needs, and nothing kernel-specific:
  - session residency;
  - the process-group kill that reaches the provider's children;
  - the `initialize` timer, default 60 s (registry entry `providers.initialize_timeout_s`), for slow first imports;
  - the code digest.

  A per-job worker, the `warm` field and the protocol amendments of bead bhn-s57 belong to item 30 (edit-loop note, gain 2 and Q1).
- **FR-065**: Each host diagnostic, and each provider error, MUST reach the calling tool as a typed failure that the tool turns into envelope findings. The host MUST NOT raise it to the transport. The finding's code MUST match spec 008's pattern, so it can't be the protocol §10 name itself. A start or transport failure, which is each §10 host diagnostic and each refusal at load (manifest, declaration, version, feature, platform and authorization), MUST have the code `infra.provider.<name>`, such as `infra.provider.spawn_failed`. A provider's own error and the host's other UNKNOWN reasons MUST have the code `provider.<name>`, such as `provider.external_missing` or `provider.hook_missing`. The §10 names stay as they are (spec 011 FR-026 and FR-031, spec 009 FR-006, Constitution V; plan fix S1; critique C3).
- **FR-066**: For each call, the host MUST report to the calling tool each provider it used. A report MUST hold the provider's name and version from the manifest that the host registered, never from the provider's reply, its code digest when the provider reports one, and whether the provider process started for this call. The tool gives them to the spec 011 provenance step, and the started flag to spec 008's envelope builder. The host MUST also report each file it read for the call's providers. These are `benchhand.toml`, the user's and the project's, each manifest, built-in, listed or registered, and the lock that a call reads when it builds a missing environment. Each is reported as a project path or under a named root (`user-config`, `package` or `provider`) with a path relative to it. The tool opens each of these files through spec 011's step-interface opener, as spec 002 and spec 007 do. The opener reports the file as a tool input and hashes the bytes it opens. The host and the builder read each file once per call and use those bytes: the builder gives `uv` a copy of the lock's bytes. The host keeps one snapshot of the settings and the discovery at a time. When a settings or manifest file that snapshot read now holds other bytes, is gone, or its configured path leads to another file, the next call loads the settings and runs discovery again; the host takes them as its next snapshot when they validate, and a call over the new bytes then runs. A project `benchhand.toml` that the snapshot read and that is now gone is the exception: a write may displace the file for a moment, so the host refuses the call with `infra.provider.manifest_changed` and keeps its snapshot. The refusal tells the user to restore the file, which the next call then loads, checks and takes when it is valid, or to restart the benchhand server to run without it (bead bhn-lpg45). A change that leaves every provider's launch inputs as they were (its manifest as parsed, its path and source, and `[providers] env_passthrough` with a digest of the values it passes) is taken at once. A change to a provider's launch inputs goes through the host's admission barrier: the host queues it, admits no new build, lease or warm-up under the old launch, and adopts it once the work admitted before has ended, with its nested leases, cache writes and solver credit. A nested lease of admitted work never waits at the barrier, and no build, lease or warm-up spans two launches. The wait is bounded: a caller held back past it is refused with `infra.provider.manifest_changed`, saying the change applies when the running build ends, and the change stays queued. Each part-cache key, and so each solver key it holds, warm-up outcome and doctor stamp, names the launches it was made under, and an entry with no launch or another launch is a miss. A changed limit, which the server binding, the build and the warm pool read when the server starts, is refused with `infra.provider.manifest_changed`, naming the limit and its file, and applies when the benchhand server restarts; the `[providers] timeouts` overrides apply from the next call. A file that no longer validates, or one that changed again while the call opened it, refuses the call with `infra.provider.manifest_changed`, naming the file and the error, and the host keeps its snapshot. A file that appears where discovery found none starts no reload (2026-12-25, bead bhn-tiz66; 2027-01-01 and 2027-01-03, bead bhn-krsec; 2027-01-05, bead bhn-6esof). When the lock's bytes don't match its sha256, the build fails as FR-076 says, before negotiation: the host sends no `initialize` and starts no build. A call that fails before negotiation MUST still report the files read so far (spec 011 FR-049, FR-051, FR-065 and FR-066; spec 008's plan, M10; critique C4).
- **FR-067**: The catalogue MUST give the `provider-host` capability phase 4, MUST remove the provider host from the open question `no-phase`, and MUST settle the open question `provider-job` by FR-047 (owner decision clarify 2026-11-28; lead decision 004-Q2; plan fix S5).
- **FR-068**: The catalogue's `benchhand <provider> <cmd>` entry MUST use the descriptor vocabularies of spec 011: access `read` or `admin`, and stage-gate class `none`, not `write` (owner decision clarify 2026-11-28, spec 011 FR-016).
- **FR-069**: The host and the runtime MUST run natively on macOS and Linux. On Windows, benchhand runs through the container. A host that runs natively on Windows MUST start no provider, and every hook MUST report UNKNOWN coverage with a finding whose fix names the container (owner decision clarify 2026-11-28, design plan D2, RULE-05).
- **FR-070**: The host MUST NOT validate tool arguments, check the stage, write audit entries, build the provenance stamp, cache results or emit telemetry. Spec 011 owns those steps, and a call reaches the host only after the chain's inbound steps. FR-009's message validation covers the provider protocol only (owner rule, spec 011 FR-020 and FR-057).

**Added at analyze**

- **FR-073**: Text that a provider or a build tool supplies MUST be capped at the sink's stated byte limit before it reaches a sink: the stderr tail of a failure, `$/log` lines, `$/progress` messages, provider error messages, build output and the build progress line. The stderr tail shown on failure MUST be at most 4 KiB, as the provider wrote it. The host log MUST hold a structured record of the text and its byte count. No text is scanned, masked or replaced: the generic credential filter and the value replacement are gone (ADR-0026, cut 9). A test MUST show that each sink holds the text as written, cut at its limit, on success, on failure and on cancellation.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: one over-limit witness for each independent path that applies a cap, whatever way the text is cut. `$/log` and provider error messages both keep a 4 KiB prefix but apply their caps at separate call sites, so each has its own witness. The `$/log` witness also checks the structured byte count and the forward to the MCP sink. The progress message, the stderr tail and build output each have their own. One witness per kind cuts a multi-byte UTF-8 character at its limit. The success, failure and cancellation paths stay as separate cases where a sink is fed differently. The full listing of sinks and their limits is checked once statically, not by running every sink through every outcome.
- **FR-074**: Discovery and inspection MUST be inert: reading a manifest gives a provider no authority to install, download, build, warm or run anything. Providers come only from installed plugins, and from `providers.manifests` in the user's `benchhand.toml` (spec 009 FR-061). A location that only a project's `providers.manifests` names stays unstarted: that entry adds nothing and gives `settings.provider_unauthorized` (spec 009 FR-061). A hook that no runnable provider serves, while a project's `providers.manifests` names a location, MUST report UNKNOWN with `infra.provider.unauthorized`. Its finding names each such location and its reason, and its fix is to add the location to the user's `providers.manifests`. Spec 009's loader hands discovery the runnable locations and the selection: the names of `providers.select`, or no selection when no file sets it (spec 009 FR-061). Discovery applies it after precedence (FR-043), by the registered manifest's name. An unselected provider is inert: it is not warmed (FR-036), built or started, and its `[cli]` entries are not mounted. A hook that only an unselected provider serves reports UNKNOWN with `provider.unselected`; its finding names the provider by its manifest name, and its fix is to add the name to `providers.select` in the project's `benchhand.toml`. The inspection lists each unselected provider with that reason. Loading that list starts nothing: the host reads no manifest at a listed location, and installs, downloads, builds and starts nothing for it. At launch the host MUST check each runnable location as written: a location whose written path, with its `..` parts collapsed, lies outside its configured root or is the root itself MUST be refused, starting nothing. A path that climbs out and comes back in is checked where it ends. A link is then followed, even to a target outside the root, and two listings of one manifest file count as one by its real path (FR-043). The no-write rule of FR-053 binds provider code, and the host enforces no sandbox (A-12). Neither a protocol trust step nor a flow gate is the authorization (ADR-0003; ADR-0026).
- **FR-075**: Every wait outside a hook's deadline MUST be bounded and cancellable: one environment build, the wait for another server's build lock, each pinned-file download in time and in bytes, and the number of builds that run at once. The queues in front of those caps MUST be bounded too. The builds that wait for the pool hold one entry per environment key, so a second caller for a key joins the waiting entry. That build queue holds at most its key bound across all providers, default 16 distinct keys (registry entry `providers.build_queue_keys`; ceiling 256). The requests that wait for a provider, for a free `maxInFlight` slot or for its environment's build, number at most its queue bound for that provider, default 64 (registry entry `providers.request_queue_length`; ceiling 1,024). A request past either bound, a full build queue or a full provider queue, MUST fail at once with the host diagnostic `provider-busy`, and the host sends it nothing. A waiting request that its caller cancels MUST leave the queue at once, with nothing sent to the provider. Cancelling one waiter MUST NOT cancel a build that other callers still wait on. A bound that passes MUST fail the build with `provider-environment-failed`, end the build's processes, remove its partial files and leave its warm-up state `stopped`. Process termination MUST NOT wait on a protocol write, a progress callback or a build tool's output (security review S6, CWE-400). Each bound and each host timer, apart from the protocol's fixed cancel grace and post-`exit` wait (FR-020, FR-022), is a named entry in spec 009's limit registry (ADR-0024). Each number in this FR is a default. The entry's ceiling is the non-tunable maximum: the user's file and `--limit` can raise a value up to it (spec 009 FR-072), and a project's file follows plain precedence within it (spec 009 FR-074). Research R9 lists the defaults and ceilings.
- **FR-076**: The environment builder MUST find `uv` once, at the server's start, and install from the manifest's lock when it names one, where `uv` checks the hashes, and otherwise follow FR-030's dependency resolution. Every built-in provider MUST ship a lock (FR-034). It MUST run its tools as argument lists, never through a shell. A failure MUST fail the build with `provider-environment-failed` and a finding that names the manifest (spec 005's plan, M19). (ADR-0026.)

### Key Entities

- **Provider**: A separate program that serves one or more hook kinds over the protocol, in its own environment.
- **Provider manifest**: The `benchhand-provider.toml` file of a provider. It holds the provider's name, version, protocol range, kinds, hooks, residency, command, deadlines, environment, external needs and CLI entries. The host reads it before it starts anything.
- **Provider host**: The part of the server that finds, starts, negotiates with, calls, times, cancels and stops providers, and checks their messages and artifacts.
- **Provider runtime**: The package that a provider is built on. It covers the provider's side of the protocol.
- **Connection**: One provider process and its protocol session, from `initialize` to `exit`. It holds the negotiated version, hooks, features and limits, the code digest and the requests in flight.
- **Hook**: One request method, `<kind>/<id>`, that a provider declares and the host may call.
- **Environment**: The interpreter and packages that a provider runs in. Its kind is `uv`, `freecad` or `system`. A `uv` environment is keyed by its resolved dependency set.
- **Resident provider**: A provider that stays up for the whole session and is restarted at most once.
- **Artifact**: A file that a result lists, with its path under `outDir`, media type, role, size and sha256.
- **Coverage**: A result's pass, fail or UNKNOWN, with a reason when it is UNKNOWN.
- **Code digest**: The digest of a provider's code, computed once per process and reported in `initialize`.
- **Host diagnostic**: A named failure that the host raises, such as `provider-timeout`, and that no message carries.
- **Conformance kit**: Two test halves. The provider half is a fake host that judges a provider, and the host half is a fake provider that judges the host.
- **Provider-backed job**: A spec 004 job whose work is one provider request on a connection that the host keeps open.
- **Provider subcommand**: A `benchhand <provider> <name>` command that a manifest declares and the `cli/run` hook serves. Its access is `read` or `admin`, and it never writes the design record.
- **Pinned upstream file**: A file, such as a GPL tool, that a manifest lists with its URL and sha256, and that the environment builder downloads and checks.
- **Provider settings**: The provider list, the selection (`select`, the provider names a file narrows to) and the deadline overrides of `benchhand.toml`, `Provider.Settings.ProviderSettings`, which spec 009 composes (plan fix S7).
- **Provider report**: For one call, each provider it used, with its manifest name and version, its code digest when reported and whether it started for the call, and the settings and manifest files read (`ProviderUse`, FR-066; plan fix S7).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every built-in provider and the reference provider pass every case of the kit's provider half, or the case doesn't apply, in 100% of CI runs.
- **SC-002**: For each fault in the kit's host half, the host reaches the reaction that the protocol states, and the server stays up. Each reaction has the trigger the protocol gives it: a malformed frame, stray bytes on standard output and an exit in the middle of a request are handled when the host detects them (FR-003, FR-023); a hang on `initialize` or on a hook, when its timer ends (FR-019, FR-020); an ignored cancel, when the cancel grace period ends (FR-020, FR-021).
  *Amended 2026-12-20 (bhn-92cn8).* The earlier text allowed the fault's timer plus 1 s. The timers are the protocol's and stay, and a fault with no timer has none added; the 1 s was an estimate of the host's own overhead, and no duration beyond the protocol's timers is part of the criterion.
- **SC-003**: When the server is killed outright with a hung provider that has a child process, zero processes of that provider's group are still running once the supervisor's TERM, grace period and KILL of FR-024 have run, in one run with a real SIGKILL and the whole-group check.
  *Amended 2026-12-20 (bhn-92cn8).* The earlier text looked 10 s after the kill. The supervisor's grace period is the timer; the 10 s was an estimate of how long the cleanup takes.
  *Amended 2026-12-20 (bead `bhn-4ryy0`, owner decision).* One run, not 20 runs.
- **SC-004**: Two providers whose pinned dependencies conflict both answer in one session, and each reports its own pinned version.
- **SC-005**: Two providers with equal resolved dependency sets cause exactly one environment build.
- **SC-006**: A cold start that builds several environments answers its first response without waiting for any warm-up build, and runs the builds at the same time, up to the pool bound (FR-036, FR-075), so warm-up takes about the slowest single build and not the sum. A test shows it with a gated builder: every missing build is in flight at once while the start has already returned. No wall-clock duration is asserted.
  *Amended 2026-12-20 (bhn-i4rs0).* The earlier text bounded warm-up completion at the slowest single build plus 20% and measured the first response time.
- **SC-007**: Over five or more requests, a provider process computes its code digest exactly once, and a resident provider process starts exactly once.
- **SC-008**: A hook with no provider, with a provider that is unavailable or with an environment that failed gives UNKNOWN coverage in 100% of cases, and never a pass.
- **SC-009**: Inspecting the manifests of every installed provider starts zero provider processes.
- **SC-010**: Cancelling a provider-backed job sends `$/cancelRequest` for its request and ends the job `cancelled`, both when the provider honours the cancel and when it ignores it. The provider's reply during the cancel grace period ends the request with no kill, and with no reply the host kills the provider's process group when the grace period ends (FR-020, FR-049). The job is `cancelled` once the answer is written and the work is reaped, which follows the reply or the kill; the grace period times the reply and the kill, not the job's status.
  *Amended 2026-12-20 (bhn-92cn8).* The earlier text said "within the cancel grace period plus 1 s" for both. The grace period is the protocol's timer and stays, for the reply and the kill; the 1 s was an estimate of the host's own overhead, and no duration for the job's status is part of the criterion.
- **SC-011**: A provider that is written without the runtime package passes the same kit cases as the reference provider.
- **SC-012**: A message that breaks the schema, in either direction, is refused with its schema path in 100% of the kit's invalid examples.
- **SC-013**: Every provider subcommand of the built-in providers leaves the design record, the sealed output, the releases and the flow state byte for byte unchanged.
- **SC-014**: A pinned upstream file whose bytes differ from its manifest sha256 is refused in 100% of builds, and its provider's hooks report UNKNOWN.

## Assumptions

- **A-1**: This spec covers both sides of the protocol: the runtime package that providers use and the provider host in the server. The provider host lands in Phase 4, beside the runtime it speaks to (owner, clarify 2026-11-28). Spec 011 FR-019 still lists the provider host under `no-phase`, and FR-067 removes it.
- **A-2**: The platform is POSIX: macOS and Linux natively, and Windows through the container (owner, clarify 2026-11-28). This matches the job service (spec 004 A-12) and the contract's POSIX absolute paths (`AbsPath`).
- **A-3**: Environments live in a cache for each user, outside every project, and are shared across projects. No tool lists or deletes them (catalogue, `clean_envs.py` retired).
- **A-4**: The environment for a provider is the fixed default set of inherited names, the names in `providers.env_passthrough` and the `BENCHHAND_*` variables, plus the runtime variables the host sets itself (FR-002 gives the list). No secret is passed by default (Constitution X).
- **A-5**: A `$/progress` for an id that isn't in flight, or one whose fraction decreases, is dropped and logged. The protocol says such a notification must not be sent, but doesn't say how the host reacts.
- **A-6**: A provider that isn't resident is started when it is first needed and shut down once it is idle and the work that needed it has ended. It isn't kept warm between jobs.
- **A-7**: A name collision between providers keeps the built-in provider, then the one listed in `benchhand.toml`, then the one a package registers, and refuses the rest with a finding. A tie inside the winning class refuses every tied provider (FR-043). Two `cli` entries of one provider can't share a name (FR-053), and a provider can't take a core command's name (spec 009 FR-053).
- **A-8**: Building an environment doesn't count against a hook's deadline. FR-075 bounds it instead. A tool whose call could wait on a build for more than about 30 s returns a job handle, as any long call does.
- **A-9**: The host verifies artifacts and hands them over. Who moves them into the record or the object store is the catalogue's open question `artifact-placement`, which the project owner decides. Spec 003 leaves it out of scope too, so neither spec decides it.
- **A-10**: Spec 009 owns `benchhand.toml` (its FR-061 and FR-062). This spec defines `Provider.Settings.ProviderSettings`, the provider list and the deadline overrides, which spec 009 composes as the `providers` table (plan fix S4; ledger 009-M5).
- **A-11**: The prior work is the starting point for the runtime package and the provider half of the kit. It is rebased onto `main`, and its behaviour is kept where it matches the contract. The Rust echo provider isn't merged, not even under `research/`, because the constitution rules out Rust in the product (ADR-0012; plan fix S6, research R19).
- **A-12**: The protocol is not a security boundary (ADR-0003). A provider's declared needs, such as the network, are reported and checked for presence, and not enforced.
- **A-13**: Spec 011 owns the tool descriptors and the middleware chain: validation, policy, audit, provenance, cache and telemetry. This spec owns no MCP tool. Its one command surface, the provider subcommand mount, is described by descriptors under spec 011's rules (FR-053, FR-070).
- **A-14**: Dependencies:
  - spec 004, for the job lifecycle and its `JobWork` seam, whose work here is one provider request;
  - spec 011, for the tool descriptors, the chain and the provenance stamp;
  - the project owner, for the open question `artifact-placement`, which no spec owns;
  - spec 005, for the manifest's FreeCAD addon shape and its `HttpsUrl` type;
  - item 25, for the doctor report;
  - item 24, for the MCP job handle and logging;
  - item 28, for the FreeCAD environment;
  - item 29, for the kernel hooks;
  - item 30, for the resident kernel and its ADR.
- **A-15**: A `cli` entry's access defaults to `read` when the manifest doesn't give it. The mount has one descriptor for each access, `read` and `admin`, so that spec 011's descriptor fields stay fixed while providers add entries. This follows from the owner's answer and spec 011 FR-002. The plan confirms it.
- **A-16**: The pinned upstream files stay current through repo tooling outside this spec: Renovate regex managers, a `just pins-refresh` recipe that recomputes each sha256, and a CI check that fails on a stale hash (owner, 2026-11-28; bead filed). The owner signs off before a container image that fetches AGPL code ships (RULE-44).
