<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: FreeCAD runtime

**Branch**: `specs/015-freecad-runtime` | **Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/015-freecad-runtime/spec.md`, owner's list item 28. The owner signed off the clarified spec at `90e53fe8` on 2026-12-03 (Inbox `msg_01M8XKTVPYAFHZN3WFDVRAW7PM`).

## Summary

benchhand finds a supported FreeCAD, installs one with consent, builds each FreeCAD provider's pinned addons and packages, and runs each hook call as its own headless FreeCAD job. The work splits at the process boundary:

- **The host side** runs in the server and the CLI and never imports FreeCAD. It holds the supported-version list, the lookup behind spec 010's `FreeCADPython` seam, the managed download that spec 009's `setup` runs, and this spec's part of the `freecad` environment build. It lives in `benchhand_core.freecad`, because the core may not import a provider's code (spec 010 FR-040) and doctor must read the lookup without starting a provider (research R1).
- **The provider side** runs under FreeCAD's Python in `providers/freecad`. It is the built-in `cad-app` provider on spec 010's runtime package. It holds the job runner and the module probe, and it hosts the hook bodies that other specs write.

The plan builds it in this order:

1. The contracts and the shipped list. Specs 009 and 010 read them, so they land first and alone.
2. The lookup. Specs 009 and 010 swap their stubs to it.
3. The managed download. Spec 009's setup swap runs it.
4. The `freecad` environment build: the addons, the lock and the provider's own packages. It waits on spec 010's environment builder.
5. The provider and its job runner. The hook specs build on it: drawings, and assembly solve and motion. Sheet-metal unfold runs flatmat outside FreeCAD (CAD-libraries D-44, amended 2026-12-16).
6. The probe subcommand.
7. The compatibility suite and its CI workflow, then the promotion of 1.1.4 from `candidate` to `supported` (FR-054).

The prior branch at `aa7591cd` already holds most of the first three blocks, with tests (research R2). It is rebased and cut to this spec.

## Technical Context

**Language/Version**: Python 3.12 and later for the host side (`packages/benchhand-core/pyproject.toml`). FreeCAD's own Python for the provider side: 3.11 for FreeCAD 1.1.4, whose release archives carry `py311` in their names. So the provider package and its packages support Python 3.11, as `benchhand-provider` does (spec 010 plan, Technical Context). TypeSpec 1.18.0 for the contracts.

**Primary Dependencies**:

- Host side: `benchhand-contracts` for the generated models, and the standard library (`subprocess`, `hashlib`, `urllib.request`, `tarfile`) as on the prior branch. `platformdirs`, which ADR-0024 already makes a direct dependency of `benchhand`, gives the managed root (research R4). Addons arrive as commit archives over HTTPS, so the host needs no `git` (research R7). `hdiutil` on macOS mounts a `.dmg`, and an AppImage extracts itself.
- Provider side: `benchhand-provider` and `benchhand-contracts`, installed for FreeCAD's Python from the provider's hash-pinned lock (research R6, ruling D1). FreeCAD's own modules are imported only here.
- No new third-party dependency.

**Storage**: nothing in the record. The managed installs go under `freecad/<version>` in the platform's user data folder for benchhand. Each install keeps an `install.json` record (`contracts/env/freecad-install.tsp`), written last. The environments are disposable folders under spec 010's environment cache, one for each key.

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit and API tests for the list, the lookup, the download and the environment build, with stand-in `freecadcmd` scripts that print a version. They need no FreeCAD and run on every PR (Constitution IX);
- the provider's own conformance and runner tests, with a stand-in `freecadcmd` that runs a plain Python job. Spec 010's kit runs them in CI;
- the compatibility suite, which downloads a real FreeCAD, in its own workflow (FR-039, research R10).

**Target Platform**: `macos-arm64`, `linux-x86_64` and `linux-aarch64` (FR-004, owner 2026-12-03). No Intel Mac. Windows is the future-spec epic `bhn-7z0z`; until then it runs through the container (spec 010 A-2).

**Project Type**: a host subpackage of `benchhand-core`, plus `providers/freecad`, a uv workspace member (ruling, 2026-12-03).

**Performance Goals**: the lookup answers within 2 s on a machine without FreeCAD (SC-002). A version read takes one `freecadcmd --version` per candidate, under `freecad.version_read_timeout_s`.

**Constraints**: spec 010's import-boundary test keeps FreeCAD and the provider out of the core (FR-034). No MCP tool downloads anything (FR-019). Every bound is a limit-registry entry (FR-040). Ruff's complexity limits apply as enforced (`AGENTS.md`).

**Scale/Scope**: one supported version at the start (FR-002), three platforms, one built-in FreeCAD provider.

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | No MCP tool of this spec's own. doctor and setup are spec 009's surfaces, and the probe is a provider subcommand that changes nothing (FR-019, FR-036 to FR-038). |
| II. Contracts have one source | Pass | Every new shape is TypeSpec under `contracts/env/` and `contracts/config/`, and no spec folder holds a contract (ADR-0017). |
| III. Every integration is a provider | Pass | FreeCAD runs only in the provider's process and its job processes. The host side runs `freecadcmd --version` as a subprocess and imports nothing from FreeCAD. spec 010's import-boundary test covers `benchhand_core.freecad` (FR-034). |
| IV. Flow is data, gates guide | Pass | No stage or gate logic. The probe's descriptor is class `none`. |
| V. Results are honest | Pass | An unlisted FreeCAD with `--allow-unsupported` gives UNKNOWN. An absent or refused FreeCAD gives the reason and the fix, never a pass. A stale or partial job result fails its hook (FR-008, FR-009, FR-029). |
| VI. Record is the truth | Pass | The installs and environments are outside the record and disposable. The probe leaves the record byte for byte unchanged (FR-038). |
| VII. STEP AP242 | Not applicable | This spec's outputs are installs, environments and reports. The hooks that read STEP from spec 016 belong to their own specs (FR-032). |
| VIII. Rewrite to the prototype's behaviour | Pass | No prototype code is copied. Its lookup and runner tests are ported as named cases (research R11). |
| IX. Tests test real behaviour | Pass | Stand-in executables drive the real lookup, download and runner. Only the compatibility suite needs FreeCAD, and it runs in its own workflow. |
| X. Public by default | Pass | No test-project data. The fixtures are synthetic archives and scripts. FreeCAD and addon output are capped at each sink as spec 010 FR-073 says, and shown as written (FR-035, superseded by FR-067). |
| Constraints | Pass | Python only. No new dependency. |

No principle fails.

## Project Structure

### Documentation (this feature)

```text
specs/015-freecad-runtime/
├── spec.md
├── plan.md          # this file
├── research.md      # R1 to R12
├── data-model.md    # the entities and their rules
├── quickstart.md    # the validation runs
└── checklists/requirements.md
```

The shapes are under the repository's `contracts/` only (ADR-0017).

### Source code (repository root)

```text
contracts/
├── main.tsp                                  # imports the three new env files
├── env/freecad-versions.tsp                  # new, 0.1.0: the supported-version list
├── env/freecad-install.tsp                   # new, 0.1.0: the install record
├── env/freecad-probe.tsp                     # new, 0.1.0: the probe report
├── provider/freecad-job.tsp                  # new, 0.1.0: the job spec and the job result (FR-048)
└── config/benchhand.tsp                      # changed: the freecad limits table

packages/benchhand-core/src/benchhand_core/freecad/
├── freecad-versions.toml                     # package data: the shipped list (FR-001, FR-002)
├── versions.py                               # load, validate, select by platform and status
├── host.py                                   # the machine facts: platform name, managed root, environ
├── lookup.py                                 # candidates, version read, selection (FR-005 to FR-012, FR-042)
├── locator.py                                # FreeCADPython for spec 010's seam (FR-010)
├── install.py, unpack.py                     # the download step (FR-013 to FR-019, FR-044)
├── addons.py                                 # this spec's part of the freecad environment build (FR-020 to FR-025, FR-041, FR-046)
└── findings.py                               # the freecad.* finding codes

packages/benchhand-core/tests/freecad/        # unit and API tests with stand-in executables

providers/freecad/
├── pyproject.toml                            # requires-python >=3.11; depends on benchhand-provider
├── requirements.lock                         # hash-pinned distributions and addon archives for FreeCAD's Python (ruling D1, FR-061)
├── src/benchhand_cad_app_freecad/
│   ├── __main__.py                           # the provider entry point on benchhand-provider
│   ├── runner.py                             # the job runner: own process group per job, the provider pipe, the call's scratch folder (FR-027 to FR-031, FR-043, FR-047, FR-062, FR-068)
│   ├── job_guard.py                          # the watchdog outside FreeCAD that leads the job group (FR-051, FR-066)
│   ├── job_main.py                           # the in-FreeCAD side of a job: read the spec, write the result atomically
│   ├── probe.py                              # the cli/run probe (FR-036 to FR-038, FR-057)
│   └── hooks/                                # empty: the hook specs add drawing and assembly
└── tests/                                    # runner and probe tests with a stand-in freecadcmd, and a test manifest with a test-only cad-app hook (FR-056)

packages/benchhand-core/src/benchhand_core/providers/builtin/freecad/
└── benchhand-provider.toml                   # the one manifest source: kind cli, environment freecad, cli probe, needs.freecad (FR-056, FR-060)

tests/freecad_compat/                         # the compatibility suite (FR-039, FR-045), real FreeCAD only
.github/workflows/freecad-compat.yml          # its workflow (research R10)
```

**Structure decision**: the host side is a subpackage of `benchhand-core`, as on the prior branch (lead ruling, 2026-12-03). `providers/freecad` is a uv workspace member. Amended at analyze (FR-060): the root `pyproject.toml` adds `providers/freecad` by name, not `providers/*`, because `providers/sheet-flatmat` is its own uv project by design. The manifest is package data of `benchhand_core.providers.builtin`, where spec 010's built-in discovery reads it, and it pins `benchhand-freecad` at benchhand's exact version (spec 016 D1). The earlier text put the manifest in `providers/freecad` and added `providers/*` (lead ruling, 2026-12-03; design plan §2). It is laid out like the other providers that spec 010 and spec 016 add. No provider is on main yet, so this one may be the first. Its runtime dependencies come from its lock (ruling D1), not from the workspace's environment, because they run under FreeCAD's Python. It ships as the PyPI package `benchhand-freecad`, MPL-2.0, published at every release by list item 42's release workflow (owner decision, 2026-12-03, one package per provider family; spec 016 plan D1).

## Contracts (TypeSpec under `contracts/`)

The fields are in [data-model.md](data-model.md).

| File | Change | Bump | Owning spec |
| --- | --- | --- | --- |
| `contracts/env/freecad-versions.tsp` | New `Env.FreecadVersions`: versions with status (`candidate`, `supported`, `deprecated`, `removed`; FR-054), release page, published checksum asset (`checksums_url`; FR-063) and platforms. The platform union is `macos-arm64`, `linux-x86_64` and `linux-aarch64`, and the archive kinds are `dmg` and `appimage` (FR-004, research R5). | new, 0.1.0 provisional | spec 015 |
| `contracts/env/freecad-install.tsp` | New `Env.FreecadInstall`: the install record, with the executable's path relative to the install. | new, 0.1.0 provisional | spec 015 |
| `contracts/env/freecad-probe.tsp` | New `Env.FreecadProbe`: the verdict, executable, place, version, listed status and module results. Its findings reuse `env/doctor`'s `DoctorCheck` facts and fix fields instead of the prior branch's own finding model. | new, 0.1.0 provisional | spec 015 |
| `contracts/config/benchhand.tsp` | A `freecad` table with the four limits of FR-040, and the managed-root override is not in it: that is an environment variable (research R4). | minor | spec 009 owns the file. This spec adds the table, as ADR-0024 decision 2 allows. |
| `contracts/env/setup.tsp` | The `freecad.addons` example step goes, because addons build with the environment (clarify Q1). | patch, examples only | spec 009. The lead files it (spec A-11). |
| `contracts/provider/manifest.tsp` | The description of the `freecad` branch's `lock` changes from "the pure-Python dependencies the addons need" to cover the provider's own packages with compiled wheels too. | patch, description only | spec 005. Ruling D1, accepted. |
| `contracts/provider/freecad-job.tsp` | New `Provider.FreecadJob`: `JobSpec` (the run id, the hook, its params, the result path inside the call's scratch folder) and `JobResult` (the run id, a status, the hook's result or a finding). No deadline: the host owns it (FR-062). The result path is outside `outDir` (FR-068). `params` and `result` reference the params and result models that each hook's own spec adds to `provider/protocol`; this contract adds no hook payload (FR-048). | new, 0.1.0 provisional | spec 015 |
| `contracts/common/runtime.tsp` | New `Common.Runtime.RuntimeReport`: the runtime's name and version, and each addon's url and commit. The one shape of the report; both rows below reference it (lead ruling, round 2). | new, 0.1.0 provisional | spec 015 |
| `contracts/tool/provenance.tsp` | `ProvenanceProvider` gains an optional `runtime: Common.Runtime.RuntimeReport` (FR-050, research R13). The determinism rule covers it (FR-053). | minor, 0.1.0 to 0.2.0 | spec 011, bead `bhn-jo67` |
| `contracts/provider/protocol.tsp` | An optional `runtime: Common.Runtime.RuntimeReport` in the `initialize` result, held per process like `codeDigest`. Until it lands, F5 keeps the report in the provider's process and sends nothing (FR-058). | minor | spec 010, bead `bhn-mol-psm3.12`. Ruling D2, accepted. |

No breaking change. `docs/contract/versioning.md` gains the five new provisional entries. The generated pydantic models of `provider/freecad-job` are in `benchhand-contracts`, which the job imports under FreeCAD's Python from the provider's lock (ruling D1). That needs `benchhand-contracts` to install and import under Python 3.11, which spec 010's task `bhn-vmsq` provides (X10).

## Tool descriptors (spec 011)

This spec owns no MCP tool. The `probe` subcommand is a `cli` entry with access `read`, mounted by spec 010 and described by spec 010's read descriptor (spec 010 FR-051 to FR-054, A-15). The doctor check and the setup step are parts of spec 009's `env.doctor` and `env.setup` descriptors.

## Build order and phases

Each block is one feature bead at the tasks step. A block that needs another spec's contract blocks on that contract's bead only, with a stub swap where the code needs one (beads-ledger rule). Every block is Phase 4.

| Block | Waits on | Unblocks | Stub until then |
| --- | --- | --- | --- |
| **F1. Contracts, the shipped list and the limits** | spec 009's registry on main (`benchhand_core.config.limits`) | spec 009's stamps of the list (`bhn-mfw8`, `bhn-unr7`); F2 to F7 | none |
| **F2. Lookup and locator** | F1; spec 010's seam contract task `bhn-1jr5`; `bhn-dfpt` | `bhn-k9ib`, `bhn-mfw8` | none |
| **F3. Managed download step** | F1, F2; spec 009's fixed download bounds (`bhn-9ljy`, related) | `bhn-unr7` | the download and extraction bounds, fixed constants in `benchhand_core.env.limits` (`DOWNLOAD_TIMEOUT_S`, `DOWNLOAD_MAX_BYTES`, `EXTRACT_MAX_BYTES`, `EXTRACT_MAX_ENTRIES`; 009 FR-068; security cut S24). The keys `setup.download_*` are retired, so no registry entry holds them |
| **F4. The `freecad` environment build** | F2; spec 010's freecad kind `bhn-5lyd`, the key `bhn-utti` and the builder policy (FR-076); spec 009 FR-068's extraction rules (the earlier bead `bhn-kumu` rules are superseded by ADR-0026); `bhn-vmsq` | F5 | none |
| **F5. The provider and its job runner** | F4, spec 010 B4 (the runtime package), `bhn-arv0`, `bhn-jo67`, `bhn-dfpt` and `bhn-vmsq` (at analyze all but `bhn-dfpt` are closed) | the hook specs: drawings, and assembly solve and motion | the runtime report (FR-033), kept in the provider's process until `bhn-mol-psm3.12` lands the protocol field, the host's copy and the stamp step (FR-058). The swap moves it into `initialize`. Then `test_runtime_report_reaches_the_stamp` and `test_stamp_follows_the_runtime_report` pass. The package is `benchhand-freecad`, MPL-2.0. Its publishing at every release is list item 42's, and its first PyPI publish is an owner action (owner decision, 2026-12-03) |
| **F6. The probe subcommand** | F5; spec 010's CLI mount (010 B11) | doctor's fix text can name `benchhand freecad probe` | none |
| **F7. Compatibility suite, its workflow and the promotion of 1.1.4** | F5, F6 | the `supported` status of every new version, 1.1.4 first (FR-054) | none |
| **F8. Review gate** | F1 to F7 and the swaps | the epic's close | none |

**What lands first for other specs**:

- F1 and F2 are the producers that specs 009 and 010 swap to. Neither needs spec 010's host, so they land before spec 010's B8 finishes.
- F3 lands next for spec 009's setup swap.
- Spec 016's kernel interface needs nothing from this spec, and this spec needs nothing from it. Its STEP files are the input of hooks that other specs write (spec 016 A-3).
- F4 needs spec 010's environment builder. It is the only block of this spec that waits on spec 010's host code.
- Sheet-metal unfold (list item 34) no longer waits on this spec: it runs flatmat outside FreeCAD (CAD-libraries D-44, amended 2026-12-16). The earlier text had it wait on F4 and F5 for the SheetMetal addon and the runner.

### The existing beads, by block

| Bead | Spec | Block here | What it needs from this spec |
| --- | --- | --- | --- |
| `bhn-1jr5` | 010, the `FreeCADPython` seam and its stub | F2 waits on it | nothing; F2 implements its protocol |
| `bhn-5lyd` | 010, the freecad and system kinds in the host | F4 waits on it | F4's build step, which `bhn-5lyd`'s freecad branch calls (cross-epic note of 2026-12-03) |
| `bhn-k9ib` | 010, the locator swap | F2 | the real locator. At tasks, add a `related` edge to F2's locator task |
| `bhn-mfw8` | 009, the doctor check swap | F2 | the lookup with injectable machine facts, so `test_freecad_check_uses_spec28_lookup` runs it on a fixture machine |
| `bhn-unr7` | 009, the download step swap | F3 | the step and the producer tests below |
| `bhn-5sk5` | repo tooling, Renovate and `just pins-refresh` | F1 and F7, related | a regex manager entry for `freecad-versions.toml`. A bump still passes F7 before it becomes `supported` (spec A-9) |

No bead moves. Each stays in its own spec. The FreeCAD-specific tasks are F-block tasks of this spec.

**`bhn-unr7`'s producer tests**, which F3's tasks carry by these names:

- `test_select_platform_version`
- `test_install_location`
- `test_sha256_refused`
- `test_extract_escape_refused` (a member that escapes staging)
- `test_extract_filter_refused` (the tar `data` filter refuses a special or escaping member, and a zip refuses an escaping member name, per 009 FR-068; superseded by ADR-0026: the earlier blanket `test_extract_link_refused`)
- `test_failure_cleans_staging`
- `test_transfer_deadline`
- `test_fetch_limit`
- `test_extract_fixed_caps` (extraction stops at the fixed 8 GiB expanded and 200,000 entry caps, tested with the caps patched small; supersedes `test_extract_limits`, since the extraction caps are no longer registry entries)
- `test_publish_destination_link_refused`
- `test_interrupted_publish_keeps_install`

The prior branch's install tests cover most of them under longer names (research R2). F3 renames them, keeping their bodies where they still match.

Analyze adds these F3 tests beyond the eleven (FR-064, FR-065): `test_dmg_copy_stops_at_caps`, `test_dmg_link_out_of_bundle_refused`, `test_dmg_detach_on_every_path`, `test_appimage_extract_stops_at_caps`, `test_appimage_extract_deadline`, `test_same_version_install_is_a_noop`, `test_unrecorded_version_folder_refused`, `test_two_installers_one_version` and `test_kill_before_and_after_publish`.

### What each block holds

- **F1**:
  - the three env contracts and their examples;
  - `freecad-versions.toml`, with 1.1.4 for each platform that FreeCAD's release has a download for, from its release checksums;
  - the `freecad` limits table and its four registry entries;
  - `versions.py` and the contract tests in `tests/`.

  Ported from the prior branch: `contracts/env/freecad-versions.tsp` and `freecad-install.tsp`, `versions.py` and `test_freecad_versions.py`, minus Windows, the Intel Mac and the `7z` and `zip` kinds (research R5).
- **F2**: `host.py`, `lookup.py`, `locator.py` and `findings.py` (FR-005 to FR-012, FR-042, FR-044). Ported from the prior branch: `probe.py`'s lookup and version judgement, whose order is already managed then PATH. `install.py`'s ownership and ancestor checks are not ported (superseded by ADR-0026; FR-012 is removed). Its cases include the prototype's lookup tests (research R11).
- **F3**: `install.py` and `unpack.py`: staging, the `dmg` and AppImage extractors, extraction by 009 FR-068's rules with its fixed caps, atomic publication and cleanup (FR-013 to FR-019). Ported from the prior branch, with three changes: the managed root follows research R4, the transfer bounds are the fixed constants `DOWNLOAD_TIMEOUT_S` and `DOWNLOAD_MAX_BYTES` of `benchhand_core.env.limits` (superseded by security cut S24: they once read the registry), and the step takes consent as an argument for spec 009.
- **F4**: `addons.py`, called from spec 010's freecad branch. It checks the lock's ABI against FreeCAD's, fetches each addon's commit archive and checks its SHA-256, extracts it inside staging by 009 FR-068's rules, installs the lock's packages for FreeCAD's Python and builds the private FreeCAD user folder (FR-020 to FR-025, FR-041, FR-046, research R6 and R7).
- **F5**: `providers/freecad`, the package `benchhand-freecad` under MPL-2.0 with its PyPI metadata (owner decision, 2026-12-03): its manifest, its lock, the entry point, `runner.py` and `job_main.py`, the runtime report with its stub, and the runner tests (FR-026 to FR-035, FR-043, FR-047, FR-048). It also holds `contracts/provider/freecad-job.tsp` with its examples and generated bindings. spec 010's kit runs against it. Its tests beyond the ported cases (research R11):
  - `test_provider_answers_after_a_lingering_job_is_reaped`: a job that writes its result and lingers is reaped, and the provider then answers a second request on the same connection;
  - `test_reaping_one_job_leaves_a_sibling_running`: two calls in flight, one job reaped at its deadline, and the other call still returns its result;
  - `test_job_ends_when_the_provider_is_killed`: the provider is killed outright mid-job, and no process of the job's group is left 5 s later;
  - `test_job_ends_when_the_provider_dies_before_job_main`: a stand-in `freecadcmd` that hangs before it runs the script, the provider killed outright, and no process of the job's group left 5 s later (FR-051);
  - `test_unlisted_selection_gives_unknown_on_hook_success` and `test_probe_unlisted_gives_unknown`: a job that succeeds under an `unlisted` selection gives UNKNOWN on the hook and on the probe, after the host's downgrade (FR-052);
  - `test_missing_status_gives_unknown`: a selection with no status, or one the host doesn't know, gives UNKNOWN on a hook that succeeds (FR-052, fail closed);
  - `test_runtime_report_reaches_the_stamp` and `test_stamp_follows_the_runtime_report` (research R13, FR-053);
  - `test_locked_contracts_wheel_imports_under_freecad_python`: installs the locked `benchhand-contracts` wheel into an environment's `site/` and imports `provider/freecad-job`'s bindings with FreeCAD's bundled interpreter (`bhn-vmsq`);
  - `test_job_spec_and_result_validate`: the runner's job spec and a job's result validate against `provider/freecad-job`, and a result with an unknown field is refused.
- **F6**: `probe.py` and its `cli` entry (FR-036 to FR-038), with the refusal route of ruling D3. Ported from the prior branch: `in_freecad.py`'s marker-line report and the module list.
- **F7**: `tests/freecad_compat/` with the base cases of FR-039 and the harness that hook specs add golden cases to (FR-045). Also the workflow with its triggers, the evidence records and the gate job of FR-049 and research R10. Its tests: `test_gate_refuses_stale_evidence` feeds the gate a passing record for the same archive with an older lock SHA-256, and the gate fails; `test_shared_host_change_requires_qualification` changes one shared-host file only, and qualification runs with a new key (research R10).
- **F8**: the phase review gate of `docs/design-plan.md`, Steps, on the `rc/v0.3.0-rc.9` candidate. It installs the candidate's wheels from its GitHub prerelease, runs them against a mktemp copy of `benchhand-test-project` with every swap merged in the candidate, and runs `pytest -m rc9`. The runnable paths are the real `benchhand freecad probe` and a test-only job through the runner, because no CAD hook body ships in this spec (FR-056). It records the candidate, the commands and their output, and the owner's required-check setting (FR-055), and compares the record, sealed output, releases and flow state before and after.

Analyze (2026-12-18) adds, by block:

- F1: the `candidate` status and `checksums_url` (FR-054, FR-063), and three limits (FR-070);
- F2: the place and version on the selection (FR-057);
- F3: FR-064 and FR-065;
- F4: the FreeCAD steps inside spec 010's builder, the wheel choice by tags and the per-job writable folders (FR-059, FR-061, FR-069);
- F5: the cli-only shipped manifest, the packaging, the host's deadline, the watchdog's lifecycle, the child policy and the call's scratch folder (FR-056, FR-060, FR-062, FR-066 to FR-068);
- F6: the probe's exit statuses (FR-057);
- F7: the triggers, the CI digest and the promotion (FR-054, FR-055).

## Cross-spec interfaces

| Id | Spec | Interface | State |
| --- | --- | --- | --- |
| X1 | 010 | `FreeCADPython.find()` returns an interpreter with its selection status, place and version, or a reason with a fix (010 M8, R10; FR-052, FR-057) | F2 implements it. The interpreter is the FreeCAD executable; spec 010 sets `FREECADCMD` from it. The status field and the host's downgrade to UNKNOWN, which fails closed, are spec 010's task `bhn-dfpt`. The place and the version, handed to the provider process, are a request on the same seam (FR-057; `analyze.md`, For other specs). |
| X2 | 010 | the freecad environment build: spec 010's builder hands F4 the key's folder and its policy, and F4 fills it | Spec 010's FR-032 and `bhn-5lyd` change under clarify Q1; the lead files it (spec A-11). |
| X3 | 009 | the lookup for the doctor check, and the download step for setup (009 M11, FR-028, FR-034, FR-068) | F2 and F3. Spec 009 drops `freecad.addons` (spec A-11). |
| X4 | 005 | the manifest's `addons` and `lock` shapes (005 FR-031, FR-032) | Used unchanged, apart from the description patch of ruling D1. |
| X5 | 011 | the provenance stamp carries FreeCAD's version and the addon commits (FR-033, FR-050) | Ruling D2 carries the report in `initialize`. Spec 011's `tool/provenance` minor gives the stamp a place for it, and the determinism rule covers it (research R13; FR-053; bead `bhn-jo67`, closed). The code route, spec 010's protocol field and host copy and spec 011's stamp step, is `bhn-mol-psm3.12` (FR-058). |
| X9 | 010 | the reaping of FreeCAD jobs in their own process groups (FR-047, FR-051) | Bead `bhn-arv0`: spec 010's FR-024 covers descendants in their own group or session (spec A-12). |
| X10 | 010 | `benchhand-contracts` installs and imports under Python 3.11, for the bindings the job loads under FreeCAD 1.1.4 | Bead `bhn-vmsq`, a prerequisite of F4 and F5. This spec adds no separate bindings package (spec A-12). |
| X6 | 016 | the STEP files that cad-app hooks read (016 A-3) | No interface of this spec. |
| X7 | 013 | whether a result from another FreeCAD version or commit is stale | Spec 013 decides it (draft PR #129, pending clarify). This spec only reports the facts (spec A-7). |
| X8 | 014 | the MCP server exposes no FreeCAD tool of its own | spec A-4. Spec 014 is being written in parallel. |

## Constitution Check (after design)

The design changes no result of the first check. Two points are rechecked:

- **III.** `benchhand_core.freecad` starts `freecadcmd` as a subprocess and imports neither FreeCAD nor `providers/freecad`. Spec 010's import-boundary test gains `benchhand_core.freecad` in its scan. The provider package is found as a built-in provider's manifest and is never imported by the host.
- **IX.** Only `tests/freecad_compat/` needs FreeCAD, and it runs in its own workflow, not in the PR job (`docs/testing.md`, "Keep the PR job fast").

## Decisions (lead rulings and the owner's platform answer, 2026-12-03)

- **D1, accepted.** Each built-in FreeCAD provider has one hash-pinned lock, in spec 005's manifest `lock`. It holds the addons' packages, the provider's own packages (`benchhand-provider`, `benchhand-contracts`, and through them compiled ones such as `pydantic-core`), and each addon's commit archive with its SHA-256. Its wheels are for FreeCAD's bundled Python ABI, `cp311` for the pinned 1.1.4. When the ABI of the FreeCAD in use differs, the environment build refuses with one finding, `freecad.lock_abi_mismatch`, that names both ABIs (FR-046). Spec 005's description of `lock` takes the patch in the contracts table. Amended at analyze (FR-061): the lock records distributions with their hashes, and the installer picks for each a wheel whose tags FreeCAD accepts (`cp311`, `abi3` or `py3-none-any`). The finding names FreeCAD's tag and the distribution with no compatible wheel.
- **D2, accepted.** The runtime report goes in the `initialize` result, kept per process like `codeDigest`, as a minor change to spec 010's `provider/protocol` (FR-033). Amended at analyze (FR-058): until `bhn-mol-psm3.12` lands, F5 keeps the report in its own process and sends no field, because spec 010 FR-009 drops unknown fields. The earlier text had F5 send it in a `STUB` field until spec 010's PR landed.
- **D3, accepted.** FR-036 stays. For an absent or refused FreeCAD, `benchhand freecad probe` answers with the lookup's refusal, and FR-037's verdict list is amended in the spec. The probe report carries `supported`, `deprecated`, `unsupported` (a failed import or a non-zero exit) and `unknown`.
- **The host side** stays in `benchhand_core.freecad`. The catalogue's owner field for `freecad-runtime` gains `packages/benchhand-core` when F1 publishes its contracts.
- **Addon fetches use no git** (FR-020, FR-021, research R7). Each addon arrives as the HTTPS archive of its pinned commit, such as GitHub's codeload tarball, checked against the lock's SHA-256 and extracted with the standard library inside staging by spec 009 FR-068's rules (superseded by ADR-0026: bead `bhn-kumu`'s rules). An addon host with no archive endpoint is a stated limit.
- **`providers/freecad`** is a uv workspace member, with its runtime packages from its lock.
- **Platforms** (owner, Inbox `msg_01M8XRGYKAXW7Y7SAYNHHVGH3R`): `macos-arm64`, `linux-x86_64` and `linux-aarch64`. No Intel Mac: no download and no CI. Windows, with its `7z` and `zip` archives, Windows paths and a Windows CI runner, is the future-spec epic `bhn-7z0z` (FR-004, spec Out of scope).

- **The AppImage extraction is polled, not validated before it writes** (ruling, bhn-twgwo, 2026-12-19). `--appimage-extract` is the AppImage's own runtime, and it creates entries before any monitor sees them. A check before each write would need an extractor benchhand trusts, and none ships: `squashfs-tools` and the type-2 runtime are not dependencies, and a bundled extractor would be a second parser of an untrusted format. FR-064 stands as written: the monitor polls at a fixed short interval and ends the group at a cap, a special file, a scan error or the deadline. ADR-0026 asks for protection against crashes, bad inputs and ordinary concurrent writers, and the staging folder is private and removed on every failure (FR-016, FR-065), so a few entries written between two polls do no harm. `test_appimage_extract_stops_at_caps` and `test_an_appimage_tree_the_monitor_cannot_read_is_refused` (writer kept alive, group asserted gone) cover the polling. A trusted extractor, if one is ever shipped, reopens this.
- **The DMG and AppImage tests keep their stand-ins** (ruling, bhn-twgwo, 2026-12-19). A native DMG needs `hdiutil` and a native AppImage needs a type-2 runtime and `mksquashfs`. CI has no macOS runner (`macos-arm64` is a download platform, not a CI platform, and the owner's platform answer above has no Intel Mac and no CI for it), and a fixture that CI never builds or mounts is evidence of nothing. The stand-in `hdiutil` and the shell-script AppImage exercise benchhand's own walk, caps, links, detach and monitor, which are the code under test (FR-064). No suite mounts a real DMG or runs a real AppImage today; the first one that does belongs to the qualification work of FR-049, on a machine that has them. A macOS runner reopens this.
- **The `unlisted` downgrade** (lead ruling, 2026-12-03): spec 010's host applies it, on the trusted side, and the provider only reports. The host keeps the status from `find()` per provider process, as it keeps `codeDigest`, and turns every hook result and probe verdict of an `unlisted` process into UNKNOWN. A missing or unknown status counts as `unlisted`. Spec 010's task `bhn-dfpt` (FR-052, spec A-12).

## ADR-0017 exception: the qualification evidence

The evidence records of FR-049 stay a CI artifact outside `contracts/` (lead ruling, round 2). They are CI-internal and only the gate job reads them, so no product boundary carries them. They become a contract when the product reads them, for example when doctor shows that the FreeCAD in use is qualified.

## Questions settled in the plan

The research decisions R1 to R12 settle the rest. The ones a reviewer would check first:

- the host side lives in `benchhand_core.freecad` (R1);
- the version list names three platforms, and its archive kinds are `dmg` and `appimage` (R5);
- the managed root is `platformdirs.user_data_path("benchhand")`, and its override is `BENCHHAND_FREECAD_ROOT` (R4);
- addons arrive as commit archives checked by SHA-256, and FreeCAD runs with a private user folder for each environment (R6, R7);
- the compatibility suite runs in its own workflow, on a change to the list and nightly (R10).

## Review notes

- The two round 3 P2s are in the lows bead `bhn-ro6f`: one evidence record per platform and key, and the FR-006 and FR-009 wording on an explicit unlisted `FREECADCMD` with `--allow-unsupported`.
- The analyze pass of 2026-12-18 applies the critique, the resilience review and the task review as FR-054 to FR-070 and amends FR-045 for the D-44 amendment. [analyze.md](analyze.md) maps each finding to its fix and task.

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`, which is optional. It isn't run in this step; the lead runs it if wanted.

## Complexity Tracking

No constitution violation needs justifying.
