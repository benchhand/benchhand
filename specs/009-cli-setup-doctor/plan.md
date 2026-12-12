<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: CLI, setup and doctor

**Branch**: `specs/009-cli-setup-doctor` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/009-cli-setup-doctor/spec.md`, owner's list item 25. Clarify signed
off by the owner on 2026-11-28. The lead's plan-alignment decisions are applied to the spec (Clarifications,
"Session 2026-11-28 (plan alignment)").

## Summary

The `benchhand` command stays a thin edge over spec 011's chain. Every command that runs an operation builds a
call context, calls `Chain.call`, prints the one envelope, and exits by one documented mapping. The plan builds it
in this order:

1. The `benchhand.toml` contract and loader. Specs 004, 010 and 011 read their settings from it, so the base
   contract and the loader land first, in Phase 2, and each composed table follows as its own minor version.
   The limit registry of ADR-0024 lands with the loader, so every spec can register its limits (research R16).
2. The edge: the command package, the exit mapping, the output rules, the project and configuration resolution,
   and the flags decided once.
3. The contracts and descriptors of `env.doctor`, `env.setup`, `env.warm` and `rules.compile`.
4. `doctor` and `env.doctor` over one doctor service, with a check source per owner. A check whose owner isn't
   built reports `unknown`.
5. `setup`, with its two-call consent protocol (research R8), bound to the reviewed plan by its digest
   (FR-067).
6. `policy get` and `policy set` over spec 001's `policy.get` and `policy.set`, `rules compile` over spec 002's
   compile operation, `debug call` over spec 011's registry, and `config list|get|set` over the registry.
7. The generator of the read-only subcommands, each of which appears when its tool is registered.
8. In Phase 4: provider subcommands, `doctor --warm`, and the checks and setup steps that spec
   010, spec 28 and the render provider own.

Block B1 and B13's registry are Phase 2. Blocks B2 to B10 and the rest of B13 are Phase 3, and B11, B12 and B14
are Phase 4. `serve` arrives with spec 38 in
Phase 5, and `install` with spec 41 in Phase 6.

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand/pyproject.toml:7`; ruff `target-version =
"py312"`). TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- Typer 0.29.2 on click 8.5.1 (`uv.lock:1459`, `uv.lock:286`), already a dependency of `benchhand`. Commands
  built at run time use Typer's classes (research R2).
- `openfeature-sdk` 0.10.0 and the in-repo provider, unchanged (`packages/benchhand/src/benchhand/flags.py`).
- `benchhand-contracts`: the generated models, `registry.json` and the bundled tool schemas of spec 011, and
  `validation.violations()`.
- `benchhand-core`: spec 011's chain (`benchhand_core.middleware`), spec 008's envelope builder, spec 001's
  policy service, spec 003's storage services, spec 002's compile operation, and from Phase 4 spec 010's host.
- `tomllib` from the standard library, to read `benchhand.toml`.
- New: `platformdirs` for the user configuration directory (research R6), and `tomlkit` 0.15 to write a
  `benchhand.toml` with its comments kept (ADR-0024, research R16). `tests/test_package_licences.py` checks both
  licences when they are added.

**Storage**: none of its own. `doctor` writes only the audit entry that the chain writes. `setup` writes through
spec 003's services: the managed files, and `storage.main_line` in the record's `product.yaml`. `rules compile`
writes the bundles next to the lists, or for a project's lists under `.benchhand/rules/` through the host's
compile (spec 002). `config set` writes a `benchhand.toml` through `tomlkit`, and nothing else
writes the configuration.

**Code layout**:

- `packages/benchhand/src/benchhand/cli/`: the edge. `cli.py` becomes this package, and the entry point becomes
  `benchhand.cli:main`.
- `packages/benchhand-core/src/benchhand_core/env/`: the doctor service, the check sources, the setup planner and
  its step sources, and the `env.*` tool bodies.
- `packages/benchhand-core/src/benchhand_core/config/`: the `benchhand.toml` loader, the limit registry
  (`limits.py`) and the `tomlkit` writer (`write.py`).
- The `rules.compile` body sits beside spec 002's compile operation, in the module spec 002's plan names.

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/env/` and `packages/benchhand-core/tests/config/`;
- CLI tests in `packages/benchhand/tests/`, which drive the real Typer group with click's runner over the real
  chain and a synthetic project;
- API tests in `packages/benchhand/tests/api/`: `test_doctor_surfaces.py` (the CLI and `env.doctor` give the same
  report, SC-002), `test_doctor_sandbox.py` (no writes and no network, SC-003, research R13) and
  `test_debug_call_parity.py` (SC-007, once spec 24's server exists);
- contract tests in `tests/`: `test_config_contract.py`, `test_env_contracts.py`, and
  `test_readonly_commands.py` for the table against the catalogue and the registry;
- tests that need FreeCAD or Chromium run with the end-to-end tests. The Phase 4 doctor and setup tests use spec
  010's fake provider through its host.

The prototype cases ported, by file, are in research R15. The ten `test_preflight.py` and five `test_setup.py`
cases come from `reference/skills/cad-flow/tests/`. The cases not ported, and why, are listed there too. The
existing `test_cli_record_migrate.py` and `test_flags.py` stay.

**Target Platform**: macOS and Linux natively, and Windows through the container (spec 010, FR-069). SC-010 is
measured on macOS arm64 and Linux x86_64.

**Project Type**: the CLI edge of the uv workspace's `benchhand` package, with tool bodies in `benchhand-core`.

**Performance Goals**: plain `doctor` under 2 s on a warm machine, and `benchhand --help` under 500 ms, including
loading the registry and building the generated commands. Both are estimates, untested, measured in the CLI tests
and reported in the phase doc.

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:43`): `C901` at most 10 (`pyproject.toml:48`), and `PLR0912` (12),
  `PLR0915` (50) and `PLR0913` (5) at ruff's defaults. The command builders take one spec object per command,
  and each check source is one function, so no function needs more than five arguments.
- `just typecheck` must report no errors.
- No command, fix or prerequisite needs mise (FR-010). A test scans every fix text.
- The edge evaluates flags and reads environment variables. Core takes values.
- Until bead `bhn-aef` lands, the record folder is `hw/` (spec, Assumptions).

**Scale/Scope**: 30 catalogue CLI entries. This spec builds 13 fixed commands, 13 generated read-only subcommands
as their tools land, and the provider mount. It declares 8 descriptors.

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The CLI launches, administers and reads. No command moves the flow except `debug call`, which runs the server's tools through the chain (FR-002, FR-046). The admin descriptors are never MCP tools (FR-055). `env.doctor` is the agent's read path, and it names `benchhand setup` as the fix (FR-031). |
| II. Contracts have one source | Pass | The configuration, the doctor report, the setup plan, the warm-up report and the compile result are TypeSpec under `contracts/`. Read-only options come from the bundled input schemas at run time (research R3). The read-only table holds command words and tool names, no fields. |
| III. Every integration is a provider | Pass | Core imports no provider. Provider checks come from spec 010's inspection, the FreeCAD check and download from spec 28's provider, and Chromium from the render provider's environment. |
| IV. Flow is data, gates guide | Pass | Gate modes change only through spec 001's `policy.set` (FR-041, FR-042). This spec holds no stage or gate logic, and every descriptor is class `none`. |
| V. Results are honest | Pass | An unbuilt owner gives `unknown`, never `pass` (FR-030). The fold over the required checks never turns an `unknown` into a pass, and an optional check never changes it (FR-022). Exit 2 is kept for usage and infrastructure errors (research R4). Refusals are envelopes. |
| VI. Record is the truth | Justified | `setup` writes one record field, `storage.main_line`, through spec 003 (FR-039), and the record folder is `hw/` until `bhn-aef`. See Complexity Tracking. The configuration isn't state, and `doctor` writes no state. |
| VII. STEP AP242 | Not applicable | No geometry or exchange format is involved. |
| VIII. Rewrite to the prototype's behaviour | Pass | No prototype code is ported. Fifteen oracle cases become tests. Four prototype setup cases are not ported, because the owner reversed them (research R8). `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | The CLI tests run the real group over the real chain. The sandbox test checks real file writes and network use. Test data is synthetic. |
| X. Public by default | Pass | Fixtures are synthetic. Audit entries carry digests only (spec 011). Doctor output shows machine paths at run time, and nothing tracked holds one. New files carry SPDX headers. |
| Constraints | Pass | Python in the uv workspace, the ruff limits above, pyright, no new flag (research R14), uv-only fixes (FR-010), and `just check` before merge. |

No principle fails.

## Project Structure

### Documentation (this feature)

```text
specs/009-cli-setup-doctor/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
├── quickstart.md    # Phase 1
└── checklists/
```

There is no `contracts/` folder under the spec. Shapes have one source, `contracts/` at the repository root
(ADR-0017), and the section [Contracts](#contracts-typespec-under-contracts) lists what this plan adds there.

### Source code (repository root)

```text
contracts/
├── main.tsp                         # imports the new files
├── config/benchhand.tsp             # B1: Config.Benchhand
├── env/
│   ├── doctor.tsp                   # B3: Env.Doctor, with envDoctorTool
│   ├── setup.tsp                    # B3: Env.Setup, with envSetupTool
│   └── warm.tsp                     # B11: Env.Warm, with envWarmTool
└── rules/compile.tsp                # B3: Rules.Compile, with rulesCompileTool

packages/benchhand-core/src/benchhand_core/
├── config/
│   ├── __init__.py                  # load_config, ConfigPaths
│   └── load.py                      # read, merge, validate, locate lines (research R6)
└── env/
    ├── __init__.py
    ├── doctor.py                    # DoctorService, the fold
    ├── checks.py                    # CheckSource protocol; the uv, config and FEA gate sources
    ├── setup.py                     # SetupPlanner, StepSource protocol, consent rules
    ├── steps.py                     # the managed files, main line and Linux library sources
    ├── warm.py                      # B11: the env.warm body over spec 010
    └── tools.py                     # the env.doctor and env.setup bodies bound to their descriptors

packages/benchhand/src/benchhand/cli/
├── __init__.py                      # main(): builds the click group, runs it
├── app.py                           # the Typer app, version, record migrate (moved, unchanged)
├── edge.py                          # Edge: flags, config paths, project, registry, chain, CallContext
├── exit_codes.py                    # the mapping of FR-006 and research R4
├── output.py                        # --json and the text renderer
├── doctor.py, setup.py, policy.py, rules.py, debug.py
├── readonly.py                      # READ_ONLY_COMMANDS and the generator
└── providers.py                     # B12: the provider-name rule of FR-053; spec 010 builds the mount

packages/benchhand/tests/
├── test_cli_exit_codes.py, test_cli_output.py, test_cli_project.py, test_cli_doctor.py,
│   test_cli_setup.py, test_cli_policy.py, test_cli_rules_compile.py, test_cli_debug_call.py,
│   test_cli_readonly.py, test_cli_providers.py
├── test_cli_record_migrate.py, test_flags.py            # existing
└── api/test_doctor_surfaces.py, test_doctor_sandbox.py, test_debug_call_parity.py

packages/benchhand-core/tests/
├── config/test_config_load.py
└── env/test_doctor.py, test_setup_plan.py, test_warm.py

tests/
├── test_config_contract.py, test_env_contracts.py
└── test_readonly_commands.py

docs/cli.md                          # the command list, the exit table, --json, the configuration file
docs/contract/versioning.md          # entries for the new contracts
docs/architecture/capabilities.yaml  # FR-060 and the CLI entries' vocabularies (011 M11)
docs/feature-flags.md                # FR-017: the flagd provider option (bead bhn-2dm)
```

**Structure decision**: no new package. The edge is the `benchhand` package's `cli` subpackage, and the bodies are
two new modules of `benchhand-core` (research R1).

## Contracts (TypeSpec under `contracts/`)

Each new contract starts provisional at `0.1.0`, like the envelope (`docs/contract/versioning.md:108`). The `env/*`
and `rules/*` contracts stay at `0.x` while benchhand is pre-release: a breaking change bumps the minor
version (ADR-0026, cut 13). The earlier plan to move them to `1.0.0` when spec 24 registers `env.doctor` in
Phase 3 is superseded by ADR-0026; see cut 13. The fields are in
[data-model.md](data-model.md); this section lists the models and their files.

**New** (this spec):

1. `contracts/config/benchhand.tsp`, namespace `Config.Benchhand`, root `BenchhandConfig`. **First deliverable.**
   - The optional tables `audit` (`Tool.Audit.AuditSettings`, spec 011), `jobs` (`Jobs.Job.JobSettings`, spec
     004) and `providers` (spec 010's provider settings, M5). The object is closed.
   - Each table lands when its model has merged. The first version holds the tables whose models exist, and each
     later table is an additive minor version.
   - **Migration note**: none. No `benchhand.toml` exists today.
2. `contracts/env/doctor.tsp`, namespace `Env.Doctor`:
   - `DoctorInput`, with `allow_unsupported`, carrying the `x-tool` const `envDoctorTool` and
     `x-tool-payload` `DoctorReport`;
   - `DoctorReport`: `status`, `checks`, `results_unknown`, `benchhand_version`, `elapsed_ms`;
   - `DoctorCheck`: `id`, `title`, `owner`, `required`, `status`, `reason`, `fix`, `facts`, `warm`, with the
     conditional rules of the data model;
   - the union `CheckStatus`: `pass`, `warn`, `fail`, `skip`, `unknown`.
3. `contracts/env/setup.tsp`, namespace `Env.Setup`:
   - `SetupInput`, with `apply`, `consent`, `download_freecad` and `plan_sha256`, carrying `envSetupTool` and
     `SetupResult`;
   - `SetupResult`: `applied`, `steps`, `unavailable`, `plan_sha256`;
   - `SetupStep`: `id`, `title`, `reason`, `downloads`, `kind`, `needs_freecad`, `state`, `skip_reason`, `fix`;
   - the unions `StepKind` and `StepState`.
4. `contracts/rules/compile.tsp`, namespace `Rules.Compile`:
   - `RulesCompileInput`, with `root`, carrying `rulesCompileTool` and `RulesCompilePayload`;
   - `RulesCompilePayload`: `bundles`, each spec 002's `Cel.Bundle.RuleListCompile` with reason `requested`
     (ledger 002-M7).
5. `contracts/env/warm.tsp`, namespace `Env.Warm`, in B11 (Phase 4):
   - `WarmInput is Tool.Descriptor.NoArguments`, carrying `envWarmTool` and `WarmReport`;
   - `WarmReport`: `environments`, each with spec 010's state model (M6) and `reused`.
6. `contracts/config/limits.tsp`, namespace `Config.Limits`, in B13 (Phase 3): `LimitListInput`,
   `LimitGetInput` and `LimitSetInput`, carrying `configListTool`, `configGetTool` and `configSetTool`, and the
   payload `LimitList` of `LimitReport` entries (ADR-0024).
7. Removed (ADR-0026): `contracts/config/trust.tsp` (`Config.Trust`) is deleted before the `v0.3.0` tag.

An owner without a settings table adds one to `contracts/config/benchhand.tsp` as a minor version when it
registers its first limit (ADR-0024; research R16).

Every contract reuses the shared shapes and copies none: spec 008's finding through the envelope, spec 011's
descriptor and settings, spec 004's settings, spec 002's compile result, and the protocol's `Sha256`.

**Changed, in contracts other specs own** (requested here, made in the owning spec's contract task):

| File | Change | Owner | Version |
| --- | --- | --- | --- |
| `contracts/common/finding.tsp` | a finding about the machine, or a file outside the project, which has neither `path` nor `argument`; and an optional `column` beside `line` (M1) | spec 008 | minor |
| `contracts/tool/provenance.tsp` | a way to stamp an input file outside the project (M2); done as spec 011's named roots (011 FR-065) | spec 011 | minor, provisional |

Cited, not requested: spec 003's `storage.main_line` in `contracts/record/product.tsp` (003, B2), spec 001's
`contracts/policy/effective.tsp` (001, B11), and spec 010's `access` on the manifest's `cli` entries (010,
FR-053).

**Generated** (never written): the pydantic models, the TypeScript types and the reference docs of the new
contracts, the registry entries and bundled schemas of the eight tools, and `docs/architecture/capabilities.md`.

## Build order and phases

Each block is a label on flat tasks under the implement step. A wait on another spec is a `related` link to
that spec's leaf task, with a note naming it, never a hard edge; the one approved exception is spec 011's audit
step `bhn-mjd7`, which waits on B1's loader. A stub has a swap task that names its producer. Phase 2
deliverables of other specs are in place when Phase 3 starts, so most Phase 3 blocks need no stub. Each phase
ends at its own review gate: Phase 2 after B1's base, audit and jobs tasks, Phase 3 after every Phase 3 task,
and the final Phase 4 gate after every task of the spec.

| Block | Phase | Waits on (`related` leaves) | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. `benchhand.toml` contract and loader** (first deliverable; specs 004, 010 and 011 read it) | 2; the `providers` table 3 | Base contract and loader: nothing. The `audit` table: spec 011's `tool/audit` contract (`bhn-x2u2`). The `jobs` table: spec 004's `jobs/job` 2.0.0 (`bhn-vtvb`). The `providers` table, Phase 3: spec 010's `provider/settings` (`bhn-rd74`) and its discovery (`bhn-j2yg`) | None. Each table is its own additive minor version, so no consumer waits on a later table. Spec 011's audit step waits on the loader only, so there is no cycle. |
| **B2. The edge** | 3 | B1. Spec 011's chain core (`bhn-wksz`) and runtime registry (`bhn-hrzx`). Spec 008's envelope builder (`bhn-9l9`) and malformed-input finding (`bhn-hzwe`). Spec 010's failure codes (`bhn-mh02`), for the `infra.` rule. Spec 24's server entry, for `mcp` | Spec 010's failure codes land in Phase 4, so Phase 3 tests the `infra.` rule on a fixture envelope, and a B12 swap checks spec 010's real provider-start failure. `mcp` is registered once spec 24's entry exists. |
| **B3. Contracts and descriptors** | 3 | spec 011's descriptor contract (`bhn-py0d`); spec 008's finding (`bhn-ivuq`); spec 002's `Cel.Bundle` contracts (`bhn-c9p`) | Until spec 008's finding takes a `subject` (M1), doctor's checks stay in the payload only. **Swap**: B4 adds one finding per check once it merges. |
| **B4. Doctor** | 3 | B2, B3; spec 005's profile check (`bhn-lmoa`) for the FEA gate; spec 011's provenance step (`bhn-r4e5`); spec 24 to register `env.doctor` over MCP | Each check whose owner isn't built is a source that returns `unknown` with its reason. **Swap**: one task per owner in B12; the viewer's and the host's checks are tasks under specs 39 and 41. |
| **B5. Setup** | 3 | B2, B3; spec 003's setup entry point (`bhn-xqpt`) and `storage.main_line` (`bhn-1lo4`) | Only the Phase 3 sources plan steps: managed files, main line, Linux libraries. **Swap**: the Chromium, provider environment and FreeCAD sources join in B12. |
| **B6. Policy commands** | 3 | B2; spec 001's `policy.get` and `policy.set` (`bhn-gxp0`, `bhn-p7y1`) | None. |
| **B7. Rules compile** | 3 | B2, B3; spec 002's compile operation and tool lookup (`bhn-9143`) | None. Spec 002's lookup already prefers the wheel's binary. B7 builds the `benchhand-celcheck` wheel in CI and runs the install smoke test from it once, in Phase 3, as its own task. Distribution publishes the wheel in Phase 7 and runs the test in the container image, under spec 42 (`bhn-j02u`). |
| **B8. Debug call** | 3 | B2; spec 011's runtime registry (`bhn-hrzx`); for job tools, spec 004's operations (`bhn-rgjg`) and spec 011's result finaliser (`bhn-zjg6`); spec 24's in-process binding (M13) | The parity test against an MCP client is skipped until spec 24's server exists. **Swap**: it runs, with the real launcher and `env.doctor`'s registration, once spec 24 lands. |
| **B9. Read-only generator** | 3 | B2; spec 011's bundled schemas (`bhn-mtfb`) and registry (`bhn-hrzx`); spec 24's binding | The table lists all 13 commands. Each command appears when its tool is registered, so there is nothing to swap. |
| **B10. Catalogue, docs and the CLI-wide checks** | 3 | B3; spec 011's catalogue check (`bhn-vwie`) | None. FR-060's catalogue edits, the CLI entries' vocabularies (011 M11), `docs/cli.md`, the flagd record of FR-017 (bead `bhn-2dm`), and the CLI-wide tests: the admin audit matrix, the write allowlist, and the help and fix inventory. |
| **B11. `env/warm`, `env.warm` and `doctor --warm`** | 4 | B4; spec 010's warm-up and its state (`bhn-wav`), inspection (`bhn-zpcr`) and input report (`bhn-itzf`) | None. Phase 4 only. The contract is its own task. |
| **B12. The Phase 4 checks and steps, one task per owner, and the provider-name rule** | 4 | B4 and B5. Spec 010's inspection, builder, mount, discovery and failure codes (`bhn-zpcr`, `bhn-utti`, `bhn-07u5`, `bhn-j2yg`, `bhn-mh02`). Spec 28's lookup and download (M11). The render provider and the solver provider | None. The checks swap from `unknown` to their real sources here. Two swaps check spec 010's real discovery and host at this spec's boundary: the provider authority rule at launch (FR-061), and a provider-start failure exiting 2 (FR-006). |
| **B13. The limit registry, `--limit`, `config` and the doctor listing** (ADR-0024) | registry 2; the rest 3 | Registry: B1's loader. `--limit`: B2's edge. `config`: B2, B3 and the `tomlkit` writer. Listing: B4's `config` check | Each owner's limit that lands before the registry keeps its default as a constant marked `# STUB(<registry bead>)`. **Swap**: one B13 task moves every marked constant into the registry. |
| **B14. `provider trust`** (Removed, ADR-0026) | 4 | B13's writer; B1's `providers` table; spec 010's manifest identity read (its B9) | None. |

What each block holds:

- **B1**: `contracts/config/benchhand.tsp`; `benchhand_core/config/` with the merge, the closed-object findings and
  the line locator; `test_config_load.py` and `test_config_contract.py`.
- **B2**:
  - the `cli` package, with `version` and `record migrate` moved and unchanged;
  - `Edge`, the exit mapping and the output rules;
  - `--project` resolution and its refusal outside a project (FR-011), and the help texts (FR-012);
  - the `mcp` launcher, once spec 24's server entry exists (FR-003).
- **B3**: the three Phase 3 contracts, `env/doctor`, `env/setup` and `rules/compile`, and their examples; their
  three descriptor `const`s; `test_env_contracts.py`. The fourth, `env/warm` and `envWarmTool`, is B11's.
- **B4**: `DoctorService`, the fold, the `uv`, `config`, `fea.solver` gate and placeholder sources, the
  `env.doctor` body; `doctor` and `doctor --json`; `test_doctor.py`, `test_cli_doctor.py` and the two doctor API
  tests. IR-164's acceptance is met in Phase 4, when a solver can be missing rather than unbuilt.
- **B5**: `SetupPlanner`, the step sources, the consent protocol of research R8, the `env.setup` body, and
  `setup [--yes]`; `test_setup_plan.py` and `test_cli_setup.py`.
- **B6**: `policy get` and `policy set`; `test_cli_policy.py`.
- **B7**: the `rules.compile` body, confined to its root and within the limits of FR-069, and `rules compile`;
  `test_cli_rules_compile.py`, with a synthetic policy provider, a synthetic project whose bundles it compares
  with a host load's, and the repository-built tool. Then the CI job
  that builds the `benchhand-celcheck` wheel and runs the install smoke test from it once (research R9).
- **B8**: `debug call` for synchronous tools, then its wait on job tools (FR-048), each with its tests, and the
  spec 24 swap: parity, the real `mcp` launcher, and `env.doctor` registered with its generated annotations.
- **B9**: `readonly.py`, `test_cli_readonly.py` and `test_readonly_commands.py`.
- **B10**: as in the table.
- **B11**: `contracts/env/warm.tsp` as its own task, then the `env.warm` body and `doctor --warm`;
  `test_warm.py`.
- **B12**: one swap task per owner: spec 010's provider checks and environment step, the render provider's
  Chromium check and step with the Debian libraries step run, spec 28's FreeCAD check, spec 28's download step,
  and the solver provider's FEA check. The provider-name rule of FR-053 is its own task; spec 010 builds the
  mount (`bhn-07u5`). Two swaps run spec 010's real discovery and host: the authority rule at launch, and the
  provider-start failure's exit code.
- **B13**:
  - `benchhand_core/config/limits.py`, with `LimitEntry`, the registry that loads each owner's `LIMITS` (`config/limit_owners.py`) and `resolve_limits()`;
  - `write.py`, the `tomlkit` writer, and `--limit` at the edge;
  - the `config.*` contract, bodies and commands, and the `config` check's listing;
  - the swap of the marked constants;
  - `test_limits.py`, `test_config_write.py` and `test_cli_config.py`.
- **B14**: Removed (ADR-0026). There is no `provider.trust` contract, body or command; pinned entries are read as paths (FR-078).

**FRs by block**:

| Block | FRs |
| --- | --- |
| B1 | FR-061 to FR-063 |
| B2 | FR-001, FR-003 (`mcp`), FR-004 to FR-016, FR-018, FR-058 (edge part), FR-064, FR-065 |
| B3 | FR-027, FR-054 to FR-057 |
| B4 | FR-019 to FR-023, FR-025 to FR-031, FR-066 |
| B5 | FR-002 (setup), FR-032 to FR-039, FR-067, FR-070 |
| B6 | FR-040 to FR-042 |
| B7 | FR-002 (compile), FR-043 to FR-045, FR-069 |
| B8 | FR-046 to FR-048 |
| B9 | FR-049 to FR-051 |
| B10 | FR-017, FR-060, and the CLI-wide checks of FR-002, FR-010, FR-012 and FR-070 |
| B11 | FR-024 |
| B12 | FR-019 (Phase 4 sources), FR-025, FR-028, FR-034, FR-035, FR-037, FR-052, FR-053, FR-068 |
| B13 | FR-071 to FR-077 |
| B14 | FR-078 |

The `serve` and `install` commands of FR-003, and doctor's viewer and host checks of FR-019, are tasks under
specs 38, 39 and 41, each linked to the task here that consumes it.

**Later phases, done by other specs over this one**: spec 38 adds `serve` in Phase 5, and spec 41 adds `install`
and the host-registration check in Phase 6. Spec 42 adds the container options, `doctor --clean`, its container
checks and its `container` table in `benchhand.toml`. Spec 46 routes `record migrate` through the chain.

## Spec 011 conformance

Every tool this spec owns, as a descriptor `const` typed by `Tool.Descriptor.ToolDescriptor`:

| Field | `env.doctor` | `env.setup` | `env.warm` | `rules.compile` |
| --- | --- | --- | --- | --- |
| `const` | `envDoctorTool` | `envSetupTool` | `envWarmTool` | `rulesCompileTool` |
| File | `contracts/env/doctor.tsp` | `contracts/env/setup.tsp` | `contracts/env/warm.tsp` | `contracts/rules/compile.tsp` |
| `title` | Check the machine | Set up the machine | Warm the provider environments | Compile rule lists |
| `access` | `read` | `admin` | `admin` | `admin` |
| `stage_gate_class` | `none` | `none` | `none` | `none` |
| input | `DoctorInput` | `SetupInput` | `Tool.Descriptor.NoArguments` | `RulesCompileInput` |
| payload | `DoctorReport` | `SetupResult` | `WarmReport` | `RulesCompilePayload` |
| `execution_mode` | `sync` | `sync` | `sync` | `sync` |
| `idempotency_key` | none | none | none | none |
| `phase` | 3 | 3 | 4 | 3 |
| `flag` | none | none | none | none |
| `read_only` | true | false | false | false |
| `destructive` | false | false | false | false |
| `idempotent` | true | true | true | true |
| `open_world` | false | true: it downloads | true: environment builds fetch packages | false |
| CLI | `benchhand doctor` | `benchhand setup` | `benchhand doctor --warm` | `benchhand rules compile` |

The descriptions, each saying what the tool does and its preconditions (FR-057):

- `env.doctor`: "Reports each prerequisite on this machine with its status, and the fix for each that isn't met:
  uv, `benchhand.toml`, the provider manifests and environments, Chromium and the viewer cache, FreeCAD against
  the supported list, and the registered hosts. In a project whose profile enables FEA, it also checks the
  solver. Installs, downloads and starts nothing."
- `env.setup`: "Plans the steps that would install what is missing, and runs them when consent is given. Downloads
  FreeCAD only with its own consent. A step that needs FreeCAD is skipped when the download is declined or fails.
  Registers no host."
- `env.warm`: "Starts building the missing provider environments in the background, or reuses a warm-up that
  already runs, and reports each environment's state and progress."
- `rules.compile`: "Compiles each rule list under a directory with the pinned compile tool. Writes each bundle
  next to its list, or under `.benchhand/rules/` for a project's own list. Needs that tool installed. Downloads
  nothing."

The `config` tools (FR-054). The earlier `provider.trust` column is removed (ADR-0026; see FR-078): its descriptor, `ProviderTrustInput` and `ProviderTrustResult` contracts and `benchhand provider trust` command no longer exist. Their titles, hints and descriptions are provisional, pending
owner review (bead `bhn-xb05`):

| Field | `config.list` | `config.get` | `config.set` |
| --- | --- | --- | --- |
| `const` | `configListTool` | `configGetTool` | `configSetTool` |
| File | `contracts/config/limits.tsp` | `contracts/config/limits.tsp` | `contracts/config/limits.tsp` |
| `title` | List the limits (provisional; owner review bhn-xb05) | Show a limit (provisional; owner review bhn-xb05) | Set a limit (provisional; owner review bhn-xb05) |
| `access` | `admin` | `admin` | `admin` |
| `stage_gate_class` | `none` | `none` | `none` |
| input | `LimitListInput` | `LimitGetInput` | `LimitSetInput` |
| payload | `LimitList` | `LimitList` | `LimitList` |
| `execution_mode` | `sync` | `sync` | `sync` |
| `idempotency_key` | none | none | none |
| `phase` | 3 | 3 | 3 |
| `flag` | none | none | none |
| `read_only` | true | true | false |
| `destructive` | false | false | false |
| `idempotent` | true | true | true |
| `open_world` | false | false | false |
| CLI | `benchhand config list` | `benchhand config get` | `benchhand config set` |

Their descriptions (FR-057), each provisional; owner review bhn-xb05:

- `config.list`: "Reports every registered limit with its value, default, minimum, ceiling, unit and source. The
  source is the default, the user's benchhand.toml, the project's benchhand.toml or --limit. Merges the
  project's file only inside a project. Writes nothing."
- `config.get`: "Reports one registered limit with its value, default, minimum, ceiling, unit and source.
  Refuses a name that no entry has. Writes nothing."
- `config.set`: "Writes one limit's value into the user's benchhand.toml, or into the project's. Keeps the
  file's comments, order and layout, and changes no other key. Creates a missing file. Before it writes, it
  refuses a name that no entry has and a value outside the entry's range."

`policy get` and `policy set` run spec 001's `policy.get` and `policy.set`. `install` will run spec 41's
descriptor, and provider subcommands spec 010's mount descriptors. This spec declares none of them.

**The checklist** (`011-conformance-checklist`):

| # | Item | Result | Evidence |
| --- | --- | --- | --- |
| 1 | Each tool is a descriptor | Pass | The table above gives every field for the four tools, each as a `const` on its input model. |
| 2 | Stage-gate classes | Pass | All four are `none`. None seals, freezes or releases. |
| 3 | Read and admin | Pass | `env.doctor` reads and writes no record, sealed output or flow state (FR-023). `env.setup`, `env.warm` and `rules.compile` are admin, CLI-only, through the chain (FR-055). `benchhand setup` is admin, as spec 011's FR-007 lists. Provider subcommands use spec 010's two mount descriptors. |
| 4 | Envelope, TypeSpec contracts, shared shapes | Pass | Each result is the envelope. The input and payload contracts are under `contracts/`. Findings are spec 008's, and digests use `Provider.Protocol.Sha256`. |
| 5 | Descriptions say what, not when | Pass | See the four descriptions above. |
| 6 | No middleware of its own | Pass | The CLI converts option text but rejects nothing (research R3). Validation, audit, provenance, cache and telemetry are the chain's. The CLI doesn't bound results (research R5; spec 008, Q3). |
| 7 | Stage rules from spec 001 | Pass | No stage, gate or mode logic. `policy set` passes spec 001's refusals through. |
| 8 | Inputs and providers reported | Pass | Each body reports its files and providers to `ToolReport` (data model, FR-058). Files outside the project are stamped under spec 011's named roots (011 FR-065, M2 done). No tool seals, so none hashes for a seal. |
| 9 | Job tools | Not applicable | None of the four is a job tool. `debug call` on another spec's job tool waits for its final result (FR-048, lead 009-Q3). |
| 10 | Refusals are envelopes | Pass | Consent, the compile tool and policy refusals all return envelopes (research R8, R9, R11). The chain adds the audit and the stamp. |
| 11 | No audit entry as input | Pass | Nothing reads the audit. |
| 12 | Catalogue vocabularies | Pass | B10 edits the catalogue: `setup`, `doctor --warm`, `policy set` and `rules compile` are `admin`, `doctor` is `read`, and no writing tool is `gate: unspecified` (FR-060). |

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 001 at `8d8879c2` (spec, plan and data model);
- 002 at `5d2cfe0e` (spec; no plan yet);
- 003 at `4b19d4c0`, 004 at `d1f45543`, 005 at `abc75413` and 008 at `b3ad71e7` (spec, plan and data model);
- 010 at `260609ab` (spec; no plan yet);
- 011 at `418f1f26` (spec, plan, research and data model).

**Consistent**:

- Spec 001: `policy.get`, `policy.set`, `PolicyChangeRequest` and `EffectivePolicy` (001 plan, Contracts 5) match
  FR-040 to FR-042, and its FR-030 keeps the policy change CLI-only.
- Spec 002: FR-040 and FR-041 give one compile operation, run by the host for a project's own lists and by this
  spec's command for providers and CI, with the bundle next to the list. This spec's command also runs the
  host's compile on a project's `design/rules/` (owner, 009 Q6), so it is a second caller of the one path.
- Spec 003: B7 records the main line and B8 restores the managed files, both called by setup (003 plan, M9).
- Spec 004: `JobSettings.journal_retention_days` (004 plan, Contracts) is the table FR-062 now composes.
- Spec 005: the profile's `fea` block (`contracts/record/product.tsp:214`) gates the solver check.
- Spec 008: the builder orders findings (FR-008), so the CLI's text renders them in order.
- Spec 010: FR-036 and FR-045 give the warm-up state and the manifest inspection to doctor. FR-053 and A-15 give
  the mount descriptors.
- Spec 011: FR-007, FR-022 and FR-024 match `debug call`, the admin commands and the `cli` and `debug` surfaces.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | 008 | Spec 008's B1 makes a finding need exactly one of `path` (a project file) and `argument`. Doctor's findings are about the machine (no uv), or a file outside the project (the user's `benchhand.toml`, a policy provider's rule list). FR-043 also asks for a column, and the finding has only `line`. | B4 can't put its checks into findings, and FR-063 and FR-043 can't name their files. | Spec 008 adds a third subject: a finding with `subject` set and neither `path` nor `argument`, plus an optional `host_path` for a file outside the project, shown with the home folder as `~`. It also adds an optional `column`, which needs `line`. |
| M2 | 011 | `ProvenanceStamp.inputs[].path` is project-relative. `env.doctor`, `env.setup` and `rules.compile` read files outside the project: the user's configuration, provider manifests, the supported FreeCAD list, and rule lists in a provider package. | Checklist item 8 can't be met for those files. | Spec 011 adds a stamp form for an input outside the project: a named root, such as `user-config`, `package` or `provider`, and a path relative to it. |
| M3 | 009 | FR-006 says "a result MUST carry the code it exits with", and the envelope has no such field. | Unclear whether spec 008 must add one. | Q1. Recommended: the status and verdict carry it through the documented table; FR-006 is reworded at analyze. |
| M4 | 009 and 010 | This spec's FR-053 and edge case say a provider named like a core command is refused "as spec 010 says". Spec 010 has no such rule, and the collision is between the provider's name and a core command, the first word of `benchhand <provider> <name>`. | Nobody owns the refusal. | This spec owns it, because it owns the command list: the mount refuses the provider, and doctor shows the finding. FR-053 is reworded at analyze. Spec 010 needs no change. |
| M5 | 010 | FR-044 asks for a contract of the provider settings, and spec 010 has no plan yet to name it. | B1 can't compose a `providers` table. | Spec 010's plan names the model; this plan proposes `Provider.Settings.ProviderSettings` in `contracts/provider/settings.tsp`. B1 adds the table when it merges. |
| M6 | 010 | This spec's FR-024 needs four warm-up states (missing, running, stopped, finished) with progress, and a start that reuses a running warm-up. Spec 010's FR-036 says only that each build's state and progress are readable. | B11 has no state model to reference. | Spec 010's inspection contract defines the environment state with those four values and progress, and its warm-up start reports whether it reused a running one. |
| M7 | 011 | Spec 011's runtime registry refuses admin tools over MCP. This spec's FR-046 also keeps `debug call` off admin descriptors, and spec 011 doesn't say so for the `debug` surface. | `debug call` could reach `env.setup` or `policy.set`. | Spec 011's registry offers a lookup per surface: `mcp` and `debug` leave out `admin`; `cli` includes it. |
| M8 | 009 and 004 | The edge case says `debug call` on a job tool prints `pending` and exits 0. The job runs in the CLI's process, and spec 004 marks it `interrupted` when that process ends. | The printed handle is useless. | Q3. Recommended: `debug call` waits for the job's end and prints its final envelope, with the `pending` one on stderr. |
| M9 | 002 | Spec 002 has no plan. B7 needs the compile operation's entry point, where it finds the pinned tool, and stable finding codes for a missing or wrong-version tool. | B7's interface is unknown. | Spec 002's plan names the entry point, takes the lookup order of research R9, and uses `infra.celcheck.missing` and `infra.celcheck.version` (Q2). |
| M10 | 008 (owner Q3) | Spec 008 asks the owner whether the CLI bounds results. | If it does, the CLI prints a handle that dies with the process. | No change here. The plan follows spec 008's recommendation, `mcp` only (research R5). |
| M11 | 28, not written | The FreeCAD check and the managed download are spec 28's. | B12's FreeCAD check and step have no interface. | Spec 28 provides a lookup that reports the version, the location and the supported list, and starts no provider and uses no network. It also provides a download step that takes consent as an argument, checks the SHA-256 before use, and leaves nothing usable on a mismatch. |
| M12 | 41, not written | Doctor checks each host that `install` registered. | No interface. | Spec 41 provides a read of each registered host's MCP entry and startup timeout, and declares `install`'s descriptor. |
| M13 | 24, not written | `debug call` and the read-only commands need the registry with every tool body bound, in process, without starting the server. | Without it, `debug call` can't share the server's path (FR-046). | Spec 24 exposes its tool binding as a library call that the CLI uses, and registers `env.doctor`. |
| M14 | 009 | FR-045 exits 2 for a missing compile tool, and FR-006 maps every `error` to 1. | Contradictory exit codes. | Q2. Recommended: an `error` whose first finding has a code under `infra.` exits 2. FR-006 gains that row at analyze. |

The lines for specs 002, 008, 010, 011, 24, 28 and 41 are in the cross-spec ledger.

**Status at analyze** (2026-11-28):

- Applied in this spec: M3 (FR-006, lead 009-Q1), M4 (FR-053, lead 009-M4), M8 (FR-048, lead 009-Q3) and M14
  (FR-006 and FR-045, lead 009-Q2).
- Done by their owners: M2 and M7 (spec 011's FR-065 named roots and FR-064 lookup per surface), M5 (spec 010's
  `provider/settings`, `bhn-rd74`), M6 (spec 010's inspection and warm-up state, `bhn-zpcr` and `bhn-wav`) and
  M9 (spec 002's compile operation and tool lookup, `bhn-9143`).
- Settled by the owner: M10 (008-Q3: the CLI prints the whole result; FR-008).
- Planned by its owner: M1 (spec 008's `common/finding` 1.1.0, `bhn-ivuq`), with this spec's swap.
- Open with specs not yet written: M11 (spec 28), M12 (spec 41) and M13 (spec 24). Each has a ledger line, and
  the tasks that consume them carry a `related` link to the spec's epic.
## Constitution Check (after design)

| Principle | Result | Note |
| --- | --- | --- |
| I | Pass | Every command that runs an operation goes through `Chain.call`. Admin descriptors are filtered from MCP and `debug` (M7). |
| II | Pass | Five new contracts, all TypeSpec. Read-only options are read from the bundled schemas at run time, so nothing is copied. |
| III | Pass | Phase 4 sources reach providers only through spec 010's host and spec 28's provider. |
| IV | Pass | No gate logic. `policy set` is a pass-through to spec 001. |
| V | Pass | The fold, `unknown` for unbuilt owners, and the exit table, all tested. |
| VI | Justified | One record write, `storage.main_line`, through spec 003. See Complexity Tracking. |
| VII | Not applicable | |
| VIII | Pass | The oracle cases are ported as tests (research R15). |
| IX | Pass | CLI tests run the real group and chain. The sandbox test watches real file writes and connections. |
| X | Pass | No tracked file holds a machine path. Fixtures are synthetic. |
| Constraints | Pass | Small command builders and one function per check source, within the ruff limits. |

## Questions settled at analyze

The lead settled the plan's four questions (cross-spec ledger, 2026-11-28), and the spec applies them:

1. **Q1, the exit code in the result (M3)**: the status and the verdict carry the code through the documented
   table, and the envelope gains no field (FR-006).
2. **Q2, infrastructure errors (M14)**: an `error` whose first finding has a code under `infra.` exits 2. The
   producer of the failure puts that finding first, and the CLI keeps no list (FR-006, FR-045; ledger 010-M4).
3. **Q3, `debug call` on a job tool (M8)**: it waits for the job to end, prints the final result on stdout, and
   the `pending` envelope on stderr (FR-048).
4. **Q4, is the FreeCAD check required?** No. It warns with the fix `benchhand setup`, and the report can pass
   (FR-022, FR-028). This follows the owner's clarify answer that a declined or failed download skips only
   the steps that need FreeCAD. The plan had recommended the opposite; the prototype case
   `reference/skills/cad-flow/tests/test_preflight.py:554` is ported with the warning.

In Phase 3 the provider and Chromium checks are required and still `unknown`, so `doctor` reports `unknown`
and exits 1 until Phase 4. That is honest (FR-030), and the phase doc says so.

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`, which is optional. It
was not run. To run it: `/speckit.agent-context.update`.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| `setup` writes `storage.main_line` into the record | The lead's ruling on 003-Q2: the main line is tracked, so every clone agrees, and setup records it. It is written through spec 003's service, once, only when none is recorded (FR-039). | A main line in `state.sqlite` would be lost when the state is deleted, against principle VI. |
| The record folder is `hw/` until bead `bhn-aef` | ADR-0023's rename is its own bead. | Renaming it here would mix a layout migration into the CLI. |
| A table of read-only command words in code | The words are the one fact no contract holds (research R3). It holds names only, and a contract test checks it against the catalogue and the registry. | A `cli` field in every tool descriptor puts CLI spelling into spec 011's contract. |
