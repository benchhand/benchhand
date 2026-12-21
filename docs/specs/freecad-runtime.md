---
spec: freecad-runtime
title: FreeCAD runtime
status: approved
capabilities:
  - freecad-runtime
questions: []
rules:
  - RULE-05
  - RULE-08
  - RULE-44
issues:
  closes: []
  defers: []
blocks:
  - id: FC-1
    title: The contracts, the shipped version list and the limits
    size: M
    requirements: [REQ-1, REQ-2, REQ-21]
    depends_on: []
  - id: FC-2
    title: The lookup and the locator
    size: M
    requirements: [REQ-3, REQ-4, REQ-5, REQ-6]
    depends_on: [FC-1]
  - id: FC-3
    title: The managed download step
    size: L
    requirements: [REQ-7, REQ-8, REQ-9]
    depends_on: [FC-1, FC-2]
  - id: FC-4
    title: The freecad environment build, addons and lock
    size: L
    requirements: [REQ-10, REQ-11, REQ-12]
    depends_on: [FC-2, capability:provider-environments]
  - id: FC-5
    title: The provider and its job runner
    size: L
    requirements: [REQ-13, REQ-14, REQ-15, REQ-16, REQ-17]
    depends_on: [FC-4, capability:provider-runtime]
  - id: FC-6
    title: The probe subcommand
    size: S
    requirements: [REQ-18]
    depends_on: [FC-5]
  - id: FC-7
    title: The compatibility suite and its workflow
    size: M
    requirements: [REQ-19, REQ-20]
    depends_on: [FC-5, FC-6]
---

# FreeCAD runtime

Baseline: pointers checked against `main` at `d5ed596b`. The long form is the Spec Kit spec in `specs/015-freecad-runtime/` (spec, plan, research, data model and quickstart). This page is the index entry: it holds the requirements, the blocks and the register position, and the Spec Kit files keep the full text of each FR. The owner signed off the clarified spec on 2026-12-03.

## Capabilities

- [`freecad-runtime`](../architecture/capabilities.md#freecad-runtime): find FreeCAD (`FREECADCMD`, which never falls back, then the managed directory, PATH, the macOS bundle and an AppImage), install a supported version with consent from `freecad-versions.toml`, refuse a version that isn't on the list with a fix, and run each hook call as its own `freecadcmd` job. A compatibility suite qualifies each new FreeCAD release in CI. It is a Phase 4 capability with no tool of its own: `env.doctor` reports it, `setup` installs it and the output tools use it. The CLI entry is `benchhand freecad probe`.
- [`freecad-environment-pins`](../architecture/capabilities.md#freecad-environment-pins) stays listed in the [index](README.md) as a SpecKit capability of spec 005, which built its manifest contract. This spec builds its runtime half, the install of the addons and the locked packages (REQ-10 to REQ-12), and doesn't take the capability over.

## Problem and users

The prototype required one FreeCAD version, installed by hand, and failed late when it was wrong (`specs/015-freecad-runtime/spec.md#user-story-1---benchhand-finds-a-supported-freecad-and-refuses-any-other-with-a-fix-priority-p1`). Its FreeCAD runs hung, left child processes behind and read the results of earlier runs (`specs/015-freecad-runtime/spec.md#user-story-2---a-freecad-job-runs-headless-ends-cleanly-and-gives-a-result-for-this-run-only-priority-p1`). A FreeCAD addon needed packages that nothing pinned.

- **The user** runs `benchhand setup` and agrees to the download, or points `FREECADCMD` at a FreeCAD, and gets a refusal with a fix when the version isn't supported.
- **The agent** calls tools whose hooks run in a headless FreeCAD and gets a result of this run only, or a finding.
- **A provider author** lists addons at full commit ids and a hashed lock, and the runtime installs them for that provider alone.
- **A maintainer** adds a new FreeCAD release as a candidate, and CI qualifies it before it becomes `supported`.
- **Spec 009** reads the lookup for its doctor check and runs the download step in `setup`. **Spec 010** runs a `freecad` provider only under the executable the lookup returns.

## Requirements

Each requirement below condenses the FRs of the Spec Kit spec that its source line names. The FR text there is the long form.

- **REQ-1.** benchhand ships `freecad-versions.toml` with each release, validated against a contract under `contracts/env/`. An entry holds the three-part version, its status (`supported`, `deprecated` or `removed`), the release page, and for each platform the archive kind, the url and the sha256, with a platform at most once. The list starts with FreeCAD 1.1.4 only, as `supported`. Source: ADR-0005, ADR-0017, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-001, FR-002).
- **REQ-2.** Status governs use: `supported` is offered for the managed download and accepted on the host, `deprecated` is accepted with a warning and not offered, and `removed` stays listed so it can be named and is refused. The list covers exactly `macos-arm64`, `linux-x86_64` and `linux-aarch64`: no Intel Mac and no Windows. Source: ADR-0005, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-003, FR-004).
- **REQ-3.** A set `FREECADCMD` always wins. When it names a missing or non-executable file, or an unsupported FreeCAD, the lookup refuses it by name and never falls back. Otherwise the lookup searches the managed folder, PATH (`freecadcmd`, `FreeCADCmd`), the macOS app bundle and a user AppImage location, in that order, selects the first supported or deprecated candidate and reports where it was found. When none qualifies it reports the first candidate it found, with its version and status. Source: `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-005, FR-006, FR-042), `reference/skills/cad-flow/tests/test_preflight.py#CadToolLookupTests.test_lookup_metadata_is_authoritative`.
- **REQ-4.** The lookup reads each candidate's version by running it headless with a version argument, under a deadline, and starts no provider and uses no network. It gives one of three outcomes: a supported or deprecated FreeCAD with its executable, place, version and status; a refused FreeCAD with its version, status and a fix naming the supported versions and the managed download; or no FreeCAD, with a fix naming `benchhand setup`. A present but unsupported FreeCAD is never reported absent. A version that can't be read, or isn't three numbers, is unlisted. Source: ADR-0005, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-007, FR-008).
- **REQ-5.** With `--allow-unsupported`, an unlisted or unreadable version is usable, and every hook result and probe verdict it gives is UNKNOWN, never PASS. A `removed` version is never usable. The lookup returns the selection's status (`supported`, `deprecated` or `unlisted`) with the executable, and spec 010's host applies the downgrade and counts a missing or unknown status as `unlisted`. Source: RULE-05, ADR-0005, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-009), `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-052).
- **REQ-6.** The lookup implements spec 010's `FreeCADPython` locator seam, so the host runs a `freecad` provider only under the executable it returns, and gives the lookup's reason and fix when it returns none. It is the single source of spec 009's FreeCAD doctor check: the version, the place shown with `~` for the home folder, and the supported versions. Source: `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-010, FR-011).
- **REQ-7.** The download step takes consent as an argument and fetches nothing without it. It offers only `supported` versions that have a download for the platform, installs each into its own folder `freecad/<version>` under the managed root, and no MCP tool runs it. The managed root is the platform's user data folder for benchhand (`$XDG_DATA_HOME/benchhand` or `~/.local/share/benchhand` on Linux, Application Support on macOS), and one environment variable replaces it for a shared or read-only home. Source: ADR-0005, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-013, FR-014, FR-019, FR-044).
- **REQ-8.** The step checks the archive's sha256 against the list before it extracts anything, and a mismatch leaves no usable FreeCAD. It extracts inside its staging folder with a tar `data` filter or a zip member-name check, publishes with one atomic rename, and on a failure or an interruption cleans up its staging and leaves an existing working install as it was. It writes into no FreeCAD that it didn't install and removes no managed version the user still has. Source: ADR-0026, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-015, FR-016, FR-018).
- **REQ-9.** The step holds the fixed download bounds of 30 minutes and 2 GiB, and the fixed extraction caps of 8 GiB expanded and 200,000 entries. Passing one fails only this step, with a finding, and cleans up. Source: ADR-0026, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-017).
- **REQ-10.** For a `freecad` provider whose manifest lists addons, the environment build fetches each addon as the HTTPS archive of its pinned commit, with no git, and checks the archive's SHA-256 against the one the provider's lock records for that url and commit before it extracts anything. A mismatch or a missing lock entry refuses the environment. Extraction uses the standard library inside staging, and the fetch is bounded in time and bytes. Source: ADR-0026, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-020, FR-021).
- **REQ-11.** The build installs the lock's packages only when the lock's bytes match its sha256, and only as hash-pinned packages under spec 010's builder policy. The lock holds the addons' packages and the provider's own, as wheels for the Python ABI of the FreeCAD in use (`cp311` for 1.1.4). When the ABI differs, the build refuses with one finding that names both ABIs. Source: `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-022, FR-046).
- **REQ-12.** The addons and the locked packages are visible only to the FreeCAD process of the provider that declared them. They go into a disposable folder for the environment key, outside every FreeCAD install and outside the user's own FreeCAD settings and addon folder. The key covers the FreeCAD version and platform, each addon's url and commit, the lock's sha256 and each pinned file's sha256, and a changed key rebuilds. The install is part of the environment build, which needs no consent of its own, and `setup` doesn't run it. A failure gives `provider-environment-failed` for that provider alone, and its hooks report UNKNOWN. Source: ADR-0013, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-023 to FR-025, FR-041).
- **REQ-13.** benchhand ships a built-in `cad-app` provider of environment kind `freecad`, which runs under the FreeCAD Python the lookup returns and isn't resident, so a crash of one hook's job fails only that hook. The host and the core never import FreeCAD or the provider's code, text from FreeCAD and the addon fetch reaches a sink only through spec 010's disclosure filter, and the bodies of the `drawing`, `assembly`, `fem` and `unfold` hooks are other specs'. Source: ADR-0006, ADR-0013, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-026, FR-032, FR-034, FR-035, FR-043).
- **REQ-14.** Each hook call runs its FreeCAD work as its own headless job: a fresh child process, started through a watchdog that imports nothing from FreeCAD and leads the job's own process group and session. The watchdog holds the read end of the provider's pipe from before FreeCAD starts, and ends the whole group at the pipe's end-of-file. A job writes its result atomically, so no partial file appears at the result path. On shutdown the provider ends every running job's group. Source: `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-027, FR-028, FR-047, FR-051), `reference/skills/cad-motion/tests/test_freecad_assembly.py#FreecadResultLifecycleTests.test_the_job_never_leaves_a_partial_result_at_the_result_path`.
- **REQ-15.** The runner accepts only a complete result that carries this run's id, and reads the result again after the job exits. A stale, partial or invalid result fails the hook with a finding. It returns as soon as a valid result exists and ends the job's own group, including a lingering child, without signalling the provider's group. A job past its deadline, or cancelled, is stopped with its group, and the hook answers with spec 010's timeout or cancel outcome. Source: RULE-05, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-029 to FR-031), `reference/skills/cad-motion/tests/test_freecad_assembly.py#FreecadResultLifecycleTests.test_result_must_be_valid_and_for_this_run`.
- **REQ-16.** The provider reports FreeCAD's version and each addon's url and commit once per process as the runtime report of its `initialize` result, and the host keeps it per process. Spec 011's provenance stamp carries it, and two calls with the same arguments, input bytes, provider code and runtime report give equal stamps, while a different FreeCAD version or addon commit gives a different one. Source: `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-033, FR-050, FR-053).
- **REQ-17.** The job spec and the job result that pass between the runner and the FreeCAD job are published contracts under `contracts/`, with generated bindings, and each carries the hook's params or result by reference to the owning hook spec's contract. Source: ADR-0017, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-048).
- **REQ-18.** The FreeCAD provider's manifest declares the `probe` subcommand with access `read`, mounted as `benchhand freecad probe`. The probe reports a verdict (`supported`, `deprecated`, `unsupported` or `unknown`), the executable, the place, the version, its listed status and whether each needed module imported. `supported` and `deprecated` need a clean exit and every needed module imported. For a missing or refused FreeCAD the answer is the lookup's refusal. The probe leaves the design record, sealed output, releases and flow state byte for byte unchanged. Source: ADR-0005, ADR-0017, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-036 to FR-038).
- **REQ-19.** CI runs a compatibility suite against each `supported` entry on each platform it lists. The suite's base cases are a headless start with the version read, the imports Part, TechDraw and Assembly, and the TechDraw templates, and it holds no FEM case. A version that fails isn't marked `supported`, and each hook spec adds its golden case as its hook lands. Source: ADR-0005, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-039, FR-045).
- **REQ-20.** A qualification run records its evidence per platform, keyed by the FreeCAD archive's SHA-256, the host runtime's code digest, the provider's lock SHA-256 and the suite revision. The CI check requires evidence for the candidate's key on every listed platform, so a pass for an older runtime, lock or suite doesn't count, and a change to any of the four inputs triggers qualification. Source: ADR-0005, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-049).
- **REQ-21.** The version read, the probe and the addon fetch (time and bytes) each have a bound, set in the `freecad` table of the config contract, which joins it as a minor version. The defaults are estimates, measured when the runtime lands. Passing a bound fails only that operation, with a finding. Hook deadlines stay spec 010's. Source: ADR-0024, ADR-0026, `specs/015-freecad-runtime/spec.md#functional-requirements` (FR-040).

## Interfaces

- **MCP tools:** none. `env.doctor` and `env.setup` are spec 009's, and no MCP tool runs the download (REQ-7).
- **CLI:** `benchhand freecad probe`, a `cli` entry of the FreeCAD provider's manifest with access `read`, mounted by spec 010 (REQ-18).
- **Contracts:**
  - new, provisional at 0.1.0: `env/freecad-versions`, `env/freecad-install`, `env/freecad-probe` and `provider/freecad-job`;
  - changed, minor: `config/benchhand`, which gains the `freecad` table (REQ-21);
  - changed, patch: `provider/manifest`, whose description of the `freecad` branch's `lock` takes the provider's own compiled wheels, and `env/setup`, whose `freecad.addons` example step goes;
  - read: `common/runtime`'s `RuntimeReport` and `tool/provenance`'s optional `runtime`, both on `main`, and the `initialize` result of `provider/protocol`, which gains the report as a minor change of spec 010 (REQ-16).
- **Provider methods:** the built-in `cad-app` provider, with no hook body (REQ-13).
- **Code:** `benchhand_core.freecad` in `packages/benchhand-core` for the host side, and `providers/freecad` (package `benchhand-freecad`, a uv workspace member) for the provider side.

## Issue register

No Phase 2 register entry is joined to this spec. The catalogue lists `freecad_runtime.py` and `freecad_lookup.py` as the prototype files of `freecad-runtime`, and no entry of the register names either path, so there is nothing to close or defer. The drawing entry that names the freecad provider's drawing code (IR-008) is a Phase 4 entry of the drawings capability, and the hook bodies are not this spec's (REQ-13).

RULE-05 (UNKNOWN is never a pass) governs REQ-5 and REQ-15, RULE-08 (malformed input gives a named finding) governs the findings of REQ-4, REQ-10 and REQ-15, and RULE-44 (GPL and AGPL tools such as the FCGear addon run only as separate processes, and benchhand never rehosts a pinned download) governs REQ-10, REQ-12 and REQ-13.

## Prototype behaviour replaced

| Prototype | Inventory | Replaced by | Oracle tests |
|---|---|---|---|
| `freecad_lookup.py` | `docs/architecture/prototype-inventory.md#cad-analysis` | the lookup and the locator (FC-2) | `reference/skills/cad-flow/tests/test_preflight.py#CadToolLookupTests` |
| `freecad_runtime.py` | `docs/architecture/prototype-inventory.md#cad-drawings` | the lookup, the job runner and the template listing (FC-2, FC-5, FC-6) | `reference/skills/cad-flow/tests/test_preflight.py#CadToolLookupTests`, `reference/skills/cad-flow/tests/test_preflight.py#FEASolverCheckTests.test_templates_listed_inside_freecad_pass_after_its_mount_is_gone`, `reference/skills/cad-motion/tests/test_freecad_assembly.py#FreecadResultLifecycleTests` |

Research R11 of the Spec Kit spec maps each ported prototype case to a new test name and lists the cases that aren't ported, with their reasons: the setup cases that stop on a missing FreeCAD, the environment cleaner and the drawings spec's golden case. An unmerged local branch holds the version-list contracts, the lookup, the download and the compatibility probe with tests. FC-1 to FC-3 rebase and keep what matches this page, and leave out its ownership and ancestor checks and its custom extractor, which ADR-0026 supersedes.

## Non-goals

- The bodies and the params and results of the `drawing`, `assembly`, `fem` and `unfold` hooks, and each hook's golden case before its spec lands: the hook specs (REQ-13, REQ-19). Sheet-metal unfold waits on FC-4 and FC-5.
- The provider host, the generic environment builder, residency and the CLI mount: spec 010. The doctor check, the setup plan, consent and the fixed download bounds: spec 009. The manifest shapes for addons and the lock: spec 005. The tool descriptors and the provenance contract: spec 011.
- FreeCAD on Windows (epic `bhn-7z0z`) and on an Intel Mac. A Windows user runs benchhand through the container.
- A FEM case in the suite: FEA runs in `solver-calculix`.
- Whether a result made with another FreeCAD version or addon commit is stale: [the selection spec](selection-change-impact.md).
- The container image that sets `FREECADCMD`, and the renovate entry for `freecad-versions.toml`.

## Open questions

None. The catalogue's open question `no-phase` doesn't name `freecad-runtime`, and this spec lists no question. One point needs the owner's eye when FC-1 starts: FR-040 of the Spec Kit spec names the bounds of REQ-21 as entries of spec 009's limit registry, while ADR-0026 replaced the user-tunable caps with fixed constants (FR-017 and REQ-9 already take the constants). FC-1 follows the ADR where the two differ, and says so in its PR.

## Blocks

Blocks FC-1 to FC-7 are F1 to F7 of the Spec Kit plan. F8, its review gate, is the phase gate of `docs/design-plan.md` and isn't a block of this page. Nothing is built on `main` at the baseline: there is no `providers/freecad` folder and no `benchhand_core.freecad` package, and `benchhand_core.providers.environments.freecad` holds only the `FreeCADPython` seam with a `NoFreeCAD` answer. The runtime report's contract (`common/runtime`) and the provenance stamp's `runtime` field are on `main`.

### FC-1: The contracts, the shipped version list and the limits

Size M. No dependencies. Needs spec 009's config contract on `main`.

**Scope.** The contracts `env/freecad-versions`, `env/freecad-install` and `env/freecad-probe`, with examples, the shipped `freecad-versions.toml` with 1.1.4 for each platform FreeCAD's release has a download for, the loader that validates and selects by platform and status, and the `freecad` table of the config contract (REQ-1, REQ-2, REQ-21).

**Acceptance.** Tests that the shipped list validates against its contract and holds exactly 1.1.4 as `supported`, that a duplicate platform and a `supported` entry with no sha256 are refused, that only the three platforms load, and that each status gives its use of REQ-2. The ported `test_freecad_versions.py` cases.

### FC-2: The lookup and the locator

Size M. After FC-1. Needs spec 010's seam tasks (`bhn-1jr5`, `bhn-dfpt`).

**Scope.** The machine facts, the candidate search, the version read, the selection and the `FreeCADPython` implementation, with the status of REQ-5. Spec 009's doctor swap (`bhn-mfw8`) and spec 010's locator swap (`bhn-k9ib`) pass against it (REQ-3 to REQ-6).

**Acceptance.** The ported lookup cases: `test_freecadcmd_wins_over_every_place`, `test_unusable_freecadcmd_is_refused_without_fallback`, `test_managed_then_path_then_bundle_then_appimage`, `test_freecad_outside_the_searched_places_is_not_found` and `test_absent_freecad_fix_names_setup`. New tests for a removed, an unlisted and an unreadable version, for `--allow-unsupported`, and that a machine with no FreeCAD answers within 2 seconds with no provider and no connection.

### FC-3: The managed download step

Size L. After FC-1 and FC-2. Needs spec 009's fixed download constants.

**Scope.** Staging, the `dmg` and AppImage extractors, extraction by spec 009 FR-068's rules with the fixed caps, atomic publication, cleanup, consent and the managed root with its override (REQ-7 to REQ-9). Spec 009's setup swap (`bhn-unr7`) passes against it.

**Acceptance.** The producer tests of `bhn-unr7`: `test_select_platform_version`, `test_install_location`, `test_sha256_refused`, `test_extract_escape_refused`, `test_extract_filter_refused`, `test_failure_cleans_staging`, `test_transfer_deadline`, `test_fetch_limit`, `test_extract_fixed_caps`, `test_publish_destination_link_refused` and `test_interrupted_publish_keeps_install`. A test that the lookup then finds the install as `managed`.

### FC-4: The freecad environment build, addons and lock

Size L. After FC-2. Needs spec 010's environment builder, its freecad kind (`bhn-5lyd`), the environment key (`bhn-utti`) and `bhn-vmsq`.

**Scope.** The ABI check of the lock, the addon fetch by commit archive, the SHA-256 check, the stdlib extraction in staging, the hash-pinned install of the lock into the environment's `site/` folder, and the private FreeCAD user folder for each key (REQ-10 to REQ-12).

**Acceptance.** The tests of User Story 4 of the Spec Kit spec: a build for a synthetic provider with two addons served as commit archives by a local fixture server imports the addons and the packages, an archive with other bytes gives `provider-environment-failed` and UNKNOWN hooks, a changed byte of the lock refuses the build, a lock for another ABI gives one finding naming both, and the FreeCAD install and the user's FreeCAD folders are byte for byte unchanged after every build.

### FC-5: The provider and its job runner

Size L. After FC-4. Needs spec 010's runtime package, `bhn-arv0`, `bhn-dfpt`, `bhn-vmsq` and spec 011's `bhn-jo67`.

**Scope.** The built-in `cad-app` provider with its manifest, lock and entry point, the watchdog, the runner and the in-FreeCAD side of a job, the runtime report, and `contracts/provider/freecad-job.tsp` with bindings (REQ-13 to REQ-17). The runtime report is a `STUB` until spec 010's protocol minor lands.

**Acceptance.** The ported runner cases: `test_stale_or_invalid_result_is_refused`, `test_valid_result_returns_and_reaps_the_group`, `test_result_written_at_exit_is_read_again`, `test_partial_result_is_read_again_after_exit` and `test_interrupted_job_leaves_no_partial_result`. New tests that the provider answers after a lingering job is reaped, that reaping one job leaves a sibling running, that a job ends when the provider is killed, including before `job_main.py`, that an unlisted selection gives UNKNOWN on a hook that succeeds, that the runtime report reaches the stamp and changes it, and that the job spec and result validate against `provider/freecad-job`.

### FC-6: The probe subcommand

Size S. After FC-5. Needs spec 010's CLI mount.

**Scope.** The module probe and its `cli` entry with access `read`, with the marker-line report that ignores FreeCAD's own start-up output, and the refusal route for an absent or refused FreeCAD (REQ-18).

**Acceptance.** The tests of User Story 5: a supported FreeCAD whose modules import gives `supported` and exit 0, a failing module gives `unsupported` naming it and a non-zero exit, an unlisted selection gives `unknown`, no FreeCAD gives the lookup's refusal, and a copy of a record is byte for byte unchanged after a probe.

### FC-7: The compatibility suite and its workflow

Size M. After FC-5 and FC-6. Needs spec 010's code digest for the evidence key.

**Scope.** `tests/freecad_compat/` with the base cases and the harness that hook specs add golden cases to, the workflow with its triggers, the per-platform evidence records and the gate job (REQ-19, REQ-20).

**Acceptance.** `test_gate_refuses_stale_evidence`, where a passing record for the same archive with an older lock SHA-256 fails the gate, and `test_shared_host_change_requires_qualification`, where one changed shared-host file triggers qualification with a new key. A test that a candidate failing a suite case can't be marked `supported`.
