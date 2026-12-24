<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: CLI, setup and doctor

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

Each entry states the decision, why, and what else was weighed. Facts carry a pointer. An entry marked
"untested" has not been run here.

## R1. Where the code lives

- **Decision**:
  - The command line is the edge, in `packages/benchhand/src/benchhand/cli/`. `cli.py` becomes that package,
    and the entry point changes from `benchhand.cli:app` to `benchhand.cli:main`
    (`packages/benchhand/pyproject.toml:11`).
  - The edge parses arguments, decides the flags once, resolves the project and the configuration paths, builds
    spec 011's `CallContext`, calls `Chain.call`, renders the envelope and exits by the mapping of R4. It holds no
    tool logic.
  - The tool bodies live in `benchhand-core`: the doctor service and the setup planner in
    `benchhand_core/env/`, the `benchhand.toml` loader in `benchhand_core/config/`, and the `rules.compile` body
    beside spec 002's compile operation.
- **Rationale**:
  - FR-026 needs one doctor service for `doctor --json` and the `env.doctor` tool. Spec 24's server and the CLI
    both live in `packages/benchhand` (`docs/design-plan.md:79`), but every other spec puts its tool bodies in
    core: spec 001's engine, spec 003's storage, spec 011's chain.
  - Constitution, "Feature flags": only the edge evaluates a flag. Spec 003's plan keeps the reading of
    `BENCHHAND_STATE_DIR` at the edge as well, and core takes values. The configuration loader follows that
    rule: core takes the two file paths, and the edge finds them.
- **Alternatives**: the doctor and setup bodies in `packages/benchhand`, as the design plan's reference map
  suggests (`docs/design-plan.md:495`). That map predates spec 011's chain. Bodies in the edge package would
  sit outside the core that the chain and the server call, and the read-only commands would import the CLI.

## R2. Building commands at run time

- **Decision**: the fixed commands are Typer commands. The read-only subcommands (R3) and the provider
  subcommands (R12) are built at start as `typer.core.TyperCommand` and `typer.core.TyperGroup` objects, and
  added to the click group that `typer.main.get_command(app)` returns. `main()` builds that group and runs it.
- **Rationale**: a probe against the locked Typer 0.29.2 and click 8.5.1 (`uv.lock:1459`, `uv.lock:286`), run
  in a scratch directory:
  - a `TyperCommand` added to the group runs, is listed in `--help`, and exits 2 on an unknown option;
  - a plain `click.Command` added the same way exits 1 on an unknown option, because Typer's error handling
    doesn't cover it. So the generated commands must be Typer's classes, or FR-005 breaks.
- **Alternatives**: generating Python source for each read-only command at build time. That writes a second
  copy of each input contract into the repository, against ADR-0017.

## R3. The read-only subcommands

- **Decision**:
  - One table in `cli/readonly.py` maps each command of FR-049 to its tool name, for example
    `("parts", "list")` to the tool spec 003 names for it. The table holds names only, no fields.
  - At start, the edge keeps only the rows whose tool is in spec 011's registry with access `read`. A tool
    that isn't built yet gives no subcommand (FR-049, "arrives with its tool").
  - Each subcommand's options come from the tool's bundled input schema in
    `benchhand_contracts/tools/<tool>.input.schema.json` (spec 011, R3). Each top-level property becomes
    `--<name>`. A scalar or enum option takes one value. An array of scalars repeats. Any other property takes
    a JSON value. `--input FILE|-` gives the whole arguments object.
  - The edge converts an option's text to the schema's JSON type when the text parses as that type, and
    otherwise passes the text unchanged. It never rejects a value: spec 011's validation step does that and
    gives the named finding (FR-007).
  - A contract test checks the table against the catalogue's `role: read-only-adapter` entries, and checks that
    every listed tool in the registry is `read` (SC-009).
- **Rationale**: the options follow the contract with no hand edit (US7, scenario 1). The table is the one fact
  the contract can't hold: the command words chosen for each tool.
- **Alternatives**:
  - A `cli` field in spec 011's `ToolDescriptor`. It puts a CLI spelling into every tool's contract, and spec
    011 is already planned without it.
  - Deriving the words from the tool name. `version.parts` can't give `parts list`.

## R4. Exit codes

- **Decision**:
  - One function in `cli/exit_codes.py` maps an envelope to its code. The table is spec FR-006, and
    `docs/cli.md` documents it.
  - Click's usage errors exit 2 before any call. An edge failure outside the chain, such as an unreadable
    `registry.json`, prints one finding on stderr and exits 2.
  - The envelope gains no exit code field. The status and the verdict carry the code through the documented
    table (owner question Q1).
- **Rationale**:
  - FR-045 needs exit 2 for a missing compile tool, and that refusal is an envelope from the tool body
    (checklist item 10). Something in the envelope must mark it. A code class is the smallest mark, and the
    finding contract's code pattern already allows it (`contracts/common/finding.tsp:18`).
  - IR-085's acceptance asks for "the one documented code for that status, which the result also carries"
    (`docs/migration/issue-register.yaml:2797`). The status is what the result carries.
- **Alternatives**:
  - An `exit_code` field in the envelope. It is meaningless for MCP clients, and spec 008 owns the envelope.
  - A list of infrastructure codes in the CLI. A second list goes stale as tools add codes.
- **Settled**: the lead's decisions 009-Q1 and 009-Q2 adopt this entry (spec FR-006). Spec 010 puts an `infra.`
  finding first for a provider that can't start or answer (ledger 010-M4), so the CLI keeps no list of codes.
  The edge failure row and the other output rows are spec FR-064.

## R5. Output

- **Decision**:
  - With `--json`, stdout gets exactly one envelope, serialised from the generated model, on each row of spec
    FR-064 that prints one. Progress and logs go to stderr through the `logging` module. FR-064 is the rule for
    both modes: a usage error prints nothing on stdout, and an edge failure before dispatch prints its finding
    only on stderr without `--json`.
  - Without `--json`, the text renderer prints, for each finding in envelope order, one line
    `<severity> <code> <location>: <message>`, and its fix on the next line as `  fix: <action>`, as
    `record migrate` does today (`packages/benchhand/src/benchhand/cli.py:102`). A command adds its own payload
    lines, such as the doctor's check table, before the findings.
  - The renderer keeps the envelope's finding order. Spec 008's builder sets it (spec 008, FR-008), so the first
    actionable finding is first (FR-009).
  - Results on the command line are not cut. The owner settled spec 008's question Q3 on 2026-11-28: the bound
    applies to MCP results only (spec FR-008; spec 011, FR-063).
  - A finding, fix or doctor fact that this spec produces copies no secret-bearing value, source text, raw
    subprocess output or full host path, and a path under the home folder shows as `~` (spec FR-065). Spec
    011's output allowlists cover the chain's own outputs (011 FR-066; its seeded-secret test is superseded by ADR-0026).
- **Rationale**: FR-008 and FR-009. Keeping the order rule in one place avoids a second sort in the CLI.

## R6. `benchhand.toml`

- **Decision**:
  - The contract is `contracts/config/benchhand.tsp` (plan, Contracts). It is closed: an unknown table or key is
    a finding, so a typo can't be silently ignored.
  - The loader in `benchhand_core/config/` reads each file with `tomllib`, validates each file on its own as a
    partial config with `benchhand_contracts.validation.violations()`, then merges the project's file over the
    user's per table key. Validating each file first keeps a valid project value from hiding a broken user value
    (analyze C9). A missing file adds nothing. Defaults come from the generated models, so each owner's default
    stays in its own contract.
  - The edge finds the files: `<project>/benchhand.toml`, and `benchhand.toml` in
    `platformdirs.user_config_path("benchhand")`. `platformdirs` becomes a direct dependency of `benchhand`. It
    is MIT-licensed, and `uv.lock:881` already holds 4.14.8 as a dependency of a dev tool.
  - A line for each finding (FR-063): a parse error's line comes from the `tomllib` message. On Python 3.12 the
    exception has no `lineno` attribute, and the message ends in `(at line N, column M)` (probe). A contract
    violation's line comes from a small locator that maps the violation's JSON pointer to the line of its key or
    table header in the source text. The finding names the key and the expected type, never the value (spec
    FR-063, FR-065).
  - No setting of this spec has an environment variable. `--limit` sets a registered limit for one command
    (R16). An owner that adds a variable, such as spec 42's `BENCHHAND_CONTAINER_RUNTIME`, applies it over
    the loaded value at the edge.
- **Rationale**: FR-061 to FR-063. `tomllib` is in the standard library, so reading needs no dependency.
- **Alternatives**: `tomlkit` for reading, which keeps positions. Only error lines need positions, so reading
  stays on `tomllib`. Since ADR-0024, `tomlkit` is the writer of `config set` (R16).

## R7. The doctor service

- **Decision**:
  - The service runs a fixed list of check sources. Each source belongs to one owner and returns one or more
    `DoctorCheck` results (data model). The service folds them into the report by FR-022 and times the run.
  - The sources and their owners:

    | Check | Owner | Required | Until the owner lands |
    | --- | --- | --- | --- |
    | `uv` | this spec | yes | built in Phase 3 |
    | `config` (`benchhand.toml`) | this spec | yes | built in Phase 3 |
    | `provider.manifest.<name>` | spec 010, FR-045 inspection | yes | `unknown`: provider runtime not installed |
    | `provider.environment.<name>` | spec 010, FR-036 | yes | `unknown`, as above |
    | `chromium` | the render provider, Phase 4 | yes | `unknown` |
    | `viewer.threejs` | the viewer, Phase 5 | no | `unknown` |
    | `freecad` | spec 28 | no (lead 009-Q4) | `unknown` |
    | `fea.solver` | the solver provider, Phase 4 | only with FEA on | `skip` with FEA off; `unknown` with FEA on |
    | `host.<harness>` | spec 41 | no | no check: no host is registered before `install` exists |

  - "Starts nothing" (FR-023) means: no provider process, no warm-up, no download, no build and no server. Each
    check inspects passively, or runs one named local probe (spec FR-066). The only probe in Phase 3 is
    `uv --version`, which writes nothing and uses no network. A probe has a time limit and an output cap, 5
    seconds and 64 KiB by default; these are estimates, to be confirmed by the doctor timing in the phase doc.
    A probe past either limit gives `unknown` with `doctor.<id>.probe_timeout` or `doctor.<id>.probe_output`.
  - The FEA gate reads `flow.profile.fea.enabled` from the project's `product.yaml` through the record service
    (`contracts/record/product.tsp:233`). A profile that fails its schema gives a failed `fea.solver` check with
    the validation finding.
  - Each check that warns, fails or is unknown carries its fix. A fix names `benchhand setup`, a `uv` command, or
    a manual step, and never mise (FR-010). A test scans every fix text the sources can produce.
  - Provisional texts (bhn-cegg, pending the owner): the fix and reason texts the sources produce beyond the
    contract's examples. A fix carries no external URL. The `uv` fixes are "Install uv with its official installer
    or your system's package manager, then run benchhand setup." (bhn-w4kce) and "Reinstall uv, then run benchhand
    doctor again.". The `uv` limit reasons say that `uv --version`
    didn't end within the time limit or wrote more than the output cap, with the fix "Check that uv --version
    ends on its own, then run benchhand doctor again.". The placeholder checks say "The <owner> isn't
    installed." with the fix "Upgrade benchhand to a version with the <owner>.". The `fea.solver` check has
    its own skip reasons and an `unknown` reason with "Upgrade benchhand to a version with the solver
    provider.". The doctor service's fallback checks use "Run benchhand doctor again; if the check stays
    unknown, report its id.". No install page exists in the 009 docs, so no fix points to one.
  - The envelope: status `ok`, verdict from the report's status, payload the report, and one finding per check
    that didn't pass or skip, with the check's fix as its `action`. Spec 008's builder orders them.
- **Rationale**: FR-019 to FR-031. The table makes each Phase 4 and later check a swap of one source.
- **Alternatives**: provider-contributed doctor checks through a hook. Spec 010's inspection already reports each
  provider's environment and needs (010, FR-045), so a second hook adds nothing.

## R8. Setup and consent

- **Decision**:
  - `env.setup` takes `apply`, `consent` and `download_freecad` (data model). The edge makes one or two calls:
    1. `apply: false` returns the plan. The edge prints it, on stderr when `--json` is set.
    2. With `--yes`, or a yes at the prompt, the edge calls again with `apply: true, consent: true`, and
       `download_freecad` set by `--yes` or by the separate FreeCAD prompt.
    3. Without a terminal and without `--yes`, when the plan has steps, the edge calls with `apply: true,
       consent: false`. The body refuses with reason `setup.consent_missing` and a next action whose text
       names `benchhand setup --yes`, with `needs_user: true`. The command exits 1 and makes no setup change;
       the chain writes its audit entry for each of the two calls (spec FR-070).
    4. A no at the prompt ends with the plan envelope from call 1, which exits 0: the user asked for nothing.
  - Call 2 carries `plan_sha256` from call 1. The digest covers the resolved project root path and
    the steps. The body recomputes the plan, and a different digest gives `refused` with `setup.plan_changed`,
    the new plan and the fix "preview again", so a changed root or step needs a new review (spec FR-067;
    superseded by ADR-0026: the digest no longer binds the folder's file-system identity). The plan printed before approval shows
    the root, each destination, the branch, and each download's URL and SHA-256. With `--yes` the two calls run
    in one invocation, the plan is printed first, and the check still applies.
  - A plan with no step exits 0 after call 1.
  - Steps run in plan order. A step that needs FreeCAD is skipped when the FreeCAD download is declined, failed,
    or refused on its SHA-256, and every other step still runs (FR-035). A failed step gives status `error`
    with its finding first, and the payload still lists every step's state. A declined download gives `ok` with
    a warning that names drawings, assemblies and FEA as unavailable, and the two fixes.
  - The steps come from sources, as the doctor checks do: spec 003's managed files and main line (Phase 3),
    the Linux system libraries (Phase 3, as a plan step only), and the Chromium, provider environment and
    FreeCAD steps from their owners in Phase 4. A source that isn't installed adds no step, and `doctor` reports
    its check as unknown.
  - The main line step calls spec 003's main-line service only when none is recorded, and is skipped with its
    reason when the project isn't a git repository.
- **Rationale**: the tool body can't prompt, because the same body runs over the chain with no terminal. Two
  calls keep each call honest and audited. Ported from `reference/skills/cad-flow/tests/test_setup.py:59`,
  `:66`, `:92`, `:104` and `:115`.
- **Not ported**: `test_setup.py:141`, `:183`, `:193` and `:206` stop all setup work when the CAD tool check
  fails. The owner reversed that on 2026-11-28 (spec Clarifications). `test_setup.py:224` to `:374` test the
  prototype's ignore and LFS rules, which are spec 003's managed files (003, B8).

## R9. `rules compile`

- **Decision**:
  - `rules.compile` takes `root`, the directory that holds the rule lists. The body finds each `*.celpolicy`
    under it, runs spec 002's one compile operation on each (002, FR-041; `compile_rule_list`, bead `bhn-9143`),
    and returns one `Cel.Bundle.RuleListCompile` per list, with reason `requested` (ledger 002-M7).
  - The walk and the writes stay under `root`: each path resolves under it (`inside()`), and only regular files are
    read (FR-069). The one write exception is a project list's bundle, which spec 002's compile writes under the
    project's `.benchhand/rules/` folder. Spec 002's operation bounds each list's
    source size, its compile time of 10 seconds and the tool's output (002, FR-048; spec FR-069).
  - Superseded by ADR-0026; see FR-069 and FR-077: the walk's 10,000-entry and 32-level bounds, the 256-list
    cap and the refusal to follow a link to a directory are not built. The earlier text read: "The walk visits
    at most 10,000 entries, descends at most 32 levels and follows no link to a directory, and one run compiles
    at most 256 lists. The walk bounds and the count are estimates, well above benchhand's own four lists, to
    be measured by the Phase 3 review run."
  - For a root under `design/rules/`, the body calls `compile_rule_list` with origin `project`, as a load does
    (002 FR-040 and FR-041; owner 009 Q6). That call writes each bundle under the project's
    `.benchhand/rules/`, with no MAC and no key (ADR-0026). The command and a load then write the same bytes for
    the same list and tool, through one compile path.
  - The compile tool is found by spec 002's lookup: the installed `benchhand-celcheck` distribution's binary
    first, then only an explicitly selected repository build, never a binary from the root, the working
    directory or `PATH` (002, `bhn-9143`; spec FR-044).
  - A missing tool, or one whose version isn't the pinned one, gives `error` with a finding coded
    `infra.celcheck.missing` or `infra.celcheck.version`, so the command exits 2 (R4). No bundle is written.
  - A type error gives `error` with the finding at its file, line and column, and no entry for that list. The
    other lists still compile.
  - A directory with no rule list gives `ok` with an empty list and an `info` finding, and exits 0.
- **Rationale**: FR-043 to FR-045. The search for the tool belongs to the operation, so the server's compile of a
  project's lists finds the same binary (002, FR-040).
- **The wheel in Phase 3**: CI builds the `benchhand-celcheck` platform wheel from `tools/celcheck/` and, on each
  supported CI target, installs `benchhand` and that wheel into a fresh environment with no Go on `PATH`. It
  runs `benchhand rules compile` once on the synthetic provider and loads a sample project, whose lists the host
  compiles with the installed binary (design plan, Phase 3; ADR-0020, Consequences). Publishing the wheel, and
  the same test in the container image, stay with distribution in Phase 7.

## R10. `debug call`

- **Decision**:
  - The edge loads spec 011's runtime registry with every tool body bound, in process, without starting the MCP
    server. The tool name argument is a choice among the names the `debug` surface offers, which leaves out
    `admin` descriptors (spec 011, FR-064). An unknown name, or an admin name, is then a click usage error: it
    exits 2 and lists the names on stderr. The chain's own `chain.dispatch.*` refusal stays the enforcement.
  - The arguments come from the positional JSON, or from stdin when it is `-`. Text that doesn't parse as JSON
    gives `error` with finding `cli.debug.json_invalid` at the argument, and exits 1. Valid JSON goes to
    `Chain.call` unchanged, so a schema failure or an over-budget argument is spec 011's finding.
  - A job tool's `pending` envelope goes to stderr. The edge waits for the job's end through spec 004's result
    operation and prints the final result, which spec 011's finaliser stamped and audited, on stdout (lead
    009-Q3; spec FR-048).
- **Rationale**: FR-046 to FR-048 and spec 011, FR-022. The CLI and the server share one registry, so the two
  paths can't drift (SC-007).

## R11. `policy get` and `policy set`

- **Decision**:
  - `policy get` calls spec 001's `policy.get` read tool through the chain, and prints each gate's mode, its
    source, and the decision of each relaxation.
  - `policy set <gate|default|rigor> <value> [--reason TEXT]` builds spec 001's `PolicyChangeRequest` from the
    generated model, and calls `policy.set` through the chain with surface `cli`. Each call holds one change, as
    the request does (001 plan, `contracts/policy/effective.tsp`). `--reason` gives the user's words that the
    decision record quotes.
  - A refusal by spec 001's service comes back as its envelope, and the command exits 1.
- **Rationale**: FR-040 to FR-042, and the lead's ruling on 001-Q3: spec 001 declares `policy.set`.

## R12. Provider subcommands (Phase 4)

- **Decision**:
  - At start, spec 010's mount (bead `bhn-07u5`) asks its manifest inspection for every `[cli]` entry, which
    starts no provider, and mounts each as `benchhand <provider> <name>` with its summary.
  - A provider whose name equals a core command of FR-001 isn't mounted. This spec owns that rule, with the
    finding `cli.provider_name_reserved`, and doctor shows it in that provider's manifest check (lead 009-M4).
    The rules for the names of a provider's own entries are spec 010's.
  - Running the subcommand calls spec 010's mount descriptor for the entry's access, through the chain. The body
    is spec 010's `cli/run` call.
- **Rationale**: FR-052 and FR-053; spec 010, FR-053 and A-15.

## R13. Proving that plain `doctor` writes nothing and uses no network

- **Decision**: the doctor API test runs `benchhand doctor` as a child process with `HOME`, the user
  configuration directory, the state directory and the project all in a temporary tree, under `strace -f`, which
  traces that process and every process it starts. The test fails on any traced call, in any process of the
  tree, that opens a file for writing, creates, renames, links or removes one, outside the audit entry under
  `logs/audit/`, and on any `connect`, `sendto` or `sendmsg` to an address other than a local socket. So a
  transient write that leaves no trace in a snapshot, and a network attempt by any call, fail too. A snapshot
  of each file's path, size and modification time, before and after, checks the end state as well. The test
  runs on Linux, where `strace` is installed in CI, and is skipped elsewhere with that reason. Injected probes
  prove the observer: a file created and removed again, a write by a child process, and a UDP send from the
  parent each fail it (analyze S6; analyze check S6).
- **Rationale**: SC-003. The prototype's equivalent mocks the installer calls
  (`reference/skills/cad-flow/tests/test_preflight.py:280`). This test checks the effect instead.

## R14. Flags

- **Decision**: this spec adds no flag. Each command and subcommand lands when its owner's tool lands, so nothing
  ships unfinished. `record migrate` keeps the `record-migration` flag (FR-018). The flag decisions move to
  `cli/edge.py`, decided once in `main()` before any command runs (FR-013).
- **Rationale**: constitution, "Feature flags"; spec 011, R15.

## R15. Prototype cases to port

| Prototype case | Behaviour | New test |
| --- | --- | --- |
| `reference/skills/cad-flow/tests/test_preflight.py:70` | a required failure fails the report and sets the exit code | `packages/benchhand-core/tests/env/test_doctor.py` |
| `test_preflight.py:78` | the JSON report carries the elapsed time | `test_doctor.py` |
| `test_preflight.py:83` | a required failure keeps its fix in the JSON and the text | `packages/benchhand/tests/test_cli_doctor.py` |
| `test_preflight.py:280` | plain doctor installs and fetches nothing | `packages/benchhand/tests/api/test_doctor_sandbox.py` (R13) |
| `test_preflight.py:429` | the command returns the report's exit code and its JSON | `test_cli_doctor.py` |
| `test_preflight.py:310` | the warm-up states missing, running, stopped and finished | `packages/benchhand-core/tests/env/test_warm.py`, Phase 4 |
| `test_preflight.py:328` | a background warm-up returns once it runs | `test_warm.py`, Phase 4 |
| `test_preflight.py:380` | a running warm-up is reused | `test_warm.py`, Phase 4 |
| `test_preflight.py:554` | a missing FreeCAD fails with the install fix; ported as a warning with the fix `benchhand setup` (lead 009-Q4) | `test_doctor.py`, Phase 4 with spec 28 |
| `test_preflight.py:209` | a cold Chromium reports the missing browser | `test_doctor.py`, Phase 4 with the render provider |
| `reference/skills/cad-flow/tests/test_setup.py:59` | a uv failure and an environment failure name different actions | `packages/benchhand-core/tests/env/test_setup_plan.py` |
| `test_setup.py:66` | setup never registers a host | `test_setup_plan.py` |
| `test_setup.py:92`, `:104`, `:115` | the Linux browser and OCP libraries: an install step on Debian-family systems, a manual step elsewhere | `test_setup_plan.py` |

Not ported:

- `test_preflight.py:34` and `:53`: host install receipts, spec 41's;
- `:102` to `:200`: the prototype's runtime probes per dependency set, which spec 010's environments replace;
- `:442` to `:542`: the FreeCAD lookup order, spec 28's;
- `:572` to `:628`: the solver probe inside FreeCAD, spec 28's and the solver provider's. IR-164's profile gate
  has no prototype test (`docs/migration/issue-register.yaml:4503`), so its tests are new.

The existing tests `packages/benchhand/tests/test_cli_record_migrate.py` and `test_flags.py` stay. Only their
imports change when `cli.py` becomes a package.

## R16. The limit registry (ADR-0024)

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md) and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). The "project may raise" column is dropped, because precedence is plain. A key that became a fixed constant or was removed is retired and gives `settings.retired_key`. The table below stays as history.*

- **Decision**:
  - **Libraries.** `tomllib` reads each layer and pydantic validates it, as R6 says. `tomlkit` 0.15 writes
    a `benchhand.toml`, keeping its comments and layout. `platformdirs` places the user's file. The ADR
    compares pydantic-settings, `tomlkit`, `tomllib`, dynaconf and `platformdirs`, and gives its reasons for
    not using pydantic-settings or dynaconf: both lose or don't type the provenance that `doctor` reports.
    `tomlkit` is MIT, has no dependencies, and joins `tests/test_package_licences.py`.
  - **The registry** is `benchhand_core.config.limits`: a `LimitEntry` per limit, with its name, its owner,
    its owner's generated settings field (which gives the default and the minimum), its ceiling and its unit.
    (Superseded by ADR-0026; see FR-074: the entry's `project_may_raise` field is gone.) An owner declares its entries in its own module (a `LIMITS` tuple), and the registry
    loads the owners listed in `benchhand_core.config.limit_owners` on its first read, publishing them all at
    once; it refuses a name declared twice and publishes nothing then. Core takes values. The edge parses `--limit`.
  - **Resolution.** After R6's per-file contract check, `resolve_limits(layers)` walks default, user file,
    project file and `--limit` for each entry. (Superseded by ADR-0026; see FR-074: a project value above the value
    the default and the user's file give is no longer ignored, and no entry sets `project_may_raise`.) It returns a `LimitValue` per entry, with
    its value and its
    source, and a finding for each refused or ignored value (FR-073, FR-074). A file finding carries the line
    from R6's locator. A `--limit` finding is a usage error at the edge.
  - **`benchhand config`.** `config.list` and `config.get` return a `Config.Limits.LimitList` payload from
    the resolved values. `config.set` resolves the target file and checks the value against the entry. It
    then edits the file with `tomlkit`: it parses the file, sets the one key in its table, and creates the
    table when missing. It writes the result through a temporary file and a rename in the same folder. Nothing else
    in the file changes.
  - **`doctor`.** The `config` check adds one fact per limit whose value isn't its default: the name, then
    the value and its source, with a file shown by FR-065.
  - **Owners' tables.** The settings model of each owner gives its limits' types, defaults and minimums
    (ADR-0017). An owner without a table adds one to `contracts/config/benchhand.tsp` as a minor version, as
    FR-062 allows. A task that builds a limit before the registry exists keeps the default as a constant
    marked `# STUB(<registry bead>)`, and this spec's swap task moves each one.
- **This spec's limits** (FR-077). Each ceiling is 16 times the default, and a depth's ceiling is 256
  (ADR-0024, decision 7):

  | Name | Default | Ceiling | FR |
  | --- | --- | --- | --- |
  | `doctor.probe_timeout_s` | 5 | 80 | FR-066 |
  | `setup.download_timeout_s` | 1,800 (30 minutes) | 28,800 (8 hours) | FR-068 |
  | `setup.download_max_bytes` | 2 GiB | 32 GiB | FR-068 |

  Superseded by ADR-0026 and security cut S24; see FR-077: all nine keys of this spec, `doctor.probe_timeout_s`,
  `doctor.probe_max_output_bytes`, `setup.download_timeout_s`, `setup.download_max_bytes`,
  `setup.extract_max_bytes`, `setup.extract_max_entries`, `rules.max_walk_entries`, `rules.max_walk_depth` and
  `rules.max_lists`, are retired keys that give `settings.retired_key`. The six `doctor.*` and `setup.*` bounds are
  fixed constants in `benchhand_core.env.limits`, each at its old default, and the `rules.*` walk has no bound
  (FR-069). The registry holds none of them, so the table above and its ceilings are
  kept as history. An earlier table listed all nine entries, each with "Project may raise: no".

  A check that declares a smaller probe limit keeps it, under FR-066.
- **Rationale**: FR-071 to FR-077. The resolution keeps each layer's findings apart, so `doctor` can name the
  file and the line of a refused value.
- **Alternatives**: pydantic-settings' sources, rejected in ADR-0024; a `[limits]` table of its own, which
  would move the limits of specs 002, 004 and 011 out of their tables.

## R17. `benchhand provider trust` (FR-078)

*Removed by [ADR-0026](../../docs/adr/0026-threat-model.md), cuts 1 and 2 (owner, 2026-12-06). There is no `provider trust` command, no `provider.trust` descriptor and no pin check. A pinned entry is read as its path, with `settings.provider_pin_ignored` once per process (FR-078).*
