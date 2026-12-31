<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: CLI, setup and doctor

**Feature Branch**: `specs/009-cli-setup-doctor`

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "Platform spec 25 of the owner's list, CLI, setup and doctor.
It covers the `cli-app`, `env-doctor`, `setup`, `provider-cli` and `read-only-cli` capabilities, the CLI side
of `gate-policy`, `cel-rule-pipeline` and `mcp-server` (`policy`, `rules compile`, `debug call`), and the
catalogue's 30 CLI commands."

benchhand runs the design workflow only through its MCP server (ADR-0001). The `benchhand` command is a
thin launcher and admin tool beside it. It starts the server, checks and prepares the machine, changes the
gate modes, compiles a policy provider's rule lists, calls a tool for development, and reads a project for a
host whose model can't see MCP tools. The prototype instead had 15 skills of `uv run --script` commands that the
agent typed from prose, plus a clone, an installer, environment variables, setup and a warm-up (ADR-0002).

Actors:

- **The user** installs benchhand through `uvx`, runs `setup` and `doctor`, and changes the gate modes.
  The user has uv and an agent host, and doesn't have mise.
- **The agent** reads the same doctor report through the `env.doctor` tool, and follows its fixes.
- **A developer or a CI script** calls a tool with `debug call`.
- **A policy-provider author** and CI compile rule lists with `rules compile`.
- **A provider author** adds subcommands through the provider manifest.

## Clarifications

### Session 2026-11-28

- Q: Which read-only subcommands does the CLI carry? → A: All 13 that the catalogue proposes. Each arrives with
  its tool and is generated from its contract. (FR-049)

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: what the 13 subcommands share (read-only, generated from the contract, with its tool) is checked once statically over the full listing. A subcommand with its own behaviour has its own case.
- Q: Is the container launcher part of this spec? → A: No. `mcp --container`, `install --container`, `doctor
  --clean` and doctor's container checks go to distribution (list item 42), with the image. (Out of scope)
- Q: Can the agent run setup over MCP? → A: No. `setup` stays a CLI command, and `env.doctor` names `benchhand
  setup` as the fix. (FR-031, FR-054)
- Q: What creates a new project's record? → A: An MCP `project.*` tool, in spec 24 or the GROUND spec, not
  the CLI. (Out of scope)
- Q: Does a declined FreeCAD download stop setup? → A: No. It skips only the steps that need FreeCAD, and the
  rest, such as Chromium, still installs. Drawings, assemblies and FEA stay unavailable until a supported
  FreeCAD is present. (FR-033, FR-035)
- At sign-off the owner extended the answer: a failed FreeCAD download, from a network error or a wrong
  SHA-256, also skips only the steps that need FreeCAD, and `doctor` then reports a finding that names the
  retry, `benchhand setup`. (FR-035, SC-004)

- 2026-12-20: amended SC-003 and its Independent Test (owner decision on #731). Plain `doctor` is checked by comparing a temporary `HOME` and project before and after, and by the fixed list of local probes; no OS sandbox records writes or network use.
- 2026-12-03: amended per spec 015 clarify Q1 (owner sign-off). `setup` has no step that installs a FreeCAD provider's addons or locked packages (`freecad.addons`). Spec 015's `freecad` environment build installs them. `freecad.download` stays.

Decided in other specs on 2026-11-28, and applied here:

- Spec 002: the server compiles a project's own rule lists itself. `benchhand rules compile` serves
  policy-provider authors and CI. On a project's `rules/` it runs the server's own compile (owner,
  009 Q6). This spec owns the command and builds the
  `benchhand-celcheck` wheel in CI, and distribution (list item 42) publishes it. (FR-002, FR-043 to FR-045)
- Spec 010: a provider's CLI subcommand only diagnoses, or administers that provider's own environment.
  (FR-052)
- Spec 011: it owns the tool descriptors and the chain. Access `admin` means a CLI-only operation, never an
  MCP tool, which still passes the chain. (FR-054 to FR-060)

### Session 2026-11-28 (plan alignment)

- Lead decisions from the plans of specs 001, 003 and 004, applied here: spec 001 declares `policy.set`, and
  `benchhand policy set` runs it (FR-042, FR-054, FR-056, SC-012). Setup records the project's main line as
  `storage.main_line` in `design/product.yaml` through project storage (FR-002, FR-039). `benchhand.toml`
  composes spec 004's job journal retention setting (FR-062).

### Session 2026-11-28 (analyze)

The analyze step applied the plan and task reviews and the settled lead and owner decisions:

- Lead 009-Q1: the status and the verdict carry the exit code through the documented table, and the envelope
  gains no exit code field. (FR-006)
- Lead 009-Q2 and 010-M4: an `error` whose first finding code starts with `infra.` exits 2. The producer of an
  infrastructure failure puts that finding first: spec 002 for the compile tool, spec 010 for a provider that
  can't start or answer. The CLI keeps no list of codes. (FR-006, FR-045)
- Lead 009-Q3: `debug call` on a job tool waits for the job to end and prints its final result. (FR-048)
- Lead 009-Q4, from the owner's clarify answer: the FreeCAD check isn't required. Without a supported FreeCAD it
  warns and names `benchhand setup`, and the report can still pass. (FR-022, FR-028)
- Lead 009-M4: this spec owns the rule for a provider named like a core command, because it owns the command
  list. (FR-053)
- Lead 002-M7: `rules compile` reports one compile result per list, spec 002's `RuleListCompile`. (FR-043,
  FR-056)
- Owner 008-Q3: the CLI prints the whole result. Spec 008's size bound applies to MCP results only. (FR-008)
- Owner 003-Q4: migration is deprecated, so this spec builds nothing for `record migrate`. (FR-018)
- The reviews added the output table, the limits on what diagnostics may copy, the doctor probe rule, the
  binding of setup consent to the reviewed plan, the FreeCAD download handoff, the compile confinement, the
  audit rule for admin calls and the project authority rule. (FR-061, FR-064 to FR-070)

### Session 2026-11-29 (owner decisions)

The owner's answers in Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`, applied here:

- Tunable limits ([ADR-0024](../../docs/adr/0024-settings-tunable-limits.md)): this spec's loader owns one
  registry of named limits, and every spec registers its limits there. A limit's value comes from its default,
  the user's file, the project's file, then `--limit`. A hard ceiling and a minimum in code bound every layer,
  and a value outside them is refused with `settings.limit_out_of_range`: a command that reads the limit
  refuses, and `doctor` reports it. `benchhand config get|set|list`
  reads and writes the values, and `doctor` lists each value that isn't its default, with its source.
  (FR-061, FR-071 to FR-077)
- Lead, 2026-11-29, confirmed by the supervisor: the ceiling binds the user's file and `config set` too.
  (FR-073)
- Lead review rulings, 2026-11-29: a project's file may lower any limit, and may raise one only when its entry
  sets `project_may_raise`, false by default and true only for retention and text lengths. An MCP caller can't
  pass a limit per call. `provider trust` pins the SHA-256 of the manifest the user reviewed, and a manifest
  whose bytes differ later is refused with `provider.trust_stale`. (FR-071, FR-072, FR-074, FR-078; spec 010,
  FR-045 and FR-074)
  Superseded (ADR-0026): a project's file follows plain precedence, and `provider trust`, the pins and
  `provider.trust_stale` are gone. An MCP caller still can't pass a limit per call.
- `benchhand provider trust <location>` authorizes a manifest location, pinned by its SHA-256, in the user's
  file after the user confirms in a terminal. `doctor`'s fix for an unauthorized location names it. (FR-001,
  FR-078; spec 010,
  FR-045 and FR-074)
  Superseded (ADR-0026): there is no `provider trust` command. `doctor`'s fix for an unauthorized location
  names the user's `providers.manifests` (FR-061).

### Session 2026-12-06 (lead ruling, gap bhn-fw0s)

- A project selects providers by name with `providers.select`; selection only narrows. (FR-061; spec 010,
  FR-074)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The user checks the machine, and every failed check names its fix (Priority: P1)

The user runs `benchhand doctor`. It checks what benchhand needs and reports each check with its status.
Each check that fails, or that it can't assess, comes with the fix to run. The agent gets the same report
from `env.doctor`.

**Why this priority**: Doctor is the first thing the user and the troubleshooting guide run when something
doesn't work, and the agent reads it to tell the user what to fix. Every other story is easier to diagnose
once doctor exists.

**Independent Test**: On a test machine with a fake provider whose environment is missing, no FreeCAD and a
FreeCAD of an unlisted version, run `doctor`, `doctor --json` and `env.doctor`. Compare the three reports
and check each failed check's fix. Run plain `doctor` against a temporary `HOME` and project, compare both
(folders as well as files) before and after, and check that the processes it starts are exactly its fixed probe
commands (amended 2026-12-20, owner decision on #731: no OS sandbox).

**Acceptance Scenarios**:

1. **Given** a machine where every check passes, **When** the user runs `doctor`, **Then** it reports each check as passing and exits 0.
2. **Given** a provider environment that is missing, **When** the user runs `doctor`, **Then** that check fails with a fix the user can run with uv alone, the report fails, and `doctor` exits 1.
3. **Given** a FreeCAD whose version isn't on the supported list, **When** the user runs `doctor`, **Then** the FreeCAD check fails, its fix names the supported versions and the managed download, and the report doesn't fail on it, because the FreeCAD check isn't required.
4. **Given** any machine state, **When** the user runs `doctor --json` and the agent calls `env.doctor`, **Then** both give the same checks, statuses and fixes.
5. **Given** a project whose profile doesn't enable FEA, **When** the user runs `doctor`, **Then** the solver check is skipped with its reason, and with FEA on, a missing solver fails.
6. **Given** any machine, **When** the user runs plain `doctor`, **Then** it installs, downloads and builds nothing.

---

### User Story 2 - The user sets up the machine, and FreeCAD downloads only with consent (Priority: P1)

The user runs `benchhand setup`. It plans what is missing: a supported FreeCAD, Chromium for the renderer,
and the system libraries. It does nothing until the user agrees. It downloads only a FreeCAD version on the
shipped supported list, and checks its SHA-256 before using it.

**Why this priority**: Without setup the user installs FreeCAD and Chromium by hand, as in the prototype.
The download needs consent, and an unlisted FreeCAD, or one whose download fails its SHA-256 check, must never be used (ADR-0005).

**Independent Test**: With a local stand-in for the download site, run `setup` without an answer, with a
"no", with a "yes", with a "yes" that declines only the FreeCAD download, and with `--yes`. Then serve an
archive whose SHA-256 doesn't match the list, and run it again with everything already in place.

**Acceptance Scenarios**:

1. **Given** no FreeCAD on the machine, **When** the user runs `setup` and doesn't agree, **Then** it prints its plan, downloads nothing and makes no setup change.
2. **Given** no FreeCAD, **When** the user agrees, or runs `setup --yes`, **Then** it downloads a supported version for this platform into the managed directory and verifies its SHA-256 before use.
3. **Given** a download whose SHA-256 doesn't match the list, **When** setup verifies it, **Then** setup refuses it, leaves no usable FreeCAD from it, skips the steps that need FreeCAD and runs the rest.
4. **Given** a FreeCAD download that fails, **When** setup runs, **Then** it skips the steps that need FreeCAD, runs the rest, and `doctor` then reports a finding that names `benchhand setup` as the retry.
5. **Given** no FreeCAD, **When** the user agrees to setup but declines the FreeCAD download, **Then** setup skips the FreeCAD download and the steps that need FreeCAD, installs the rest, such as Chromium, and reports that drawings, assemblies and FEA stay unavailable, with the fix.
6. **Given** a machine where everything is in place, **When** the user runs `setup`, **Then** its plan has no step and it downloads nothing.
7. **Given** any machine, **When** the user runs `setup`, **Then** it registers no agent host.

---

### User Story 3 - Every command behaves the same way, and none needs mise (Priority: P1)

The user and scripts get one command list, one way to read output, and one meaning for each exit code.
Malformed input gives a named finding, never a traceback. Every fix that benchhand prints can be run by a
user who has uv and nothing else.

**Why this priority**: Scripts and CI drive benchhand through the CLI (ADR-0001). The prototype's exit codes
didn't match the outcome, and its errors printed raw structures (IR-085).

**Independent Test**: Run each command with bad arguments, with a malformed input file, with `--json`, and
for each envelope status and verdict. Check the exit codes, the stdout and stderr streams, and every fix
text for `mise`.

**Acceptance Scenarios**:

1. **Given** a command with an unknown option, **When** it runs, **Then** it exits 2 with a usage message and changes nothing.
2. **Given** a malformed input file, **When** a command reads it, **Then** it reports a named finding with the file and line, exits 1, and prints no traceback.
3. **Given** a command run with `--json`, **When** it finishes, **Then** stdout holds exactly one result envelope and nothing else.
4. **Given** a result of each status and verdict, **When** the command exits, **Then** its exit code is the one the documented mapping gives for that status and verdict.
5. **Given** a command behind a feature flag that is off, **When** it runs, **Then** it refuses with `feature.disabled`, names the flag, changes nothing and exits 1.

---

### User Story 4 - The user changes the gate modes, and only through `policy set` (Priority: P2)

*Removed 2026-12-24 (owner, bead `bhn-dvcjf.9`): the commands no longer exist.*

The user reads the gate modes and the rigor with `benchhand policy get`, and changes them with `benchhand
policy set`. No MCP tool and no other command changes them. Each change writes a decision record.

**Why this priority**: The owner decided on 2026-11-28 that gate modes change through `policy set` and
nothing else. The flow engine relies on the policy, and a relaxation that isn't recorded can't be reviewed.

**Independent Test**: On a synthetic project, read the policy, set a middle gate to `auto`, try to set the
design-freeze gate and the default to `auto`, and list every MCP tool that writes the policy file.

**Acceptance Scenarios**:

1. **Given** a project without a policy file, **When** the user runs `policy get`, **Then** every gate shows `ask` and the rigor shows `standard`.
2. **Given** a project, **When** the user sets a middle gate to `auto`, **Then** the policy changes and a decision record of the change is written.
3. **Given** a project, **When** the user sets `design_freeze` or `release` to `auto`, **Then** the change is refused with its reason, nothing is written, and the command exits 1.
4. **Given** the server's tools, **When** any tool call runs, **Then** none of them changes a gate mode, the default or the rigor.

---

### User Story 5 - A developer calls a tool through the MCP code path with `debug call` (Priority: P2)

A developer or CI script runs `benchhand debug call <tool> <json>`. The call takes the same path as an MCP
call: input validation, the middleware chain, the tool and output validation. It prints the tool's envelope.

**Why this priority**: Scripts and CI reach the system through `debug call` or an MCP client, never through
private entry points (ADR-0001). A difference between the two paths would hide bugs.

**Independent Test**: For a set of tools, send the same input on the same synthetic project through `debug
call` and through a scripted MCP client, and compare the envelopes. Send an unknown tool name, JSON that
doesn't parse, and input that fails the tool's schema.

**Acceptance Scenarios**:

1. **Given** a tool and a valid input, **When** it is called through `debug call` and through an MCP client on the same project state, **Then** both give the same status, verdict, findings and payload, apart from per-call metadata such as audit ids, timestamps and durations.
2. **Given** an unknown tool name, or the name of an `admin` tool, **When** `debug call` runs, **Then** it exits 2 and lists the tool names it offers.
3. **Given** input that doesn't parse or fails the tool's input schema, **When** `debug call` runs, **Then** it gives a named finding and exits 1.
4. **Given** a tool that returns `refused`, **When** `debug call` runs, **Then** it prints the refusal with its next actions and exits 1.
5. **Given** a tool that runs as a job, **When** `debug call` runs, **Then** it waits for the job to end, prints the final result, and exits by that result's code.

---

### User Story 6 - A policy-provider author recompiles rule lists with `rules compile` (Priority: P2)

When the host refuses a policy provider's stale or missing bundle, the refusal names `benchhand rules
compile`. The author runs it, and CI runs it for benchhand's own lists. It compiles the rule lists with the
same pinned tool the server uses, with no download and no Go on the machine. A project's own rule lists need
no command: the server compiles them itself (spec 002). A user who runs the command on a project's
`rules/` gets that same compile, and the same bundles the server would write.

**Why this priority**: A benchhand upgrade that changes a scope makes every provider bundle stale, and the
refusal sends the author here (ADR-0020, amended 2026-11-28). Without the command a policy provider can't
ship a bundle that loads.

**Independent Test**: On a synthetic policy provider, compile its rule lists and load the bundle. Then
compile a rule list with a type error, and run the command with the pinned tool missing. Then compile a
synthetic project's `rules/` and compare its bundles with the ones a host load writes.

**Acceptance Scenarios**:

1. **Given** a policy provider with rule lists, **When** the author runs `rules compile`, **Then** each list's bundle is written beside it and the host loads them.
2. **Given** a rule list with a type error, **When** the author runs `rules compile`, **Then** it reports the file, line and column, writes no entry for that list, and exits 1.
3. **Given** an install that carries the pinned tool, **When** `rules compile` runs, **Then** it uses that tool and downloads nothing.
4. **Given** a project with its own rule lists and no bundle, **When** the server loads the flow, **Then** the server compiles them, and the user runs no command.
5. **Given** a project with its own rule lists, **When** the user runs `rules compile` on `rules/`, **Then** the command writes each bundle beside its list in `rules/`, and nothing else in the project. Each file matches the server's load byte for byte.

---

### User Story 7 - A host without MCP tools can still read a project (Priority: P3)

A host whose model can't see MCP tools runs read-only subcommands, such as `benchhand inspect`, over the
same core as the MCP tools. Each subcommand is generated from its tool's contract and writes nothing.

**Why this priority**: The owner accepted the read-only subcommands on 2026-11-27 (CAD-libraries decision
D-28). They serve a minority of hosts, and the workflow still runs only through the server.

**Independent Test**: For each read-only subcommand, compare its options with its tool's input contract and
its `--json` output with the tool's envelope. Run each one on a synthetic project, and check that the
record and `.benchhand/` are unchanged.

**Acceptance Scenarios**:

1. **Given** a read-only subcommand, **When** its tool's input contract changes, **Then** the subcommand's options change with it, without a hand edit.
2. **Given** a project, **When** any read-only subcommand runs, **Then** it writes no record file, decision or sealed version.
3. **Given** a tool that the catalogue marks as writing, **When** the read-only list is generated, **Then** that tool gets no subcommand.

---

### User Story 8 - A provider's own subcommands appear under its name (Priority: P3)

A provider manifest declares `[cli]` subcommands, and the user runs them as `benchhand <provider> <name>`,
for example `benchhand freecad probe`. They run through the provider protocol.

**Why this priority**: Provider authors need a way to ship diagnostics and environment admin without
changing benchhand. Few providers need it.

**Independent Test**: Install a fake provider whose manifest declares one subcommand, and run it. Then
install one whose name matches a core command.

**Acceptance Scenarios**:

1. **Given** a provider that declares a subcommand, **When** the user runs `benchhand --help`, **Then** the subcommand is listed under the provider's name with its summary.
2. **Given** that subcommand, **When** the user runs it, **Then** it runs through the provider protocol and its exit code follows the shared mapping.

---

### Edge Cases

- `setup` runs without a terminal and without `--yes`: it prints its plan, downloads nothing, and exits 1 with a retry that names `benchhand setup --yes`.
- The plan changes between the review and the apply, such as another branch or another download: setup refuses with `setup.plan_changed`, prints the new plan, and changes nothing.
- The user declines the FreeCAD download: setup skips it and the steps that need FreeCAD, runs the rest, and names the two ways to add FreeCAD later, `setup` with a yes or a supported FreeCAD through `FREECADCMD`.
- The FreeCAD download fails, from a network error or a wrong SHA-256: setup skips the steps that need FreeCAD and runs the rest, as for a decline. `doctor` then reports a finding that names the retry, `benchhand setup`.
- A host FreeCAD has a `deprecated` version: doctor warns and names the supported versions. A `removed` version fails like an unlisted one.
- No supported FreeCAD is present, after a decline, a failed download or none at all: the FreeCAD check warns with the fix `benchhand setup`, and the report can still pass.
- `--allow-unsupported` with an unlisted FreeCAD: doctor reports the FreeCAD check as unknown, never as a pass, and says that its results are UNKNOWN.
- A check whose owning component isn't built or installed yet, such as the FreeCAD provider before Phase 4: unknown with that reason, never a pass and never a crash.
- The flags file is missing, unreadable, or lacks a flag: each flag gets its default.
- `doctor --warm` while a warm-up already runs: the running one is reused, and no second one starts.
- `rules compile` on a directory with no rule lists: it reports that there is nothing to compile and exits 0.
- `policy set` with a gate the flow doesn't declare: refused by the policy service, with its reason, and nothing is written.
- A command that needs a project runs outside one: it refuses with a fix that names `--project`.
- A provider has the name of a core command: this spec's mount rule doesn't mount it and gives a finding, the core command keeps the name, and doctor reports the finding in that provider's manifest check.
- `debug call` on a tool that returns a job: it prints the `pending` envelope on stderr, waits for the job to end, prints the final result on stdout, and exits by that result's code. A job that ends interrupted prints its interrupted result.
- A `benchhand.toml` value that fails its contract: the finding names the file, the line, the key and the expected type.

## Requirements *(mandatory)*

### Functional Requirements

**The command list**

- **FR-001**: The CLI MUST offer these commands, and no others of its own:
  - `mcp`, `serve` and `install`, the launchers and the host registration;
  - `doctor`, `setup`, `rules compile` and `debug call`;
  - `config list`, `config get` and `config set`;
  - `version`;
  - `record migrate`, behind the `record-migration` flag;
  - each provider's declared subcommands;
  - the read-only subcommands of FR-049.
  *Amended 2026-12-24 (owner, bead `bhn-dvcjf.9`).* `policy get` and `policy set` are removed from this list, and with them FR-040 to FR-042 and User Story 4: design-v8.7 §17 has no gate mode, so the commands have nothing to act on. `policy` stays a reserved name (`cli.app.CORE_COMMANDS`).
  *Amended 2026-12-21 (owner, bead `bhn-g4zs0`).* `record migrate` is removed from this list, and the `record-migration` flag from the shipped flags: the command is deleted and its code kept unexposed (`benchhand_core.record.migrate`). The name `record` stays reserved, so no provider mounts under it.

  This list settles the catalogue's open question `cli-command-list`. (Source: ADR-0001 and its amendment;
  design plan D1 and section 7; ADR-0020; the catalogue's `cli` list.) The owner kept `record migrate` on
  2026-11-27.
- **FR-002**: No command MAY move the flow or write a gate decision except through `debug call`, which goes
  through the server's tools. Only `record migrate` and `debug call` MAY write under the
  project's record folder, and `setup` MAY write only the main line of FR-039. `rules compile` MUST write
  only the bundle of each list it compiles, where spec 002 places it. `config set` MAY write only a
  `benchhand.toml`. (Sources: ADR-0001, constitution I,
  spec 002 clarify 2026-11-28, spec 003 plan Q2, owner 009 Q6 and ADR-0024.)
  *Amended 2026-12-21 (owner, bead `bhn-g4zs0`).* `record migrate` no longer exists, so it is not among the commands that may write.
  *Amended 2026-12-24 (owner, bead `bhn-dvcjf.9`).* `policy set` no longer exists (FR-001), so it is not among them either. `install` MAY write only the `benchhand` server entry of a host's own MCP configuration file (FR-003).
- **FR-003**: `mcp [--http] [--project DIR]` MUST start the MCP server of spec 24. `serve [--project DIR]
  [--open]` MUST start the preview host of spec 38. `install --harness X [--user|--project DIR]` MUST write
  the host registration that spec 41 defines, and spec 41 declares its descriptor. For each of the three,
  the CLI MUST only parse the arguments, decide the flags and hand over. The container options of `mcp`
  and `install` are distribution's (list item 42). (Source: design plan D1, D4, D10 and sections 7 and 10;
  owner, 2026-11-28, clarify.)
  *Amended 2026-12-26 (owner decision of 2026-12-24, bead `bhn-dvcjf.10`).* Design-v8.7 has no preview host, so for 0.3.0 `serve [--project DIR] [--open] [--port N]` MUST start the small preview host of `docs/cli.md` (Serve) in place of spec 38's. It binds `127.0.0.1` only, on a free port unless `--port` names one, and prints the URL; `--open` opens it in the default browser. Its index lists the project's saved versions and their kept builds, attached or the newest job directory whose receipt holds a whole build, each linking that build's `viewer/index.html` and `report/index.html`. It serves only outputs that a kept build's receipt lists, by their exact role, read-only, each read again, opened with no link followed and held to its receipt row. Any other path is 404. It writes nothing, takes no store lock and shows a build only as of its receipt. Ctrl-C stops it with exit 0. A project that doesn't open is refused with the open's finding, exit 1. It uses the standard library's `http.server`.
  *Built 2026-12-26 (bead `bhn-dvcjf.10`).* `benchhand_core.preview` holds the host and `cli/serve.py` the launcher.
  *Amended (bead `bhn-bn3w.9.5`, design-v8.8-m6 §M6.2).* `serve`'s front page is the companion: `/` (and `/index.html`) is the page that `task companion` builds from `ui/companion` into the package data of `benchhand-core`, so a wheel carries it, and the files that page loads are the regular files of that folder and no others. Each carries a content security policy that allows its own origin only. The index of the kept builds moves to `/builds`, with its links to `/v/<version>/<role>` as before. A path outside the page's files, the builds' roles and the read API is 404, and the page never writes, saves, builds or approves.
  *Built 2026-12-24 (owner, bead `bhn-dvcjf.9`).* `install --harness X [--user|--project DIR] [--dry-run]` is built for `claude-code` and `claude-desktop`. It runs the admin descriptor `harness.install`, declared in `contracts/harness/install.tsp` (FR-054). It merges one `benchhand` server entry into the host's own JSON configuration: `.mcp.json` of the project or `~/.claude.json` for Claude Code, and `claude_desktop_config.json` for Claude Desktop. The entry starts the installed `benchhand` program by its absolute path with `mcp`, and with `--project DIR` for a project registration. It keeps every other server and key, writes through a temporary file and a rename, refuses a file that is a link, isn't a JSON object or holds JSON it can't keep exactly with a finding that names it and writes nothing, and changes nothing on a second run. `--project DIR` is resolved as `benchhand mcp --project` resolves it, by a contained `benchhand.toml`, and Claude Code with no option registers the working directory (FR-011). Claude Code's user file follows `CLAUDE_CONFIG_DIR`. `--dry-run` reports the change. Neither host documents a startup-timeout setting, so none is written. The other hosts of ADR-0009 are not built yet, and an unknown `--harness` is a usage error.
- **FR-004**: `version` MUST print the installed benchhand version. (Source: `cli.py:28` on `main`.)

**Shared behaviour**

- **FR-005**: Each command MUST exit 0 when it did what was asked, 1 when it refused or reports a failure,
  and 2 only for a usage or infrastructure error. (Source: RULE-08; IR-085; constitution V.)
- **FR-006**: The CLI MUST document one exit code for each envelope status and verdict:
  - `ok` without a verdict, or with verdict `pass`: 0;
  - `pending`: 0;
  - `ok` with verdict `fail` or `unknown`: 1;
  - `ok` with verdict `not_assessed`: 1, because nothing was checked and so it never passes;
  - `refused`: 1;
  - `error`: 1, unless its first finding's code starts with `infra.`, which gives 2.

  The status and the verdict carry the code through this table, and the envelope MUST NOT gain an exit code
  field. The CLI MUST keep no list of finding codes of its own: the producer of an infrastructure failure puts
  an `infra.` finding first, spec 002 for the compile tool and spec 010 for a provider that can't start or
  answer. (Source: IR-085 acceptance; envelope contract; lead decisions 009-Q1, 009-Q2 and 010-M4.)
- **FR-007**: Malformed input MUST give a named finding with its location and the offending key, field or
  argument, and exit 1. Examples are an unreadable file, JSON that doesn't parse, and a record that fails its
  schema. The location is the file and line where they exist; for an inline argument it is the argument's
  pointer, and for an unreadable file it is the file alone. It MUST never print a traceback. For a command
  that runs a tool, the validation step of spec 011 gives that finding, and the CLI adds no validation of its
  own. A finding this spec produces MUST follow FR-065. (Source: RULE-08; IR-085; spec 011; analyze C5, S3.)
- **FR-008**: `doctor`, `setup`, `install`, `rules compile`, `debug call`, the `config`
  commands and the read-only subcommands MUST offer `--json`. With it, stdout MUST hold exactly one result envelope in the
  envelope contract of spec 008, and progress and logs MUST go to stderr, on every row of FR-064 that prints an
  envelope. FR-064 is the authority for both modes: a usage error prints nothing on stdout, with `--json` or
  without. The CLI MUST print the whole result:
  spec 008's size bound applies to MCP results only. (Source: design plan section 7, ADR-0011, ADR-0017, owner
  answer 008-Q3, spec 011 FR-063; analyze check C5.)
- **FR-009**: Text output MUST print each finding on one line with its severity, code, location and
  message, and its fix on the next line. The first actionable finding MUST come first. (Source: `cli.py`
  record migrate output on `main`; constitution V, the first actionable finding.)
- **FR-010**: No command, fix or prerequisite MAY need mise. Every fix MUST name a step that a user with uv
  and an agent host can run. (Source: constitution, Technology and Quality Constraints; owner, "users don't
  have mise".)
- **FR-011**: A command that works on a project MUST take `--project DIR`, and otherwise use the working
  directory. Outside a project it MUST refuse with a fix that names `--project`. (Source: design plan
  section 7.)
- **FR-012**: Each command's help MUST say what the command does. The help of a command behind a flag MUST
  say that the command is experimental and name its flag. (Source: `test_cli_record_migrate.py:109` on
  `main`.)

**Feature flags**

- **FR-013**: The CLI MUST decide every flag once per run, before the command runs, from the shipped flags
  file through the OpenFeature provider, and pass the decisions on. The server MUST decide them once when
  it starts. benchhand-core MUST NOT evaluate a flag. (Source: constitution, feature flags; `flags.py` on
  `main`.)
- **FR-014**: A flags file that is missing, can't be read, lacks a flag, or gives a variant of the wrong
  type MUST give that flag its default. (Source: `test_flags.py` on `main`.)
- **FR-015**: A command whose flag is off MUST refuse with finding `feature.disabled`, name the flag and
  how to turn it on, change nothing and exit 1. (Source: `cli.py` on `main`; owner, 2026-11-27.)
- **FR-016**: Each flag MUST have one typed definition with its key, default, kind, owner and removal date.
  (Source: constitution, feature flags; `flags.py` on `main`.)
- **FR-017**: The docs MUST record the flagd provider option: what it offers, why it needs grpcio and
  protobuf, its measured install cost, and when to switch to it. The in-repo provider's docstring MUST link
  that record. (Source: owner, 2026-11-27; bead `bhn-2dm`.)
- **FR-018**: `record migrate` MUST stay behind the `record-migration` flag, off by default, in its form on
  `main`, and this spec MUST move it unchanged. Migration is deprecated, so this spec MUST build nothing for it:
  no new apply work, no descriptor and no chain route. A future migration's apply copies `hw/` to `design/` and
  leaves `hw/` untouched; spec 46 owns that, with the migration's descriptor and access. (Source: owner,
  2026-11-27; owner 003-Q4; capability `record-migrate`; spec 011.)
  *Amended 2026-12-21 (owner, bead `bhn-g4zs0`).* Superseded: `record migrate` and the `record-migration` flag are removed rather than kept behind the flag. The migrate code stays importable and unexposed.

**Doctor**

- **FR-019**: `doctor` MUST check:
  - uv;
  - each provider environment, which spec 010 builds;
  - each provider manifest, validated without starting the provider;
  - Chromium and the viewer's three.js cache;
  - FreeCAD, against the shipped supported list;
  - the MCP registration and the startup-timeout settings of each host that `install` registered.

  (Source: design plan section 8; provider protocol, section 7; capability `env-doctor`.)
- **FR-020**: Each check MUST report one status: `pass`, `warn`, `fail`, `skip` or `unknown`, and MUST say
  whether it is required. A `skip` MUST carry its reason. An `unknown` MUST say why it couldn't be
  assessed, and MUST never count as a pass. An optional check MUST still report its status, its finding and
  its fix. (Source: RULE-05; constitution V.)
- **FR-021**: Each check that warns, fails or is unknown MUST carry an explicit fix, in the text output and
  in the JSON. (Source: design plan section 8; prototype `test_preflight.py:83`.)
- **FR-022**: The report's status MUST fold the required checks only:
  - `fail` when a required check fails;
  - otherwise `unknown` when a required check is unknown, or when every required check is skipped;
  - otherwise `pass`, when each required check passes, warns or is skipped.

  A warning MUST NOT fail the report. An optional check MUST NOT change the report's status, whatever its own
  status, and the report MUST say that its status covers the required checks. `doctor` MUST exit by the mapping
  of FR-006. (Source: RULE-05; RULE-34; prototype `test_preflight.py:70`; analyze C2.)
- **FR-023**: Plain `doctor` MUST install, download, build and start nothing, and MUST write no file other
  than the audit entry that the chain of spec 011 writes for every call. It MUST run only the probes of
  FR-066. (Source: prototype `test_preflight.py:280`; the catalogue marks `doctor` read; spec 011, FR-043;
  analyze S6.)
- **FR-024**: `doctor --warm` MUST start the background warm-up of the provider environments that spec 010
  owns, and the `env.warm` tool MUST return once the warm-up runs. A warm-up that already runs MUST be
  reused. The report MUST show each environment's warm-up state (missing, running, stopped or finished) and
  its progress. The command is one-shot and its end stops the warm-up, so after the tool returns the command
  waits for the warm-up, at most `WAIT_SECONDS`, and prints the first response time and the completion time
  apart. `WAIT_SECONDS` is twice the default build time limit, a fixed bound: it doesn't follow the limit
  resolved for the invocation. That wait is the command's, not the tool's. The exit then closes the provider
  host, which signals the builds to cancel and waits up to the warmer's own close budget (30 seconds), a second
  bound after the wait. The close can return with a worker still running: a pinned download stalled in a
  DNS lookup, which can't be cancelled, leaves its unpublished partial folder behind when the command exits,
  and the next build of that environment key removes it. With `--json`, stdout holds the doctor's envelope alone (FR-008); the
  `env.warm` envelope and the times go to stderr. (Source:
  design plan section 8, "First start"; IR-209; prototype `test_preflight.py:310` and `:380`.)
- **FR-025**: `doctor` MUST probe the FEA solver only when the project's profile enables FEA, and MUST
  report it skipped otherwise. A profile that is malformed, or a solver whose import fails, MUST each give
  a failed check with a fix. (Source: IR-164.)
- **FR-026**: `doctor --json` and the `env.doctor` tool MUST give the same report from one doctor service.
  The text output MUST show the same checks, statuses and fixes. (Source: design plan section 8; capability
  `env-doctor`.)
- **FR-027**: The doctor report MUST have one source in `contracts/`, with its models generated, and MUST
  carry the benchhand version and the elapsed time. (Source: ADR-0017; prototype `test_preflight.py:78`.)
- **FR-028**: The FreeCAD check MUST report the version found, where it was found and the supported
  versions. The lookup order belongs to spec 28, and the check reports the FreeCAD that spec 28's lookup
  selects. The check MUST NOT be required, so its own status never changes the report's (FR-022). Its cases
  are exclusive, tried in this order:
  1. The lookup isn't built yet: `unknown`, by FR-030.
  2. The lookup finds no FreeCAD at any location it searches, including after a declined or failed download:
     `warn`, with the fix `benchhand setup`, saying that drawings, assemblies and FEA stay unavailable.
  3. It finds a `removed` version, or an unlisted one without `--allow-unsupported`: `fail`, with a fix that
     names the supported versions and the managed download. A FreeCAD that is present but not supported is
     this case, never case 2.
  4. It finds an unlisted version with `--allow-unsupported`: `unknown`, by FR-029.
  5. It finds a `deprecated` version: `warn`.
  6. It finds a supported version: `pass`.

  (Source: ADR-0005, design plan D5 and section 8; lead decision 009-Q4; analyze C2 and analyze check C2.)
- **FR-029**: With `--allow-unsupported`, an unlisted FreeCAD MUST report `unknown`, never `pass`, and the
  report MUST say that its results are UNKNOWN. (Source: ADR-0005; design plan D5.)
- **FR-030**: A check whose owning component isn't built or installed MUST report `unknown` with that
  reason, and MUST NOT crash `doctor`. (Source: constitution V.)
- **FR-031**: The `env.doctor` fix for a missing prerequisite MUST name `benchhand setup`. No MCP tool MAY
  install or download a prerequisite. (Source: design plan section 7; capability `setup`, "no tool"; owner,
  2026-11-28, clarify.)

**Setup**

- **FR-032**: `setup` without consent MUST print its plan and make no setup change: it installs, downloads and
  writes nothing of its own. The audit entry that the chain writes for each call is allowed (FR-070). The plan
  lists each step, why it is needed and what it would download. With nothing missing, the plan MUST have no
  step. Consent applies only to the plan the user reviewed (FR-067). (Source: capability `setup`; design plan
  D5; analyze C6, S2.)
- **FR-033**: `setup` MUST download FreeCAD only after consent: the user's yes to the download at the prompt,
  or `--yes`. The user MUST be able to decline the download and still agree to the rest of the plan. Without
  a terminal and without `--yes` it MUST NOT download, and MUST refuse with a retry that names `benchhand
  setup --yes`. (Source: design plan D5, "with your consent"; ADR-0005; owner, 2026-11-28, clarify; analyze
  C6.)
- **FR-034**: The managed download MUST offer only versions whose status is `supported` on the shipped
  list for this platform, and MUST install each into its own directory under the user data directory that
  D5 names. It MUST verify the SHA-256 from the list before the download is used. A mismatch MUST be refused
  and leave no usable FreeCAD from that download. Spec 28 owns the download and the check, under the rules of
  FR-068. (Source: ADR-0005; design plan D5 and Verification, "FreeCAD"; analyze S4.)
- **FR-035**: When the user declines the FreeCAD download, or the download fails from a network error or a
  wrong SHA-256, `setup` MUST skip the download and only the steps that need FreeCAD, such as the FreeCAD
  provider's environment, and MUST run the rest, such as Chromium. It MUST report that drawings, assemblies
  and FEA stay unavailable until a supported FreeCAD is present, with the fix. After a failed download,
  `doctor` MUST report a finding that names the retry, `benchhand setup`. (Source: owner, 2026-11-28,
  clarify and sign-off.)
- **FR-036**: Each failure MUST have its own fix. A failure of uv and a failure of a provider environment
  MUST name different actions. (Source: prototype `test_setup.py:59`.)
- **FR-037**: `setup` MUST install the Chromium that the render provider needs, in that provider's
  environment. On Linux, its plan MUST include the browser and OCP system libraries: an install step on
  Debian-family systems, and a manual step elsewhere. (Source: prototype `test_setup.py:92`, `:104` and
  `:115`.)
- **FR-038**: `setup` MUST NOT register an agent host. `install` does that. (Source: design plan section 7;
  prototype `test_setup.py:66`.)
- **FR-039**: `setup` run in a project MUST restore the project's managed files through project storage,
  spec 003, and report each restore. When the record has no main line, `setup` MUST record the current git
  branch as `storage.main_line` in `design/product.yaml` through project storage, and report it. A recorded
  main line MUST stay as it is. (Source: spec 003 FR-023 and FR-030; ADR-0023; lead, 2026-11-28, from spec
  003's plan, Q2.)

**Gate policy**

*Removed 2026-12-24 (owner, bead `bhn-dvcjf.9`).* `policy get` and `policy set` no longer exist, so FR-040 to FR-042 and User Story 4 describe no command. design-v8.7 §17 has no gate mode, so the commands have nothing to act on. The text stays as the history of the decision.

- **FR-040**: `policy get` MUST print each gate's mode, the default mode and the rigor, and, for each
  relaxation, the decision that records it. It MUST read them through the policy service of spec 001.
  Without a policy file, every gate MUST show `ask` and the rigor `standard`. (Source: design plan D3;
  spec 001 FR-025.)
- **FR-041**: A gate's mode, the default mode and the rigor MUST change through `policy set` and nothing
  else. No MCP tool and no other command MAY change them. (Source: owner, 2026-11-28; design plan D3.)
- **FR-042**: `policy set` MUST run spec 001's `policy.set` operation, through the chain and the policy
  service of spec 001, which writes the decision record. It MUST refuse every change that the service
  refuses, with the service's reason, write nothing and exit 1. Examples are `auto` on `design_freeze` or
  `release` and a gate the flow doesn't declare. (Source: spec 001 FR-026, FR-027 and FR-030; constitution
  IV; lead, 2026-11-28, from spec 001's plan, Q3.)

**Rules compile**

- **FR-043**: `rules compile` MUST compile each rule list under its root through the one compile operation of
  spec 002. It MUST add no compile path of its own. It MUST report each list as spec 002's `RuleListCompile`,
  with reason `requested`, and each refusal with its file, line and column. The list's origin decides where
  its bundle goes (spec 002, FR-013 and FR-041):
  - A policy provider's list, or one of benchhand's own in CI, gets its bundle beside it.
  - For a project's own list, under its `rules/`, the command MUST run the compile that a host load
    runs (spec 002, FR-040), with origin `project`. That compile writes the bundle beside its list in
    `rules/`, and nothing else in the project. It uses spec 002's bounds (FR-048). A bundle carries no MAC
    and no per-user key (ADR-0026).

  Given the same list and tool, a project list's bundle MUST match a host load's byte for byte.
  (Sources: ADR-0020 as amended 2026-11-28, spec 002 FR-013, FR-040, FR-041 and FR-045, lead decision
  002-M7, spec 002 analyze checks T4 and T8, and owner 009 Q6.)
- **FR-044**: `rules compile` MUST run the same pinned tool at the same version as the server's compile, found
  by spec 002's lookup. The `benchhand-celcheck` wheel carries it: CI builds that wheel in Phase 3 and runs
  `rules compile` from it in an install smoke test, and distribution (list item 42) publishes it in Phase 7.
  Without an installed wheel, spec 002's lookup uses a repository build only when it is selected explicitly,
  with `BENCHHAND_CELCHECK=<path>`, and otherwise gives `infra.celcheck.missing`. It MUST NOT
  run a binary from the compiled root, the working directory or `PATH`, download anything, or need Go. (Source:
  ADR-0020, "The tool ships as a platform wheel" and "Consequences"; design plan, Phase 3; spec 002's FR-041,
  Assumptions and the lead's tool-lookup ruling; analyze S5 and analyze check C1.)
- **FR-045**: When the pinned tool is missing or isn't the pinned version, `rules compile` MUST refuse with
  `infra.celcheck.missing` or `infra.celcheck.version` and a fix, write no bundle, and exit 2 by FR-006, as an
  infrastructure error. (Source: RULE-08; ADR-0020; lead decision 009-Q2.)

**Debug call**

- **FR-046**: `debug call <tool> [json]` MUST call the tool through the same path as an MCP call, the chain
  of spec 011 that the server of spec 24 hosts. It MUST print the tool's envelope. It MUST need no host and
  no MCP client, and MUST NOT reach an `admin` descriptor, which runs only from its own command. (Source:
  ADR-0001; design plan D1 and section 7; capability `mcp-server`; spec 011, FR-007 and FR-022.)
- **FR-047**: `debug call` MUST read its input from the argument, or from stdin when the argument is `-`.
  It MUST take the tool name as one of the names the `debug` surface offers, so an unknown tool name, or the
  name of an `admin` tool, is a usage error: it MUST exit 2 and list those names on stderr. The chain's own
  refusal of such a call stays the enforcement (spec 011, FR-064). Input that doesn't parse or fails the
  tool's input schema MUST give a named finding and exit 1. (Source: RULE-08; spec 011, FR-064.)
- **FR-048**: The exit code of `debug call` MUST follow the mapping of FR-006, from the envelope it prints.
  For a tool that runs as a job, `debug call` MUST print the `pending` envelope on stderr, wait for the job to
  end through spec 004's result operation, print the job's final result on stdout, and exit by that result. A
  job that ends interrupted MUST print its interrupted result. (Source: IR-085, lead decision 009-Q3, spec
  004, spec 011 FR-062, analyze C4.)

**Read-only subcommands**

- **FR-049**: The CLI MUST carry one read-only subcommand for each read-only adapter in the catalogue's
  `cli` list: `inspect`, `measure`, `parts list`, `parts show`, `diff`, `view`, `docs`, `standards
  search`, `standards show`, `docset list`, `docset show`, `docset unknowns` and `docset preview`. Each
  MUST arrive with its tool. (Source: ADR-0001 amendment; CAD-libraries decision D-28; owner, 2026-11-28,
  clarify.)
- **FR-050**: Each read-only subcommand MUST be generated from its tool's descriptor and contracts, with the
  tool's input fields as its arguments and options and the tool's envelope as its `--json` output, and MUST
  run its tool through the chain of spec 011. No subcommand MAY hand-write a copy of a shape. (Source:
  ADR-0001 amendment; ADR-0017; constitution II; spec 011, FR-022.)
- **FR-051**: A read-only subcommand MUST only read. It MUST be generated only for a tool that the
  catalogue marks `read`, and MUST write no record file, decision or sealed version. `docset preview` MUST
  write only to a directory outside the record. (Source: ADR-0001 amendment; the catalogue's note on
  `docset preview`.)

**Provider subcommands**

- **FR-052**: Each `[cli]` entry of a provider manifest MUST be mounted as `benchhand <provider> <name>`,
  MUST be listed in the help with its summary, and MUST run through the provider protocol's `cli/run`. Its
  exit code MUST follow the mapping of FR-006. Spec 010 owns running it. (Source: design plan section 7;
  provider protocol, sections 5 and 7; capability `provider-cli`.)
- **FR-053**: A provider subcommand MUST only diagnose, or administer that provider's own environment. It
  MUST NOT change the record, the sealed output or the flow state. A provider whose name equals a core command
  of FR-001 MUST NOT be mounted: this spec owns that rule, because it owns the command list. The core command
  keeps the name, the refusal is a finding, and `doctor` MUST show the finding in that provider's manifest
  check. Spec 010 owns the mount itself and the rules for the names of a provider's `[cli]` entries. (Source:
  spec 010's FR-053; ADR-0001; lead decision 009-M4.)
- **FR-078** (replaces `provider trust`): A `PinnedManifest` entry in `providers.manifests` MUST be read as its path. Its SHA-256 is ignored, and the info finding `settings.provider_pin_ignored` appears once per process. It writes no marker file, so `doctor` leaves `HOME` unchanged (SC-003). There is no `provider trust` command, no `provider.trust` descriptor and no pin check at launch or in `doctor`. (Source: ADR-0026, cuts 1 and 2; owner, 2026-12-06, item 51.)

**Tool descriptors and the chain**

- **FR-054**: This spec MUST declare one descriptor in the form of spec 011 for each operation it owns, each
  with its title, its description and the annotations generated from it, stage-gate class `none`, execution
  mode `sync`, no idempotency key and no flag:
  - `env.doctor`: access `read`, phase 3. `benchhand doctor` and the MCP tool both run it;
  - `env.setup`: access `admin`, phase 3, run by `benchhand setup`;
  - `env.warm`: access `admin`, phase 4 with the provider environments, run by `benchhand doctor --warm`;
  - `rules.compile`: access `admin`, phase 3, run by `benchhand rules compile`, because a policy provider's
    rules change the gate policy;
  - `config.list`, `config.get` and `config.set`: access `admin`, phase 3, run by `benchhand config`. The
    agent reads the values that aren't defaults through `env.doctor` (FR-076).

  There is no `provider.trust` descriptor (FR-078; ADR-0026).

  The descriptor of `install` is spec 41's: `harness.install`, access `admin`, phase 6, in
  `contracts/harness/install.tsp`, run by `benchhand install`. Its payload is the file written, the change
  (`created`, `updated` or `unchanged`) and the registration.
  (Source: spec 011, FR-002, FR-006 to FR-008 and FR-011; owner, 2026-11-28; lead, 2026-11-28, from spec
  001's plan, Q3.)
- **FR-055**: No `admin` descriptor of FR-054 MAY be registered as an MCP tool. Each MUST run only from its
  command, through the chain of spec 011. (Source: spec 011, FR-007 and FR-022; owner, 2026-11-28.)
- **FR-056**: Each descriptor's input contract and payload contract MUST live in TypeSpec under
  `contracts/`. The payloads of `env.doctor`, `env.setup`, `env.warm` and `rules.compile` are
  the doctor report of FR-027, the setup plan and its outcome, the warm-up state, and one compile result per
  list, spec 002's `RuleListCompile`. The payloads of the `config` operations are the limit list of FR-075.
  The result MUST be the envelope. (Source: spec 011, FR-003,
  FR-009 and FR-010; ADR-0017; lead decision 002-M7; ADR-0024.)
- **FR-057**: Each descriptor's description MUST say what the operation does and its preconditions, not when
  to use it. (Source: spec 011, FR-005; design plan section 9.)
- **FR-058**: Each operation MUST report every input file it reads and every provider it calls, for the
  provenance step of spec 011:
  - `env.doctor`: `benchhand.toml`, the provider manifests, the supported FreeCAD list, the host
    configurations, and the project's profile for the FEA gate;
  - `env.setup`: the same, and the managed files and `product.yaml` that it writes through spec 003;
  - `env.warm`: the provider manifests and the providers whose environments it builds;
  - `rules.compile`: each rule list and the environment profile manifest.

  The edge MUST hand the chain the configuration files it read and the folders of the named roots
  `user-config`, `package` and `provider` (spec 011, FR-065), so that a file outside the project is reported
  under its root. This spec MUST add no validation, stage check, audit, provenance, cache or telemetry of its
  own. (Source: spec 011, conformance items 6 and 8, and FR-065; analyze C7.)

  Clarified 2026-12-21: the stamp covers the files that can change the operation's result; reads made to
  start the CLI and the reads of a run refused before it produces anything are outside it.

  Clarified 2026-12-24: `env.doctor` reads the host configurations of `benchhand install`. A project's
  `.mcp.json` is under the project root, so the stamp lists it with the bytes read. The user's host files lie
  outside every root and are read as the state of the machine, as `uv --version` runs, so the stamp doesn't list
  them.
- **FR-059**: A refusal of any operation of FR-054 MUST be an envelope, `error` with findings or `refused`
  with a reason and a next action, never a raised error. No operation MAY use an audit entry as an input.
  (Source: spec 011, conformance items 10 and 11.)
- **FR-060**: The catalogue entries of this spec's commands MUST use the descriptor vocabularies: `setup`,
  `doctor --warm`, `install`, `rules compile`, and the `config` commands access `admin`,
  and `doctor` access `read`. `mcp
  --container`, `install --container` and `doctor --clean` MUST move to the distribution capability. (Source:
  spec 011, FR-016; owner, 2026-11-28, clarify.)

**Configuration: `benchhand.toml`**

- **FR-061**: This spec MUST own `benchhand.toml`, the configuration file. A project's file MUST live at the project root, beside the record folder. A user's file MUST live in the user configuration directory of the platform.
  - Each layer MAY set settings, by plain precedence: a setting in the project's file overrides the same setting in the user's file, and a `--limit` option overrides both for a registered limit (FR-072). No other setting has an option or an environment variable.
  - Runnable providers MUST come only from installed plugins and from `providers.manifests` in the user's `benchhand.toml`.
  - A project's `providers.manifests` entry MUST give the warning `settings.provider_unauthorized` and add nothing. Its fix names the user's `providers.manifests`.
  - `providers.select`, a list of provider names, narrows the set, and a project's value overrides the user's. When the merged config sets the key, only the providers whose manifest name it lists are used, and every other provider stays unstarted. When no file sets the key, every runnable provider is used. An empty list selects none. A listed name that no runnable provider has grants nothing and gives the warning `settings.provider_not_selectable`. A refused item of the list is dropped and the key still counts as set, so a refusal never widens the selection.
  - A project's file MAY also override a provider's deadlines.

  This spec's loader hands spec 010's discovery only the runnable providers. (Source: lead decision, 2026-11-28, from spec 011's plan; design plan sections 6 and 8; provider protocol, section 8; ADR-0026, cut 1.)
- **FR-062**: The shape of `benchhand.toml` MUST have one source in TypeSpec under `contracts/`, with its
  models generated. It MUST compose the settings that other specs define, each in its own table:
  - the audit retention setting of spec 011 (`AuditSettings`, `retention_days`), whose default is spec
    011's;
  - the provider list and the deadline overrides of spec 010;
  - the job journal retention setting of spec 004 (`JobSettings`, `journal_retention_days`), whose default
    is spec 004's;
  - the settings that later specs add, such as the container runtime of distribution (list item 42).

  No spec MAY write a copy of the file's shape. (Source: ADR-0017 and constitution II. The
  tables come from spec 011's FR-047, spec 010's FR-044 and spec 004's FR-009. The lead added spec 004's on
  2026-11-28, from its plan's M8.)
- **FR-063**: Each `benchhand.toml` MUST be validated on its own against the contract before the files are
  merged, so a valid project value can't hide a broken user value. A file that doesn't parse or fails its
  contract MUST give a named finding with its file, its line, the key and the expected type (FR-065). `doctor` MUST report it as a failed check with that finding. A missing file MUST give
  every setting its default. (Source: RULE-08; IR-085; analyze C9, S3.)

**Tunable limits (ADR-0024)**

- **FR-071**: This spec's loader MUST own one registry of named limits, in `benchhand_core.config.limits`.
  Every spec MUST register each of its limits there, and MUST NOT hard-code a limit's value in its own module.
  An entry MUST hold:
  - its name, `<table>.<field>` in `benchhand.toml`, such as `jobs.writer_wait_ms`;
  - its owner;
  - its default and its minimum, from the owner's generated settings model (FR-062);
  - a hard ceiling, in code beside the entry;
  - its unit.

  A value that a published contract, a protocol or a computed budget fixes MUST NOT be registered. Its owner
  lists it as non-tunable, with the reason. (Source: ADR-0024, decisions 2 and 6.)
- **FR-072**: A limit's value MUST come from these sources, each overriding the ones before it: its default,
  the user's `benchhand.toml`, the project's `benchhand.toml`, and a `--limit <name>=<value>` option. Every
  command MUST accept `--limit`, more than once. A `--limit` MUST apply only to the CLI command it is given on,
  and MUST never be written. On `benchhand mcp`, which the user runs, it applies to that server for its life.
  An MCP caller MUST NOT be able to pass a limit per call, so no tool input carries one. No environment
  variable sets a limit. (Source: ADR-0024, decision 3.)
- **FR-073**: The loader MUST check each layer's value against the entry's minimum and ceiling, after the
  contract check of FR-063 for that file. The check MUST hold for every layer, the user's file and `config set`
  included. A value outside them MUST be refused with `settings.limit_out_of_range`, naming the source, the key
  and the allowed range. The same rule MUST hold for a limit's file value that the contract check of FR-063
  prunes from its layer, such as one of the wrong type, refused with that check's own finding.
  - A command that reads the limit MUST refuse with the finding; `doctor` MUST report it and go on, as a
    failed `config` check. A finding names the file and the key, and never quotes the value (FR-065).
  - A `--limit` out of range, or one whose name no entry has (`settings.limit_unknown`), MUST be a usage
    error by FR-064.

  (Source: ADR-0024, decision 4; lead, 2026-11-29; owner ruling, 2026-12-05: a bad limit value refuses.)
- **FR-074**: Precedence MUST be plain: each later layer overrides the earlier ones, within each entry's
  minimum and ceiling (FR-072, FR-073). A project's file MAY raise or lower any limit, and there is no
  `project_may_raise` field and no `settings.limit_project_raise` warning. A limit setting that became a fixed
  constant, or was removed (ADR-0024, amendment), is a retired key. A retired key in either file MUST give the
  warning `settings.retired_key`, naming the file and the key, and its value MUST be ignored. It is never an
  unknown-key error, and the loader never accepts it as a setting that does nothing. An unknown key is still
  an error. (Source: ADR-0026, cut 8; ADR-0024, amendment.)

  Superseded (ADR-0026): the project-may-raise rule of the earlier text.
- **FR-075**: `config list`, `config get <name>` and `config set <name> <value>` MUST read and write the
  registry's values:
  - `list` and `get` MUST show each limit's value, default, minimum, ceiling and source. The source is the
    default, the user's file, the project's file or `--limit`. `--project DIR` names the project whose file
    joins the merge, as FR-011 says, and outside a project the merge has no project layer;
  - `set` MUST write the user's file, or with `--project DIR` that project's file. It MUST write through
    `tomlkit`, so the file keeps its comments, its order and its layout, and it MUST change no other key. It
    MUST create a missing file;
  - `set` MUST refuse, before it writes, a name that no entry has and a value out of range, with the codes of
    FR-073. A retired key is refused as a name that no entry has.

  (Source: ADR-0024, decisions 1 and 8.)
- **FR-076**: `doctor`'s `config` check MUST list, as facts, each limit whose value isn't its default, with
  its value and its source. A file is shown by FR-065. The check MUST report each refused or ignored value as a
  finding. (Source: ADR-0024, decision 9.)
- **FR-077**: This spec's own limits have no registry entry. Superseded by ADR-0026 and security cut S24: the probe
  timeout and output cap of FR-066 and the download and extraction bounds of FR-068 are fixed constants in
  `benchhand_core.env.limits`, each at its old default, and the walk of FR-069 has no bound. The
  keys `doctor.probe_timeout_s`, `doctor.probe_max_output_bytes`, `setup.download_timeout_s`,
  `setup.download_max_bytes`, `setup.extract_max_bytes`, `setup.extract_max_entries`, `rules.max_walk_entries`,
  `rules.max_walk_depth` and `rules.max_lists` are retired and give `settings.retired_key`, and `config/benchhand`
  0.12.0 has no `doctor`, `setup` or `rules` table. The earlier text required the probe timeout and the download
  bounds as registry entries, with the names and ceilings of research R16. (Source: ADR-0024; bead `bhn-3muc.1`.)

**Output, diagnostics and limits**

- **FR-064**: The CLI MUST handle each kind of outcome by one documented row:

  | Outcome | stdout | stderr | Exit |
  | --- | --- | --- | --- |
  | usage error, before any call | nothing | the usage message | 2 |
  | edge failure before dispatch, such as an unreadable registry | with `--json`, one `error` envelope whose first finding is `infra.`; otherwise nothing | the finding | 2 |
  | input that doesn't parse | the `error` envelope with the finding | nothing more | 1 |
  | a refusal by the chain or the tool | the envelope | nothing more | by FR-006 |
  | a refusal by the edge before either call, from `require_project`: a command that needs a project (`doctor --warm`), run outside one (FR-011) | with `--json`, the one `refused` envelope; otherwise two lines of text | nothing more | 1 |
  | a tool result | the envelope, or the text output | progress and logs | by FR-006 |

  The table holds for both modes, and FR-008 and FR-009 follow it. Without `--json`, stdout holds the text
  output of FR-009 in place of the envelope, on the rows that print one. A usage error prints nothing on stdout
  in either mode, and an edge failure before dispatch prints only its finding on stderr without `--json`.
  (Source: FR-005 to FR-009; analyze C5; analyze check C5.)
- **FR-065**: A finding, fix or doctor fact that this spec produces MUST keep its code, a location and an actionable fix. Each doctor check MUST take its facts from its own list of named facts, such as the FreeCAD version and the supported versions. A tool's own findings follow their producer (spec 011, FR-066). (Source: constitution X; analyze S3; ADR-0026.)
- **FR-066**: Each doctor check MUST either inspect passively, by reading a file or looking up a path, or run
  one named local probe, such as `uv --version`. A probe MUST NOT use the network and MUST NOT import provider code
  into core. It MUST end within a time limit of a fixed 5 seconds. Its output cap is a fixed 64 KiB over both pipes. Both are
  constants in `benchhand_core.env.limits` (`PROBE_TIMEOUT_S`, `PROBE_MAX_OUTPUT_BYTES`); the keys `doctor.probe_timeout_s`
  and `doctor.probe_max_output_bytes` are retired (superseded by ADR-0026 and security cut S24; ADR-0024,
  amendment). A check MAY declare smaller ones. A probe that passes either limit MUST give the check `unknown` with the finding
  `doctor.<check id>.probe_timeout` or `doctor.<check id>.probe_output`. (Source: analyze S6; CWE-400;
  CWE-426.)
- **FR-067**: A setup plan MUST carry a digest of its resolved project root and its steps. The plan that the user approves, at the prompt or in the output that a `--yes` run prints before it applies, MUST show the project root and each step. An apply MUST carry that digest back, and setup MUST recompute the plan and refuse a different digest with `setup.plan_changed` and the new plan, changing nothing. The fix is "preview again". The rule MUST hold for `--yes` as well as for a yes at the prompt. The wire shape is unchanged, so a digest made by an older plan meets the same refusal. The owning services keep their own checks of paths and branches. (Source: analyze S2; ADR-0026.)
- **FR-068**: Spec 28's managed download MUST check its SHA-256 and extract inside the staging folder. A tar MUST extract with the stdlib `data` filter, and a zip MUST refuse a member name that escapes. Extraction MUST stop at the fixed expanded-bytes cap (8 GiB) and the fixed entry cap (200,000). The result MUST be published with one atomic rename. A failed or interrupted download MUST clean up its staging and leave a working install as it was. It MUST also hold these bounds:
  - the transfer deadline: a fixed 30 minutes (`DOWNLOAD_TIMEOUT_S`; the key `setup.download_timeout_s` is retired);
  - the bytes fetched: a fixed 2 GiB (`DOWNLOAD_MAX_BYTES`; the key `setup.download_max_bytes` is retired).

  Superseded by ADR-0026 and security cut S24: the four bounds of this requirement are constants in
  `benchhand_core.env.limits` (`DOWNLOAD_TIMEOUT_S`, `DOWNLOAD_MAX_BYTES`, `EXTRACT_MAX_BYTES`,
  `EXTRACT_MAX_ENTRIES`), and the keys `setup.extract_max_bytes` and `setup.extract_max_entries` are retired too.
  The values are unvalidated estimates, to be measured when spec 28's download lands in Phase 4. Passing one MUST fail only that step, with a finding, while setup runs the other steps it may (FR-035). (Source: analyze S4 and S7; ADR-0026; ADR-0024, amendment.)
- **FR-069**: `rules compile` MUST read and write only paths that resolve under its root. A project's list gets its bundle beside it in the project's `rules/`, by spec 002's compile, confined by spec 002's FR-046. Spec 002's compile operation bounds each list: its source size, its compile time, a fixed 10 seconds that is not a setting, and the tool's output (spec 002, FR-048). Passing one gives spec 002's finding for that list and no bundle for it. The walk has no entry, depth or list-count bound (ADR-0024, amendment). (Source: analyze S5 and S7; ADR-0026.)
- **FR-070**: Each call that a command makes through the chain MUST leave one audit entry when the audit log
  can be written, and spec 011's `chain.audit.not_written` finding when it can't, with the outcome unchanged.
  A command can make more than one call, as `setup` does. Help, a usage error and an edge failure before
  dispatch MUST make no call. The audit is best effort and isn't tamper-evident (spec 011, FR-043 and
  FR-068). (Source: analyze C6; owner, 011 S5.)

### Key Entities

- **Command**: one entry of the CLI's list, with its role: launcher, admin, read-only, provider or dev.
  Each has its arguments, whether it can write, and its flag, if any.
- **Exit code mapping**: the documented code for each envelope status and verdict, 2 for an `error` whose first
  finding is under `infra.`, and 2 for usage errors.
- **Flag**: a typed definition with its key, default, kind, owner and removal date. The flags file chooses
  its variant.
- **Flag decisions**: every flag, decided once for a run and passed on.
- **Configuration file**: `benchhand.toml`, a user's and a project's, whose tables hold the settings other
  specs define, such as audit retention and the provider list.
- **Limit**: one registry entry: its name, owner, default, minimum, ceiling and unit.
- **Limit value**: a limit's value in force for one command, with the source that set it.
- **Doctor report**: the checks, their statuses and fixes, the overall status folded from the required checks,
  the benchhand version and the elapsed time. `doctor --json` and `env.doctor` give the same report.
- **Doctor check**: one thing checked, with its owner, whether it is required, its status, its reason for a
  skip or an unknown, and its fix.
- **Fix**: the step that resolves a failed, warned or unknown check, which a user with uv can run.
- **Setup plan**: the ordered steps that setup would take, each with its reason and what it downloads, and the
  digest of what the user reviewed.
- **Consent**: the user's yes at the prompt, or `--yes`. Without it, setup changes nothing. The FreeCAD
  download has its own yes, which the user can decline.
- **Supported FreeCAD entry**: a version on the shipped list, with its platforms, download URLs, SHA-256
  and status (`supported`, `deprecated` or `removed`).
- **Policy change**: a new mode for a gate or the default, or a new rigor, made through the policy service,
  with the decision record that the service writes.
- **Read-only subcommand**: a CLI adapter generated from one read tool's descriptor and contracts.
- **Provider subcommand**: a `[cli]` entry of a provider manifest, mounted under the provider's name. It
  diagnoses, or administers the provider's own environment.
- **Tool descriptor**: spec 011's declaration of one operation: its name, access, stage-gate class,
  contracts, execution mode, phase and flag.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In the doctor tests, 100% of failed, warned and unknown checks carry a fix, and 0 fixes across
  all commands name mise.
- **SC-002**: For the same machine state, `doctor --json` and `env.doctor` give the same checks, statuses
  and fixes in 100% of the doctor tests.
- **SC-003**: Plain `doctor` leaves a temporary `HOME` and project unchanged, apart from its audit entry. It runs only its fixed local probe commands, none of which uses the network, and makes 0 network requests. A test compares both trees before and after and pins the probe list; there is no OS sandbox. (Amended 2026-12-20, owner decision on #731.)
- **SC-004**: `setup` without consent downloads 0 bytes, and 100% of downloads whose SHA-256 doesn't match
  the list are refused. With the FreeCAD download declined or failed, setup leaves 0 usable FreeCAD from it
  and still installs every step that doesn't need FreeCAD. After a failed download, 100% of `doctor` reports
  carry a finding that names `benchhand setup`.
- **SC-005**: Across the CLI tests, 0 commands print a traceback on malformed input, and 0 exit 2 for
  anything other than a usage or infrastructure error.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct failure class: malformed input of each kind the parser distinguishes (exit 1, FR-064), a usage error and an infrastructure error (each exit 2); and the negative cases that must not exit 2, an ordinary tool error (first finding not `infra.*`) and a refusal, each exiting 1. An `infra.*` finding makes an error exit 2 only as the first finding, so one case has an `infra.*` finding after another. A command inventory can't prove that distinction, so the full listing of commands is checked once statically for the rest.
- **SC-006**: 0 MCP tools change a gate mode, the default or the rigor, and 100% of `policy set` calls that
  set `design_freeze` or `release` to `auto` are refused with nothing written.

  *Removed 2026-12-24 (owner, bead `bhn-dvcjf.9`).* `policy set` no longer exists (FR-001), so this criterion is history and measures nothing.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: a `policy set` that sets `design_freeze` to `auto`, one that sets `release` to `auto`, and an MCP tool that tries a gate mode. That no MCP tool changes a gate mode, the default or the rigor is checked once statically over the registered tools.
- **SC-007**: For every tool of Phase 3 that both the `debug` and the `mcp` surfaces offer, `debug call` and a
  scripted MCP client give the same status, verdict, findings and payload for the same input and project state,
  with per-call metadata such as audit ids, timestamps and durations left out, for results under spec 008's
  bound. For a job tool, the MCP side is the starting call followed by the retrieval of the final result.
- **SC-008**: `rules compile` compiles a synthetic policy provider's rule lists, and the host loads the bundle
  with 0 refusals. A project's own rule lists load with 0 runs of the command. When the command compiles a
  project's lists, 100% of its bundles are byte-identical to the host's compile of the same lists.
- **SC-009**: 0 read-only subcommands write a record file, decision or sealed version, and the drift check
  between each subcommand and its tool's contract is clean.
- **SC-010**: On macOS arm64 and Linux x86_64, a user with only uv and an agent host gets a passing
  `doctor` by running only the commands that the fixes name.
- **SC-011**: The acceptance tests of IR-085 and IR-164 pass.
- **SC-012**: The descriptors of FR-054 pass spec 011's descriptor check, and 0 `admin` descriptors are
  registered as MCP tools. Every chained call of an `admin` command leaves an audit entry when the log can be
  written, and spec 011's `chain.audit.not_written` finding when it can't; help and usage errors make 0 calls.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: one chained `admin` call with its audit entry, one with an unwritable log and its `chain.audit.not_written` finding, and, making no call, one help request (returned by the early help branch) and one usage error (rejected on the normal invocation path). The descriptor check and the list of registered MCP tools are full listings, checked once statically.
- **SC-013**: `config set` on a file with comments leaves every comment and every other key byte for byte. In
  the loader tests, 100% of values above a ceiling or below a minimum are refused, at each of the three layers.
- **SC-014**: Removed (ADR-0026). `provider trust` and the pins are gone.

## Assumptions

- **Phases.** This spec is Phase 3 work: the shared behaviour, flags, `doctor`, `setup`, `policy`, `rules
  compile`, `debug call` and the read-only subcommands whose tools exist then. `serve` arrives with Phase 5,
  `install` with Phase 6, and provider subcommands with Phase 4. The managed FreeCAD download in `setup`
  waits for the FreeCAD provider of spec 28 (Phase 4). Until then the FreeCAD check reports `unknown`
  (FR-030). The FreeCAD check isn't required, so that `unknown` doesn't make the report unknown (FR-022).
- **The record folder.** ADR-0023 renames the authored folder from `hw/` to `design/`. Until bead `bhn-aef`
  lands, the code reads and writes `hw/`.
- **Decided at clarify.** The owner answered the five questions on 2026-11-28 (see Clarifications). The
  catalogue's open questions `cli-command-list`, `read-only-cli`, `setup-over-mcp`,
  `container-launcher-phase` and `new-project` are settled for this spec.
- **Working without FreeCAD.** A declined or failed FreeCAD download leaves the rest of the setup in place
  (FR-035). A user who works without FreeCAD can still run `doctor` and the server.
- **Doctor checks the machine.** It doesn't check a project's policy, rules bundle or managed files. The
  server compiles a project's rule lists itself, and the flow's own refusals name the fix for the rest.
- **Policy is not a security control.** `policy set` is the one command that changes gate modes. An agent
  with a shell could run it, and benchhand doesn't prevent that (ADR-0003).
- **`debug call` is a development path.** It reaches every tool except the `admin` descriptors, the
  transition tool included, under the same rules as an MCP call. It adds no rights of its own.
- **The flags file is a release switch.** It ships inside the package. A user of a release doesn't toggle a
  flag. Turning one on is for developers of benchhand.
- **The celcheck wheel.** This spec's Phase 3 CI builds the `benchhand-celcheck` wheel from `tools/celcheck/`
  and runs the install smoke test of `rules compile` from it once, as the design plan's Phase 3 places it.
  Distribution (list item 42) publishes the wheel in Phase 7 and runs the same test in the container image.
  Without an installed wheel the command uses a repository build that is selected explicitly (spec 002).

Other specs own these, and this spec depends on them:

- **Tool descriptors and the chain** (`011-tool-contract-middleware`): the descriptor form, the meaning of
  `admin`, the six steps every operation passes, the audit entry of every call, and the audit retention
  setting that `benchhand.toml` holds.
- **The MCP server** (spec 24, not yet written): `benchhand mcp`, the tools, registering descriptors as MCP
  tools, hosting the chain that `debug call` goes through, project resolution, and the `project.*` tool that
  creates a new project's record (or the GROUND spec).
- **Provider runtime** (`010-provider-runtime`): provider environments, their warm-up and its progress,
  manifests, workers, and running a provider's subcommand, which only diagnoses or administers the
  provider's own environment. `doctor` reports on them. It also defines the provider settings of
  `benchhand.toml`, and its discovery enforces the project authority rule of FR-061.
- **FreeCAD runtime** (spec 28): the FreeCAD lookup, the supported list, the managed download with its
  SHA-256 check and the rules of FR-068, and version gating.
- **The flow engine and gate policy** (`001-flow-engine-gate-policy`): the policy service and its refusals,
  the `policy.get` read tool, and the `policy.set` admin operation with its descriptor and contracts.
- **The CEL rules pipeline** (`002-cel-rules-pipeline`): the compile operation, the server's compile of a
  project's own lists, the bundle and where it lives.
- **Project storage** (`003-project-storage`): the managed files that `setup` restores, and the main line
  that it records.
- **Jobs** (`004-jobs`): the job journal retention setting that `benchhand.toml` holds.
- **The result envelope** (`008-result-envelope-guidance`): the envelope that `--json` prints.
- **The preview host** (spec 38): `benchhand serve`.
- **Harness integration** (spec 41): what `install` writes for each host, its descriptor, and where `doctor`
  finds it.
- **Record migration** (spec 46): the migration behind `record migrate`, and its descriptor.
- **Distribution** (spec 42): publishing the `benchhand-celcheck` wheel, its install smoke test in the
  container image, the container launcher and image, and building the release.

Out of scope:

- `benchhand mcp --container`, `install --container` and `doctor --clean`, and doctor's container checks,
  which go to distribution (list item 42) with the image (owner, 2026-11-28, clarify).
- Creating a new project's record, which an MCP `project.*` tool does, in spec 24 or the GROUND spec (owner,
  2026-11-28, clarify).
- Qualifying a new FreeCAD version, which is a release task in CI (design plan section 8).
- The capability probe, which is a development tool and isn't shipped (ADR-0016).

## Current state

On `main` at `9836b3ac`, which changed nothing in the CLI since `bb817137`:

- **The CLI.** `packages/benchhand` has a Typer app with two commands:
  - `version` prints the package version;
  - `record migrate [HW] [--apply] [--resume] [--undo BACKUP]` is a dry run by default. It prints each
    change with its diff, then its findings with their fixes, then the counts. It exits 1 on a refusal and 2
    on bad arguments.
- **Flags.** `flags.py` defines one typed flag, `record-migration`: a release flag, owner `sjors`, to be
  removed by 2027-02-26, default off. The `record` group decides every flag once per run and passes the
  decisions on. With the flag off, `record migrate` refuses with `feature.disabled`, names the flag and the
  file, and changes nothing.
- **The flags provider.** `flag_provider.py` is an in-repo OpenFeature provider. It reads `flags.yaml`, in
  the flagd format, on each evaluation, and serves a flag's default with an error code when it can't serve
  the flag. `flags.yaml` sets `record-migration` off. The flagd provider was replaced with it on the owner's
  decision of 2026-11-27, and bead `bhn-2dm` records the docs still owed.
- **Tests.** `test_cli_record_migrate.py` (6 tests) and `test_flags.py` (6 tests).
- **Contracts.** The envelope, finding and provider manifest contracts exist. The manifest has the `[cli]`
  entries, and the protocol has `cli/run`. No doctor report contract and no `benchhand.toml` contract exist
  yet.
- **Built elsewhere.** The provider runtime and the FreeCAD provider, with `freecad-versions.toml` and the
  managed install, sit on unmerged branches (`docs/phases/phase-0-1.md`, Phase 4 work).
- **Not built.** `mcp`, `serve`, `install`, `doctor`, `setup`, `policy`, `rules compile`, `debug call`, the
  read-only and provider subcommands, `env.doctor` and the descriptors of FR-054.
- **Catalogue.** It lists 30 CLI commands: 2 built, 15 planned and 13 proposed read-only adapters. Its open
  questions `cli-command-list`, `setup-over-mcp`, `container-launcher-phase`, `new-project` and
  `read-only-cli` are still open there; the owner settled them for this spec on 2026-11-28.
