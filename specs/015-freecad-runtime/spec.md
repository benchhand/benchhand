<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Feature Specification: FreeCAD runtime

**Feature Branch**: `specs/015-freecad-runtime`

**Created**: 2026-12-03

**Status**: Draft

**Owner's spec list**: item 28, "FreeCAD runtime"

**Capabilities**: `freecad-runtime` (planned, Phase 4), and the runtime half of `freecad-environment-pins` (contract built by spec 005)

**Input**: User description: "FreeCAD runtime: find FreeCAD (FREECADCMD, PATH, the macOS bundle, an AppImage, the managed directory), install a supported version with consent from freecad-versions.toml, refuse a version that isn't on the list with a fix, and run freecadcmd jobs. A compatibility suite qualifies each new FreeCAD release in CI." The provider host, its environments and its CLI mount are spec 010's, and this spec builds on them.

## Current state

**On `main`:**

- **No FreeCAD code.** No `providers/` folder, no FreeCAD lookup, no `freecad-versions.toml`, no managed download and no job runner exist. `packages/benchhand-provider` holds only a docstring, and `benchhand-core` has no provider host (spec 010's current state).
- **The manifest contract.** `contracts/provider/manifest.tsp`, at 1.2.1, has the `freecad` environment kind with optional `addons` (an https url and a full 40-hex commit each), an optional `lock` (a path inside the provider package and its sha256) and optional pinned `files`. Its example `cad-app-freecad` provider runs `freecadcmd` with the `cad-app` hooks `drawing` and `unfold`. Spec 005 owns these shapes (005 FR-031, FR-032).
- **The protocol contract.** `contracts/provider/protocol.tsp`, at 1.2.0, lists the `cad-app` hooks `drawing`, `assembly`, `fem` and `unfold`. Their params and results are placeholders on the hook base. Their bodies belong to the specs that use them.
- **The env contracts.** `contracts/env/doctor.tsp` and `contracts/env/setup.tsp` (0.1.0, provisional, spec 009) already name a `freecad` doctor check owned by `freecad-runtime`, a `freecad.download` setup step with its own consent, a `freecad.addons` step and the `needs_freecad` flag.
- **CI.** The workflow notes that jobs with real kernels and FreeCAD get their own job once they exist. None exists.

**Prior work, not merged.** A local branch, tip `aa7591cda002ac1d376b3a49cc99d191bab3e717` (13 commits, `docs/phases/phase-0-1.md:54`), holds:

- three contracts at 0.1.0: `env/freecad-versions` (versions with status, platforms, archive kind, url and sha256), `env/freecad-probe` (a verdict, the executable, where it was found, the version, its listed status, the modules imported and findings) and `env/freecad-install`;
- a `freecad-versions.toml` with 1.1.4 from FreeCAD's release checksums;
- the lookup, the managed download with staging and extraction caps, and the compatibility probe, all in `benchhand-core`, with tests.

It predates specs 009 and 010. It installs on macOS under the user cache folder, which design plan D5 doesn't name, and puts the runtime in the core rather than behind spec 010's locator seam. It is the behavioural starting point. It is rebased and kept where it matches this spec (Constitution VIII).

## Clarifications

### Session 2026-12-03

The owner chose the recommended answer to each of the five questions.

- Q: Who installs a FreeCAD provider's addons and locked packages, when, and where? → A: This spec does, as part of the `freecad` environment build, not in `setup`. They go into a disposable folder for each environment key, outside every FreeCAD install and the user's own FreeCAD folders. The lock check and the hash-pinned install follow spec 010's builder policy. Spec 009 drops its `freecad.addons` setup step, and spec 010's FR-032 hands this install to this spec (FR-020 to FR-024, FR-041, A-11).
- Q: Which FreeCAD does the lookup select when several are present? → A: A set `FREECADCMD` always wins and never falls back. Otherwise the lookup searches the managed folder, PATH, the macOS bundle and the AppImage location, in that order, and selects the first supported or deprecated candidate. When none qualifies, it reports the first one it found (FR-005, FR-006, FR-042).
- Q: Does each FreeCAD hook call run in a fresh FreeCAD process? → A: Yes. Each hook call starts its own headless FreeCAD job under the provider's process group, using the result-file rules of FR-028 to FR-030. The provider process isn't resident (FR-027, FR-043).
- Q: What does the compatibility suite cover, and who owns its golden cases? → A: This spec owns the suite's harness and its base cases: a headless start, the version read, the imports Part, TechDraw and Assembly, and the TechDraw templates. Each hook's spec adds its golden case as the hook lands. FEM isn't in the FreeCAD suite, because FEA runs in `solver-calculix` (CAD-libraries D-18) (FR-039, FR-045).
- Q: Where does the managed FreeCAD go on macOS? → A: In the platform's user data folder for benchhand, under `freecad/<version>`. That is D5's path on Linux, honouring `XDG_DATA_HOME`, and the Application Support folder on macOS. One override variable replaces the folder for a shared or read-only home (FR-014, FR-044).

### Session 2026-12-03 (plan)

- Q: Which platforms does this spec support? → A: macOS on Apple silicon and Linux on x86_64 and aarch64. No Intel Mac. Windows becomes a future spec (owner, Inbox `msg_01M8XRGYKAXW7Y7SAYNHHVGH3R`; FR-004).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - benchhand finds a supported FreeCAD, and refuses any other with a fix (Priority: P1)

A user has FreeCAD installed, or doesn't. benchhand looks in a fixed set of places, reads the version of each FreeCAD it finds, and judges it against the shipped supported-version list. Spec 010's host runs a FreeCAD provider only under a supported FreeCAD that this lookup returns. Spec 009's doctor check reports what the same lookup selected.

**Why this priority**: Drawings, assembly solve and motion all run in FreeCAD (CAD-libraries D-18). The prototype required one version, installed by hand, and failed late. ADR-0005 makes the version explicit.

**Independent Test**: Build fixture machines with stand-in executables that report a version. Run the lookup on each of these:

- no FreeCAD;
- a supported one in each searched place;
- a deprecated one, and a removed one;
- an unlisted one, with and without `--allow-unsupported`;
- a `FREECADCMD` that names a missing or non-executable file.

Check the selected executable, its status and the fix.

**Acceptance Scenarios**:

1. **Given** no FreeCAD in any searched place, **When** the lookup runs, **Then** it returns no interpreter and a reason whose fix names `benchhand setup`, and it starts no provider and uses no network.
2. **Given** a supported FreeCAD, **When** the lookup runs, **Then** it returns that executable, where it was found and its version.
3. **Given** a removed or unlisted version and no `--allow-unsupported`, **When** the lookup runs, **Then** it refuses the version with a fix that names the supported versions and the managed download.
4. **Given** an unlisted version with `--allow-unsupported`, **When** a FreeCAD hook runs, **Then** its coverage is UNKNOWN, never PASS.
5. **Given** `FREECADCMD` names a file that is missing or can't run, **When** the lookup runs, **Then** it refuses that setting by name and doesn't fall back to another place.

---

### User Story 2 - A FreeCAD job runs headless, ends cleanly and gives a result for this run only (Priority: P1)

A FreeCAD provider hook, such as a drawing or an assembly solve, does its work in a headless FreeCAD. The job writes its result atomically and tags it with the run's id. The runtime reads only a complete result of this run, stops the job at its deadline, and leaves no FreeCAD process behind.

**Why this priority**: The prototype's FreeCAD runs hung, left child processes and read results of earlier runs. This is the runner the plan redesigns from `freecad_runtime.py` (design plan §8).

**Independent Test**: Port the prototype's runner tests (`reference/skills/cad-motion/tests/test_freecad_assembly.py`) against stand-in FreeCAD jobs:

- one that writes a valid result and lingers;
- one that exits right after the first read;
- one that leaves a partial result;
- one that writes a result with another run id;
- one that never ends.

**Acceptance Scenarios**:

1. **Given** a job that writes a valid result and then lingers, **When** it runs, **Then** the runtime returns that result and ends the job's whole process group.
2. **Given** a job that leaves a partial or a stale result, **When** it ends, **Then** the result is refused, and the hook fails with a finding instead of a pass.
3. **Given** a job that passes its deadline, **When** the deadline comes, **Then** the job and its children are stopped, and the hook reports a timeout finding.
4. **Given** a job interrupted while it writes its result, **When** the runtime looks, **Then** no partial file exists at the result path.

---

### User Story 3 - setup installs a supported FreeCAD, with consent, safely (Priority: P2)

A user without FreeCAD runs `benchhand setup` and agrees to the download. Spec 009 plans the step and asks for consent. This spec's download step fetches the supported version for the platform and checks its sha256. It extracts the archive in its staging folder and publishes it atomically into the managed folder.

**Why this priority**: The managed install removes the prototype's manual step (ADR-0005, D5). Spec 009's swap bead `bhn-unr7` waits on it.

**Independent Test**: Run the step against a controlled local transport for each of these:

- a good archive, and one whose digest doesn't match;
- an archive with an escaping member name;
- an oversize transfer, and an expansion past the cap;
- an interrupted publication over an existing working install.

**Acceptance Scenarios**:

1. **Given** consent and a good archive, **When** the step runs, **Then** the version is installed into its own folder and the lookup then finds it as `managed`.
2. **Given** a sha256 mismatch, **When** the step runs, **Then** nothing is unpacked and no usable FreeCAD comes from that download.
3. **Given** an archive with an escaping member, or an expansion past the cap, **When** the step runs, **Then** it refuses and writes nothing outside the managed folder.
4. **Given** an interrupted publication, **When** the lookup runs afterwards, **Then** the earlier working install is found unchanged.

---

### User Story 4 - A FreeCAD provider runs with its addons and their Python dependencies pinned (Priority: P2)

A provider's manifest lists addons at full commit ids and a hashed lock of their pure-Python dependencies, as SheetMetal needs networkx. Before the provider runs, the runtime installs each addon at its commit, checks the commit archive's SHA-256 against the lock, installs the locked packages, and makes them visible only to that provider's FreeCAD.

**Why this priority**: Sheet-metal unfold (list item 34) and the part-source generators need addons (CAD-libraries D-44, D-45). Spec 005 handed this spec the commit check (plan M19).

**Independent Test**: Build a FreeCAD environment for a synthetic provider with two addons served as commit archives by a local fixture server, and a lock. Then serve one archive with other bytes, and change one byte of the lock.

**Acceptance Scenarios**:

1. **Given** addons at their pinned commits and a matching lock, **When** the environment is built, **Then** the provider's FreeCAD imports the addons and the locked packages.
2. **Given** an addon archive whose SHA-256 differs from the lock's, **When** the environment is built, **Then** it fails with `provider-environment-failed`, and the provider's hooks report UNKNOWN.
3. **Given** any build, **When** it ends, **Then** neither the FreeCAD install nor the user's own FreeCAD settings and addon folder has changed.

---

### User Story 5 - A user probes FreeCAD from the CLI (Priority: P3)

`benchhand freecad probe` runs the found FreeCAD headless and reports whether benchhand can use it: the version, its listed status, where it was found and whether each module benchhand needs imports.

**Why this priority**: It is the diagnostic behind a failed doctor check and the first user of spec 010's CLI mount (010 User Story 8).

**Independent Test**: Run the subcommand with a stand-in FreeCAD that reports a supported version and imports every module, then with one module failing, then with no FreeCAD.

**Acceptance Scenarios**:

1. **Given** a supported FreeCAD whose modules import, **When** the probe runs, **Then** its verdict is `supported` and it exits 0.
2. **Given** a module that fails to import, **When** the probe runs, **Then** its verdict is `unsupported`, naming the module, and it exits non-zero.
3. **Given** any probe run, **When** it ends, **Then** the design record, sealed output, releases and flow state are byte for byte unchanged.

---

### User Story 6 - A maintainer qualifies a new FreeCAD release in CI (Priority: P3)

A new FreeCAD release comes out. A maintainer adds it to the list as a candidate, and CI runs the compatibility suite against it on each supported platform. If the suite passes, the entry becomes `supported` and ships in a release. An older version moves to `deprecated` and later `removed`.

**Why this priority**: Qualification is a release task, not something users run (design plan §8). It keeps the list honest.

**Independent Test**: Run the suite against the supported version and against a stand-in that fails one import. Then run the list check against a list with a duplicate platform and one with a `supported` entry lacking a sha256.

**Acceptance Scenarios**:

1. **Given** the shipped list, **When** CI runs, **Then** every `supported` entry has passed the suite on each platform it lists.
2. **Given** a candidate that fails a suite case, **When** CI runs, **Then** the entry can't be marked `supported`.

---

### Edge Cases

- Two FreeCADs are installed, an unsupported one on PATH and a supported managed one. The managed one is selected (FR-005).
- A FreeCAD runs but prints no version, or a version that isn't three numbers. It is treated as unlisted.
- Reading a version hangs. The read is stopped at its deadline, and that candidate counts as unreadable.
- An AppImage's mount point is gone once the process ends. Paths a job reports inside the mount are read during the run, not afterwards (prototype `test_preflight.py:592`).
- The managed folder holds a version that the list has since marked `removed`. The lookup refuses it as it refuses any removed version.
- The platform has no download in the list, such as an architecture with no FreeCAD build. The download step isn't offered, and the doctor fix names a manual install of a supported version.
- An addon's archive endpoint is unreachable when the environment is built. The build fails for that provider only, and other providers keep working.
- A FreeCAD job writes outside its output folder. Spec 010's host refuses the unlisted file (010 FR-014).

## Requirements *(mandatory)*

### Functional Requirements

**The supported-version list**

- **FR-001**: benchhand MUST ship `freecad-versions.toml` with each release, validated against a contract under `contracts/env/`. Each entry MUST hold the three-part version, the status `supported`, `deprecated` or `removed`, the release page, and for each platform the archive kind, the url and the sha256 of the archive. A platform MUST appear at most once in an entry. (Source: ADR-0005; design plan D5; ADR-0017.)
- **FR-002**: The list MUST start with FreeCAD 1.1.4 only, as `supported`. (Source: design plan §8, "The list starts with 1.1.4 only".)
- **FR-003**: Status MUST govern use: `supported` is offered for the managed download and accepted on the host; `deprecated` is accepted with a warning and not offered; `removed` stays listed so it can be named, and is refused. (Source: ADR-0005; design plan §8; spec 009 FR-028.)
- **FR-004**: The list MUST cover exactly three platforms: `macos-arm64`, `linux-x86_64` and `linux-aarch64`. An Intel Mac gets no managed download and no CI run. Windows is out of scope (see Out of scope). (Source: owner, Inbox `msg_01M8XRGYKAXW7Y7SAYNHHVGH3R`, 2026-12-03; spec 010 A-2.)

**Lookup and version gating**

- **FR-005**: Unless `FREECADCMD` is set (FR-006), the lookup MUST search, in this order: the managed folder, PATH (`freecadcmd`, `FreeCADCmd`), the macOS app bundle, and a user AppImage location. It MUST select the first candidate whose version is supported or deprecated. It MUST report which place found the selected FreeCAD. (Source: design plan §8; catalogue `freecad-runtime`; prototype `test_preflight.py:449`; owner, clarify 2026-12-03, Q2.)
- **FR-006**: A set `FREECADCMD` MUST take precedence over every other place. When it names a missing or non-executable file, or an unsupported FreeCAD, the lookup MUST refuse it by name and MUST NOT fall back to another place. (Source: prototype `test_preflight.py:508`; owner, clarify 2026-12-03, Q2.)
- **FR-007**: The lookup MUST read each candidate's version by running it headless with a version argument, under a deadline (FR-040). It MUST NOT start a provider or use the network. (Source: spec 009 FR-028, ledger 009-M11, bead `bhn-mfw8`.)
- **FR-008**: The lookup MUST return one of these outcomes:
  - a supported or deprecated FreeCAD, with its executable, place, version and status;
  - a refused FreeCAD, with its version and status, and a fix naming the supported versions and the managed download;
  - no FreeCAD, with a fix naming `benchhand setup`.

  A FreeCAD that is present but unsupported MUST NOT be reported as absent. (Source: ADR-0005; spec 009 FR-028 cases 2 and 3.)
- **FR-009**: With `--allow-unsupported`, an unlisted or unreadable version MUST be usable, and every hook result and probe verdict it gives MUST be UNKNOWN, never PASS. `--allow-unsupported` MUST NOT make a `removed` version usable. (Source: ADR-0005; design plan D5; spec 009 FR-029; Constitution V.)
- **FR-010**: The lookup MUST implement spec 010's `FreeCADPython` locator seam. Spec 010's host then runs a `freecad` provider only under the executable the lookup returns. When the lookup returns none, the host gives the lookup's reason and fix. (Source: spec 010 FR-032; beads `bhn-1jr5`, `bhn-k9ib`.)
- **FR-011**: The lookup MUST be the single source for spec 009's FreeCAD doctor check: the version, the place shown with `~` for the home folder, and the supported versions. (Source: spec 009 FR-028; bead `bhn-mfw8`.)
- **FR-012**: Removed (ADR-0026).

**The managed download**

- **FR-013**: This spec MUST provide the download step that spec 009's `setup` plans and runs. The step MUST take consent as an argument and MUST fetch nothing without it. (Source: spec 009 FR-033; ledger 009-M11; bead `bhn-unr7`.)
- **FR-014**: The step MUST offer only the `supported` versions that have a download for this platform, and MUST install each version into its own folder, `freecad/<version>`, under the managed root. The managed root MUST be the platform's user data folder for benchhand: `~/.local/share/benchhand` on Linux, or `$XDG_DATA_HOME/benchhand` when that is set, and the Application Support folder on macOS (FR-044). (Source: ADR-0005; design plan D5; spec 009 FR-034; owner, clarify 2026-12-03, Q5.)
- **FR-015**: The step MUST check the archive's sha256 against the list before anything is unpacked. A mismatch MUST leave no usable FreeCAD from that download. (Source: ADR-0005; spec 009 FR-034.)
- **FR-016**: The step MUST check the download's sha256 and extract inside its staging folder, as spec 009 FR-068 says: a tar with the stdlib `data` filter, a zip refusing an escaping member name, and extraction stopping at the fixed expanded-bytes and entry caps. It MUST publish the result with one atomic rename. A failed or interrupted step MUST clean up its staging and leave an existing working install as it was. (Source: spec 009 FR-068; ADR-0026.)
- **FR-017**: The step MUST hold spec 009's fixed download bounds of 30 minutes and 2 GiB (`DOWNLOAD_TIMEOUT_S` and `DOWNLOAD_MAX_BYTES` in `benchhand_core.env.limits`) and the fixed extraction caps of 8 GiB expanded and 200,000 entries (spec 009 FR-068). The keys `setup.download_timeout_s`, `setup.download_max_bytes`, `setup.extract_max_bytes` and `setup.extract_max_entries` are retired (security cut S24); earlier text read the two download bounds from the limit registry. Passing a bound MUST fail only this step, with a finding, and clean up. (Source: spec 009 FR-068; ADR-0024, amendment; CWE-400.)
- **FR-018**: The step MUST NOT write into any FreeCAD that it didn't install, and MUST NOT remove a managed version that the user still has. (Source: prior branch `docs/freecad-install.md`, "a system FreeCAD stays as it is".)
- **FR-019**: No MCP tool MAY run the download. Only spec 009's `setup` runs it. (Source: spec 009 FR-031.)

**Addons and their lock**

- **FR-020**: For a `freecad` provider whose manifest lists addons, this spec's part of the `freecad` environment build MUST fetch each addon as the HTTPS archive of its pinned commit. The archive comes from the host's archive endpoint, such as GitHub's codeload tarball for the commit id. Before extracting anything, the build MUST check the archive's SHA-256 against the one the provider's lock records for that url and commit. A mismatch or a missing entry MUST refuse the environment. (Source: spec 005 FR-031 and its M19 handoff, security review S4; CAD-libraries D-45, D-8; owner, clarify 2026-12-03, Q1; lead ruling, 2026-12-03.)
- **FR-021**: The addon fetch MUST use no git. It MUST extract the archive with the standard library, inside its staging folder, as spec 009 FR-068 says. It MUST be bounded in time and bytes (FR-040). An addon whose host has no archive endpoint for a commit can't be pinned, and is a stated limit. (Source: CWE-22, CWE-400; lead ruling, 2026-12-03; ADR-0026.)
- **FR-022**: This spec's part of the `freecad` environment build MUST install the packages in a provider's `lock`. It MUST install them only when the lock's bytes match its sha256, and only as hash-pinned packages, under spec 010's builder policy. (Source: spec 005 FR-032 and its Phase 4 note; spec 010 FR-076; owner, clarify 2026-12-03, Q1.)
- **FR-023**: The addons and the locked packages MUST be visible only to the FreeCAD process of the provider that declared them. They MUST be installed into a disposable folder for the environment key (FR-024), outside every FreeCAD install, and outside the user's own FreeCAD settings and addon folder. (Source: ADR-0013, "each provider runs in its own environment"; FR-018; spec 010 FR-034; owner, clarify 2026-12-03, Q1.)
- **FR-024**: The environment key of a `freecad` provider MUST cover the FreeCAD version and platform, each addon's url and commit, the lock's sha256 and each pinned file's sha256. Providers with equal keys MAY share an environment. A changed key MUST rebuild. (Source: spec 010 FR-030, FR-039; owner, clarify 2026-12-03, Q1.)
- **FR-025**: A failed addon or lock install MUST give `provider-environment-failed` for that provider, its hooks MUST report UNKNOWN, and the other providers MUST keep working. (Source: spec 010 FR-035; RULE-05 as spec 010 cites it.)

**The FreeCAD provider and the job runner**

- **FR-026**: benchhand MUST ship a built-in `cad-app` provider whose environment kind is `freecad`. It runs under the FreeCAD Python that the lookup returns and speaks spec 010's provider protocol. (Source: design plan §6, §8; ADR-0006; ADR-0013.)
- **FR-027**: The provider MUST offer a job runner to its hooks. Each hook call MUST run its FreeCAD work as its own headless FreeCAD job: a fresh child process of the provider, in a process group of its own (FR-047), with a job spec and a result path, under the hook's deadline. (Source: design plan §8, "the freecadcmd job runner, redesigned from freecad_runtime.py"; owner, clarify 2026-12-03, Q3.)
- **FR-028**: A job MUST write its result atomically, so that no partial file ever appears at the result path. (Source: prototype `test_freecad_assembly.py:108`.)
- **FR-029**: The runner MUST accept only a complete result that carries this run's id, and MUST read the result again after the job exits, so that a job ending between two reads isn't lost. A stale, partial or invalid result MUST fail the hook with a finding. (Source: prototype `test_freecad_assembly.py:31`, `:99`, `:103`.)
- **FR-030**: The runner MUST return as soon as a valid result exists, and MUST end the job's own process group, including a child that lingers. It MUST NOT signal the provider's process group, so the provider and its other calls keep running. (Source: prototype `test_freecad_assembly.py:44`; spec 010 FR-024; review round 1, P1.)
- **FR-031**: A job past its deadline, or cancelled, MUST be stopped with its process group, and the hook MUST answer with spec 010's timeout or cancel outcome. (Source: spec 010 FR-018 to FR-022; Constitution V.)
- **FR-032**: The hook bodies of `cad-app` (`drawing`, `assembly`, `fem`, `unfold`) and their params and results MUST NOT be defined here. This spec gives them the runner and the environment. (Source: spec 010 FR-063; capability `sheet-metal-unfold`; design plan §6.)
- **FR-033**: The provider MUST report FreeCAD's version and each addon's url and commit once per process, as the runtime report of its `initialize` result. The host keeps it per process, as it keeps the code digest, so spec 011's provenance stamp carries it. (Source: spec 011 FR-049 as spec 010 FR-029 cites it; CAD-libraries D-20; lead ruling D2, 2026-12-03.)
- **FR-034**: The host and the core MUST NOT import FreeCAD or the provider's code. Only the provider process imports FreeCAD. (Source: Constitution III; spec 010 FR-040.)
- **FR-035**: Text from FreeCAD, its jobs and the addon fetch MUST reach a sink only through spec 010's disclosure filter. (Source: spec 010 FR-073; Constitution X.)

**The probe subcommand**

- **FR-036**: The FreeCAD provider's manifest MUST declare the `probe` subcommand with access `read`, mounted by spec 010 as `benchhand freecad probe`. It is described by spec 011 descriptors through spec 010's mount. (Source: design plan §7; spec 010 FR-051 to FR-054, A-13, A-15; spec 011.)
- **FR-037**: When the FreeCAD provider starts, the probe MUST report these facts:
  - a verdict: `supported`, `deprecated`, `unsupported` or `unknown`;
  - the executable, the place, the version and its listed status;
  - whether each needed module imported.

  `supported` and `deprecated` MUST need a clean exit and every needed module imported, not only a listed version. `unsupported` there means a module failed to import or FreeCAD exited non-zero. Its report MUST have one source in `contracts/`. (Source: ADR-0005, ADR-0017, Constitution V and the prior branch's `env/freecad-probe`.)

  A missing or refused FreeCAD gets no probe report, because spec 010's host starts the provider only under a FreeCAD the lookup selects. The probe's answer MUST then be the lookup's refusal. The mount prints it as its `infra.provider.*` finding with the fix. (Source: spec 010 FR-032; lead ruling D3, 2026-12-03.)
- **FR-038**: The probe MUST leave the design record, sealed output, releases and flow state byte for byte unchanged. (Source: spec 010 FR-051 to FR-054, SC-013.)

**Qualifying a new version**

- **FR-039**: CI MUST run a compatibility suite against each `supported` entry on each platform it lists. This spec owns the suite's harness and its base cases:

  - a headless start and the version read;
  - the imports Part, TechDraw and Assembly;
  - the TechDraw templates.

  The suite holds no FEM case (FR-045). A version that fails MUST NOT be marked `supported`. A CI check MUST refuse a `supported` entry that hasn't passed, with the evidence rule of FR-049. (Source: ADR-0005; design plan §8; Constitution IX; owner, clarify 2026-12-03, Q4.)

**Limits**

- **FR-040**: This spec's bounds MUST be entries in spec 009's limit registry, within plain precedence (ADR-0024, amendment). The defaults are estimates, to be measured when the runtime lands:

  | Entry | Default | Ceiling |
  |---|---|---|
  | `freecad.version_read_timeout_s` | 15 s | 240 s |
  | `freecad.probe_timeout_s` | 120 s | 1,920 s |
  | `freecad.addon_fetch_timeout_s` | 600 s | 9,600 s |
  | `freecad.addon_fetch_max_bytes` | 512 MiB | 8 GiB |

  The `freecad` table joins the config contract as a minor version (spec 009 FR-062). Hook deadlines stay spec 010's. (Source: ADR-0024 decisions 2 and 7; ADR-0026.)

**Added at clarify (2026-12-03)**

- **FR-041**: Installing a FreeCAD provider's addons and locked packages MUST be part of that provider's `freecad` environment build, run when the environment is warmed or first needed, as spec 010 builds any environment. It MUST NOT be a step of spec 009's `setup` plan, and it needs no consent of its own. A failure follows FR-025. (Source: owner, clarify 2026-12-03, Q1; spec 010 FR-036, FR-071.)
- **FR-042**: When no candidate is supported or deprecated, the lookup MUST report the first candidate it found, in the FR-005 order, with its version and status, so that the doctor fix names that version. (Source: owner, clarify 2026-12-03, Q2; spec 009 FR-028 case 3.)
- **FR-043**: The FreeCAD provider MUST NOT be declared resident. A crash of one hook's FreeCAD job MUST fail only that hook, and MUST NOT count as a crash of the provider process under spec 010's restart rule. (Source: owner, clarify 2026-12-03, Q3; spec 010 FR-026 to FR-028, A-6.)
- **FR-044**: One environment variable MUST be able to replace the managed root, for a shared or read-only home. (Source: owner, clarify 2026-12-03, Q5; prior branch `docs/freecad-install.md`.)
- **FR-045**: The spec of each hook that runs in FreeCAD MUST add its golden case to the compatibility suite when that hook lands: drawings, assembly solve and motion, and sheet-metal unfold. After that, FR-039's refusal MUST cover a failed golden case as well. The FreeCAD suite holds no FEM case, because FEA runs in `solver-calculix`. (Source: owner, clarify 2026-12-03, Q4; CAD-libraries D-18.)
- **FR-046**: The lock of a built-in FreeCAD provider MUST hold the addons' packages and the provider's own, each pinned by hash. Its wheels MUST match the Python ABI of the FreeCAD it runs under: `cp311` for FreeCAD 1.1.4. When FreeCAD's bundled Python has another ABI, the environment build MUST refuse with one finding that names both ABIs. (Source: spec 005 FR-032; lead ruling D1, 2026-12-03.)

**Added at review round 1 (2026-12-03)**

- **FR-047**: Each FreeCAD job MUST start in a process group of its own, so that the runner can end one job without touching the provider or a sibling call. The job MUST end its own group when the provider goes away. It watches a pipe from the provider, and the pipe's end-of-file means the provider is gone. On shutdown the provider MUST end every running job's group before it exits. Spec 010 FR-024 MUST still hold for these descendants, and this spec depends on spec 010 for that (A-12). (Source: review round 1, P1; spec 010 FR-024; owner, clarify 2026-12-03, Q3.)
- **FR-048**: The job spec and the job result that pass between the runner and the FreeCAD job MUST be published contracts under `contracts/`, with generated bindings (ADR-0017). Each carries the hook's params or result as the owning hook spec's contract, by reference. (Source: ADR-0017; review round 1, P2.)
- **FR-049**: A qualification run MUST record its evidence per platform, keyed by the FreeCAD archive's SHA-256, the host runtime's code digest, the provider's lock SHA-256 and the suite revision. The CI check of FR-039 MUST require evidence for the candidate's key on every listed platform, so a pass for an older runtime, lock or suite doesn't count. A change to any of the four inputs MUST trigger qualification. (Source: review round 1, P1; ADR-0005.)
- **FR-050**: Spec 011's provenance stamp MUST carry the runtime report of FR-033 for each provider that sent one: the runtime's name and version, and each addon's url and commit. This needs a minor change to spec 011's `tool/provenance` contract, and this spec depends on spec 011 for it (A-12). (Source: CAD-libraries D-20; lead ruling D2; review round 1, P1.)

**Added at review round 2 (2026-12-03)**

- **FR-051**: The runner MUST start each job through a watchdog outside FreeCAD: a small program in `providers/freecad` that imports nothing from FreeCAD. The watchdog leads the job's process group and session, holds the read end of the provider's pipe from before FreeCAD starts, and then starts `freecadcmd` in its own group. At the pipe's end-of-file it MUST end the whole group, whether FreeCAD has reached `job_main.py` or not. (Source: review round 2, P1; FR-047.)
- **FR-052**: `FreeCADPython.find()` MUST return the selection's status with the executable: `supported`, `deprecated` or `unlisted`. The status MUST reach every public path of that FreeCAD, which are the hook results and the probe. Under `unlisted`, each hook result and probe verdict MUST be UNKNOWN, even when the job succeeds. Spec 010's host MUST apply this downgrade, and the provider only reports. The host MUST fail closed: a missing or unknown status counts as `unlisted`. This is spec 010's task `bhn-dfpt` (A-12). (Source: FR-009; review round 2, P1; lead ruling, 2026-12-03.)
- **FR-053**: The determinism rule of spec 011's stamps MUST cover the runtime report: two calls with the same arguments, input bytes and provider code, and the same runtime report, give equal stamps, and a different FreeCAD version or addon commit gives a different stamp. This is part of spec 011's request `bhn-jo67` (A-12). (Source: spec 011 FR-050; review round 2, P2.)

### Key Entities

- **Supported-version list**: the shipped `freecad-versions.toml`; entries of version, status, release page and per-platform downloads.
- **FreeCAD candidate**: an executable found at one place in the lookup, with its version when read.
- **Lookup result**: the selected FreeCAD with its place, version and status, or a refusal or absence with its reason and fix. The locator, the doctor check and the probe all read it.
- **Managed install**: one version unpacked under `freecad/<version>` in the platform's user data folder for benchhand, checked before launch.
- **Download step**: the consent-gated step spec 009's setup runs, with its staging, bounds and outcome.
- **FreeCAD environment**: the addons at their commits and the locked packages for one key, built with the provider's environment into a disposable folder outside every FreeCAD install.
- **FreeCAD job**: one hook call's headless FreeCAD process, with its run id, job spec, result path and deadline.
- **Probe report**: the verdict, facts and findings of `benchhand freecad probe`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Across the lookup fixtures of User Story 1, the lookup gives the expected outcome in 100% of cases. No present-but-unsupported FreeCAD is reported absent, and an unlisted version never yields PASS.
- **SC-002**: On a machine without FreeCAD, the lookup answers within 2 s, starts zero provider processes and opens zero network connections.
- **SC-003**: Across the ported runner cases, zero stale or partial results are accepted, and zero processes of a job's group remain 5 s after its hook returns, over 20 runs. After each reaped job, the provider answers its next request.
- **SC-004**: A digest mismatch, an escaping member, an oversize transfer or an expansion past the cap each leave no usable FreeCAD from that download. An interrupted publication leaves the earlier install usable in 100% of runs.
- **SC-005**: An addon archive whose bytes differ from the lock's SHA-256 is refused in 100% of builds. After every build, the FreeCAD install and the user's FreeCAD folders are byte for byte unchanged.
- **SC-006**: Spec 009's swap beads `bhn-mfw8` and `bhn-unr7` and spec 010's `bhn-k9ib` pass against this spec's real lookup and download step.
- **SC-007**: Every `supported` entry in a release has, on each listed platform, a passing compatibility-suite run for the release's host runtime, the provider's lock and the suite revision (FR-049).

## Assumptions

- **A-1**: Spec 010 owns the provider host, the generic environment builder, the protocol behaviour, the residency and restart rules, and the CLI mount. This spec implements the `freecad` environment kind's FreeCAD-specific parts behind spec 010's locator seam (spec 010 FR-032, A-14).
- **A-2**: Spec 009 owns the doctor check, the setup plan, consent and the download bounds, which are fixed constants (security cut S24). This spec owns the lookup and the download step they call (spec 009 FR-028, FR-034, FR-068).
- **A-3**: Spec 005 owns the manifest shapes for addons and the lock (005 FR-031, FR-032). Spec 011 owns the tool descriptors and the middleware chain. Spec 004 owns jobs, which reach this spec through spec 010.
- **A-4**: FreeCAD exposes no MCP tool of its own. Spec 014, the MCP server, is being written in parallel. This spec assumes it adds nothing that runs FreeCAD outside spec 010's host.
- **A-5**: `--allow-unsupported` is a launch option of a CLI command (`doctor`, and `benchhand mcp` for the server's life), never a project setting, so a cloned project can't turn it on (ADR-0024 decision 5 by analogy).
- **A-6**: The container image sets `FREECADCMD` to the FreeCAD it ships, and that FreeCAD is a `supported` entry. The image itself belongs to distribution, item 42 (`bhn-x4uy`), and the launcher to `container-launcher` (ADR-0002).
- **A-7**: Whether a result made with another FreeCAD version or addon commit is stale, and which checks rerun, belongs to spec 013 (PR #129, pending clarify). This spec only reports the version and commits (FR-033). Spec 012 (PR #128) isn't touched.
- **A-8**: The hooks that run in FreeCAD come from their own specs: drawings, assembly solve and motion, and sheet-metal unfold (item 34, `bhn-usmm`, which waits on this spec). FEA runs gmsh and CalculiX directly in `solver-calculix` (CAD-libraries D-18).
- **A-9**: Renovate and the `just pins-refresh` recipe that keep pinned downloads current are repo tooling (bead `bhn-5sk5`). A FreeCAD bump that Renovate opens still passes the compatibility suite before it becomes `supported`.
- **A-10**: GPL addons such as FCGear run only inside the FreeCAD provider's process, never in the host (CAD-libraries D-17; spec 010 FR-041).
- **A-11**: The Q1 answer changes two neighbouring specs. The lead files those edits after sign-off, and this spec depends on them:
  - spec 009 (epic `bhn-3muc`) drops its `freecad.addons` setup step and the example step in the setup contract;
  - spec 010 (epic `bhn-cy83`) changes FR-032 and bead `bhn-5lyd`, so that this spec installs the addons and locked packages in the `freecad` environment build, through spec 010's builder policy.
- **A-12**: The review fixes need changes in neighbouring specs, which the lead filed:
  - `bhn-arv0`, spec 010 (epic `bhn-cy83`): FR-024's reaping covers a provider's descendants in their own process group or session, such as FreeCAD jobs (FR-047, FR-051). It blocks F5. Spec 010's protocol also gains the runtime report (FR-033);
  - `bhn-jo67`, spec 011 (epic `bhn-pbxi`): `ProvenanceProvider` gains an optional `runtime`, as a minor version (FR-050), and the determinism rule covers it (FR-053). It blocks F5, and F5 carries a stub until it lands.
  - `bhn-dfpt`, spec 010: the `FreeCADPython` seam carries the selection status, and the host downgrades provider verdicts to UNKNOWN when it is `unlisted` or missing (FR-052). It blocks F2 and F5.
  - `bhn-vmsq`, spec 010: `benchhand-contracts` installs and imports under Python 3.11, so the job can load its bindings under FreeCAD 1.1.4's Python. It blocks F4 and F5.

  The runtime report has one shape, in `contracts/common/`, which both contracts reference.

## Out of scope

- **FreeCAD on Windows**: the `7z` and `zip` archives, Windows paths and a Windows CI runner. They belong to the future-spec epic `bhn-7z0z` (owner, 2026-12-03). Until then a Windows user runs benchhand through the container (spec 010 A-2).
- **FreeCAD on an Intel Mac**: no managed download, no list entry and no CI run (owner, 2026-12-03).
