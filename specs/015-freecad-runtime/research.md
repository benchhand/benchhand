<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: FreeCAD runtime

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-12-03

The spec has no open clarification. Each entry records a design decision, the reason for it and the alternatives considered.

## R1. Where the host side lives

- **Decision**: the list, the lookup, the locator, the download and the addon build step live in `benchhand_core.freecad`. The provider that runs under FreeCAD's Python lives in `providers/freecad`.
- **Rationale**: spec 010 FR-040 forbids the core from importing a provider's code. Spec 009's doctor check must read the lookup without starting a provider or using the network (009 FR-028, `bhn-mfw8`). The FreeCAD seam is already a core module, `benchhand_core.providers.environments.freecad` (spec 010 plan). The host side imports nothing from FreeCAD, so Constitution III holds. The prior branch made the same split for its code.
- **Alternatives**: all of it in `providers/freecad`, as the catalogue's owner field has it. Then the core would import a provider package, against spec 010 FR-040. The catalogue's owner field gains `packages/benchhand-core` when F1's contracts publish.

## R2. What the prior branch gives

- **Decision**: rebase the prior branch's FreeCAD commits (`e2958384` to `aa7591cd`), keep the code and tests that match this spec, and change the rest as the plan's blocks say.
- **Rationale**: Constitution VIII. The branch has 13 commits with about 1,550 test lines, and a security review of its install path that produced the ownership, ancestor and staging checks. Superseded by ADR-0026 for current work: the ownership and ancestor checks and the custom extractor are not ported. The install and the extraction follow spec 009 FR-068 (staging, the stdlib `data` filter or a zip member-name check, the fixed caps, one atomic rename); see FR-016 and FR-021. The text stays as history.
- **Reused**:
  - `contracts/env/freecad-versions.tsp` and `freecad-install.tsp`, and `freecad-versions.toml` with 1.1.4 from FreeCAD's release checksums (F1);
  - `versions.py` and `test_freecad_versions.py` (F1);
  - the lookup and version judgement in `probe.py` and `test_freecad_probe.py`. The lookup order is already the variable, then the managed install, then PATH, as clarify Q2 chose (F2);
  - `install.py`, `unpack.py` and `test_freecad_install.py`: staging, the extraction budgets, the entry counting, the ownership and ancestor checks, and the resolved launch path (F2, F3). Superseded by ADR-0026; see FR-016: port the staging, the launch path and the fixed caps, and use the stdlib `data` filter in place of the custom extractor and its ownership and ancestor checks;
  - `in_freecad.py`'s marker-line report, which ignores FreeCAD's own start-up output (F6);
  - `docs/freecad-install.md`'s accepted limits, as user docs (F3).
- **Changed**:
  - the managed root moves from the macOS cache folder to the user data folder (R4);
  - Windows, the Intel Mac and the `7z` and `zip` archive kinds go (R5);
  - the probe's own `DoctorFinding` model gives way to `env/doctor`'s fields;
  - the download bounds are the fixed constants of `benchhand_core.env.limits` (superseded by security cut S24: they once read spec 009's registry);
  - the module list is FR-039's base cases: Part, TechDraw and Assembly, where the prior list had `Import` in place of `Assembly`.
- **Alternatives**: rewrite from the spec alone. That loses tested security fixes.

## R3. Reading a candidate's version

- **Decision**: the lookup runs `<candidate> --version` with an empty stdin, under `freecad.version_read_timeout_s`, with the allowlisted environment of spec 010 A-4. It reads the first three-part version from the output. A candidate whose read fails, times out or prints no such version is unlisted (spec edge cases).
- **Rationale**: `--version` starts no GUI and imports no workbench, so it is fast enough for SC-002. The prototype's `CAD_TOOL.version_args` is `("--version",)` (`reference/skills/cad-flow/tests/test_preflight.py:445`).
- **Alternatives**: run the module probe for every candidate. That takes seconds per candidate and belongs to the probe (FR-037).

## R4. The managed root

- **Decision**: `platformdirs.user_data_path("benchhand") / "freecad" / <version>`. On Linux this is `~/.local/share/benchhand/freecad/<version>`, or under `$XDG_DATA_HOME`, and on macOS `~/Library/Application Support/benchhand/freecad/<version>`. `BENCHHAND_FREECAD_ROOT` replaces the folder (FR-044).
- **Rationale**: clarify Q5. ADR-0024 already makes `platformdirs` a direct dependency of `benchhand`. The variable isn't a limit, so ADR-0024's rule against setting limits from the environment doesn't apply. It has its own name, because the prior branch's `BENCHHAND_CACHE_DIR` moved more than FreeCAD.
- **Alternatives**: D5's literal path on every platform. It ignores the macOS convention, which clarify Q5 chose.

## R5. Platforms and archive kinds

- **Decision**: the version-list contract names three platforms, `macos-arm64`, `linux-x86_64` and `linux-aarch64`, and two archive kinds, `dmg` and `appimage`. An entry lists only the platforms that FreeCAD's release has a download for.
- **Rationale**: the owner's answer of 2026-12-03 (Inbox `msg_01M8XRGYKAXW7Y7SAYNHHVGH3R`): macOS on Apple silicon and Linux, no Intel Mac, and Windows as a future spec (spec FR-004). The prior branch's Windows paths, its `7z` and `zip` extractors and its `macos-x86_64` entry go. Windows is the epic `bhn-7z0z`. Adding a platform later is a minor version.
- **Alternatives**: keep the extractors for the container's build. The container image installs FreeCAD in its own build (spec A-6), not through the managed download.

## R6. How the provider's packages and the addons reach FreeCAD's Python

- **Decision**: F4 builds each environment in spec 010's folder for its key:
  - `site/`: the lock's packages, installed with `uv pip install --require-hashes --no-deps --target site/ --python-version <FreeCAD's> --python-platform <host's>` from the lock file, after its sha256 matches (FR-022). spec 010's builder policy decides the index and the network;
  - `Mod/<addon>/`: each addon, from its commit archive (R7);
  - `user/`: an empty FreeCAD user folder.

  The job runs `freecadcmd` with `PYTHONPATH=site/` and with `FREECAD_USER_HOME`, `FREECAD_USER_DATA` and `FREECAD_USER_TEMP` pointing into `user/`, whose `Mod` is a link to `Mod/`. So FreeCAD reads neither the user's settings nor their addons, and writes to neither (FR-023).
- **Rationale**: a folder installed with `--target` needs no virtual environment built on FreeCAD's interpreter. An AppImage's interpreter path changes on each run, so a venv tied to it breaks. The FreeCAD user folder variables are FreeCAD's own. F7 has a case that checks them on each qualified version, because their behaviour is FreeCAD's and can change.
- **Alternatives**:
  - a venv on FreeCAD's Python with system site packages. That breaks on AppImages, as above;
  - installing into FreeCAD's own `Mod` or site folders. FR-018 and FR-023 forbid it.
- **Lock (ruling D1)**: the lock holds the addons' packages and the provider's own, with compiled wheels such as `pydantic-core` built for FreeCAD's bundled ABI, `cp311` for 1.1.4, on each of the three platforms. It also records each addon archive's SHA-256. Before any install, F4 reads FreeCAD's ABI tag from `freecadcmd` and compares it with the lock's. A mismatch refuses the build with `freecad.lock_abi_mismatch`, naming both (FR-046).
- **Amended at analyze (2026-12-18)**: `user/` is a template, and each job gets its own user, data and temp folders in its call's scratch folder, because equal keys share the environment and spec 010 FR-039 forbids changing it after the build (FR-069). The job's environment drops the server's `PYTHON*` and FreeCAD path variables before these are set (FR-067). F4 reads FreeCAD's Python tags and lets the installer pick compatible wheels rather than compare one ABI tag (FR-061). The steps run inside spec 010's builder (FR-059).

## R7. Fetching an addon at its commit

- **Decision**: no git (lead ruling, 2026-12-03). For each addon, F4 builds the commit archive's URL from the addon's url and commit: for a GitHub repository, `https://codeload.github.com/<owner>/<repo>/tar.gz/<commit>`. It downloads the archive into private staging, streaming through SHA-256, under `freecad.addon_fetch_timeout_s` and `freecad.addon_fetch_max_bytes`. The digest must equal the one the provider's lock records for that url and commit, or the build stops before any extraction (FR-020). `tarfile` then extracts it into staging under bead `bhn-kumu`'s rules (FR-021). Superseded by ADR-0026; see FR-021 and 009 FR-068: the extraction uses the stdlib `data` filter and the fixed caps, and the per-part no-link extractor below is history:
  - each member is created relative to the staging folder, one part at a time, with no link followed;
  - a symbolic or hard link, a device, a FIFO, an absolute path, a `..` part and a NUL are refused;
  - the entry count and the extracted bytes are bounded as F3's extractor bounds them.

  The single top folder of the archive becomes `Mod/<addon>/`, published by one rename.
- **Rationale**: a commit archive is one HTTPS download with a digest, like every other pinned file (spec 010 FR-071), so the host needs no `git` and runs no repository code. The commit id in the URL selects the tree, and the lock's SHA-256 pins its exact bytes, which stands in for spec 005's commit check after checkout (plan M19). GitHub doesn't guarantee that a commit's archive keeps the same bytes: its January 2023 compression change altered archive checksums and was rolled back after it broke pinned hashes (assumption, from memory; recheck at F4). So F7 refetches the pinned archives nightly, and a drift shows as a failed digest before a user meets it.
- **Alternatives**:
  - git fetch by commit with hooks off. It needs `git` on every host, and it runs more code on untrusted input;
  - pinning the archives as `files` in the manifest. The lock already carries every hash of the environment (ruling D1).
- **Limit**: an addon whose host serves no archive for a commit can't be pinned, so it can't be used. Each built-in addon is on GitHub.

## R8. The job runner

- **Decision**: each hook call writes a job spec to its `outDir` as a `Provider.FreecadJob.JobSpec` document (FR-048). It then starts the watchdog `job_guard.py` as a child of the provider with `start_new_session=True`, so the watchdog leads the job's process group and session (FR-027, FR-043, FR-047, FR-051). The watchdog starts `freecadcmd job_main.py` in that group. The job spec's path travels in an environment variable, because `freecadcmd` opens every argument after the script as a document. The job writes a `JobResult` to a temporary name and renames it, and the result carries the run's id (FR-028).
  - **Success, timeout and cancel**: the runner polls for a complete result and reads it once more after the job exits. It kills the job's own group when it returns, at the deadline or on cancel, and never signals the provider's group (FR-029 to FR-031). The provider then answers the hook.
  - **The provider goes away**: the runner gives the watchdog the read end of a pipe whose write end only the provider holds. The watchdog blocks on it from before FreeCAD starts. At end-of-file, which also comes when the provider is killed outright, it kills the whole group and exits. So a FreeCAD that hangs during start-up, before `job_main.py` runs, is still ended. The watchdog imports nothing from FreeCAD and runs under the provider's own interpreter with `-I`. On a clean shutdown the provider kills every running job's group before it exits (FR-047, FR-051).
  - **Spec 010**: its host still kills the provider's group on every exit path (010 FR-024). The watchdog carries that kill to each job group. Spec 010's bead `bhn-arv0` makes FR-024 cover descendants in their own group or session; how spec 010 checks it is spec 010's design (spec A-12).
- **Rationale**: the prototype's runner killed its job's group, and in the prototype that group was the job's own (`reference/skills/cad-motion/tests/test_freecad_assembly.py:44`). A job in the provider's group would take the provider and its sibling calls down with it. The pipe works on macOS and Linux alike; Linux's parent-death signal has no macOS equivalent.
- **Alternatives**:
  - the job in the provider's group, as the plan first had it. It kills the provider (review round 1, P1);
  - the pipe watched by a thread in `job_main.py`, as round 1 had it. A FreeCAD that hangs before the script runs never reads it (review round 2, P1);
  - a parent-death signal. It is Linux only;
  - the provider reporting each job's group to the host for the host to kill. It puts this spec's process tree into spec 010's protocol.
- **Amended at analyze (2026-12-18)**:
  - the job spec and result go in a scratch folder private to the call, outside `outDir`, removed before the provider answers, because spec 010's host refuses any unlisted file in `outDir` (FR-068). The decision above wrote them to `outDir`;
  - the runner has no deadline of its own. The host's `$/cancelRequest` stops the job, and the runner answers `request-cancelled` after the group is reaped (FR-062);
  - the provider holds the only write end of the pipe, opened non-inheritable, and the watchdog stops its group with TERM, a grace and KILL, and is reaped by the provider (FR-066);
  - FreeCAD's stdout and stderr go to pipes of their own, never to the protocol stream (FR-067).

## R9. The probe

- **Decision**: the probe is the provider's `cli/run` hook `probe`. It runs `job_main.py` in probe mode, which prints one marker line with the version and the result of each module import. It returns an `Env.FreecadProbe` report. Where the host refuses to start the provider, the lookup's refusal is the answer (ruling D3, FR-037).
- **Rationale**: FR-036 and FR-037. The marker line is from the prior branch's `in_freecad.py`.
- **Alternatives**: an in-process CLI entry point in the core, which could report every verdict. The lead kept FR-036's provider route.
- **Amended at analyze (2026-12-18)**: the marker line is read from FreeCAD's own stdout pipe, not the provider's protocol stdout (FR-067). The place, version and status come from the host's selection, handed to the provider process (FR-057). The probe's `cli` entry is the shipped provider's only hook until a `cad-app` hook lands (FR-056).

## R10. The compatibility suite in CI

- **Decision**: `tests/freecad_compat/` runs in its own workflow, `freecad-compat.yml`, on `ubuntu-24.04`, `ubuntu-24.04-arm` and `macos-14` runners, one for each platform.
  - **Inputs**: one file, `tests/freecad_compat/inputs.toml`, lists the paths the suite exercises, and both the change detection and the digest read it. It holds `freecad-versions.toml`, `packages/benchhand-core/src/benchhand_core/freecad/`, `providers/freecad/` with its lock, `tests/freecad_compat/`, and the shared host the suite runs through: spec 010's launcher and environment builder under `packages/benchhand-core/src/benchhand_core/providers/`, `packages/benchhand-provider/`, `packages/benchhand-contracts/` and the `contracts/` sources, the limit registry under `benchhand_core/config/`, `uv.lock` and the workflow file. A new shared module the suite starts to use is added there in the same change, and the suite's import check fails when a module it loads from the repository is missing from the list.
  - **Triggers**: a pull request or a push to `main` that changes any listed path. It also runs nightly on `main`, and refetches the pinned archives there (R7).
  - **Evidence**: each platform job writes one record for its platform and qualification key, with its version, its key, its result and the run's URL (FR-049). The record's file and artifact are named by the version and the platform, so two supported versions on one platform each have their own. The key holds four inputs:
    - the FreeCAD archive's SHA-256, from the list;
    - the host runtime's code digest: the code digest of spec 010 FR-029, computed over every code and config path of `inputs.toml`;
    - the provider's lock SHA-256;
    - the suite revision: the code digest of `tests/freecad_compat/`.
  - **Gate**: a final job in the same run needs every platform job. It computes the key for the head commit and fails unless each `supported` entry has a passing record with that key on each listed platform. So a pass from an earlier run for the same archive doesn't count.
  - **Required check**: the gate is a required status check. A path-filtered workflow leaves a required check pending on a pull request that changes none of its paths. So the workflow always starts, and a first job decides from the changed files whether to qualify or to report a skip as a pass.
  - **Cases**: a headless start, the version read, the imports Part, TechDraw and Assembly, the TechDraw templates, and the private user folder of R6. A hook spec adds its golden case under the same harness (FR-045).
- **Test**: `test_shared_host_change_requires_qualification` changes one file under `benchhand_core/providers/` only, and checks that the change detection asks for qualification and that the key differs. `test_contract_only_change_requires_qualification` does the same for one file under `contracts/` only.
- **Rationale**: `docs/testing.md` keeps FreeCAD out of the PR job. Keying the evidence by every input means a host, shared-host or lock change that breaks headless start fails the gate, even with the archive unchanged (review rounds 1 and 2, P1).
- **Alternatives**:
  - evidence keyed by the archive's SHA-256 alone, as the plan first had it. A host change could break FreeCAD while an old pass still satisfied the gate;
  - the suite in the end-to-end job. It couldn't gate a list change on its own.
- **Windows**: no Windows runner in this spec. It belongs to the epic `bhn-7z0z`.
- **Amended at analyze (2026-12-18)** (FR-054, FR-055, FR-063):
  - **Triggers**: four. On `merge_group` the gate is the required check, and it qualifies the merge-queue tree when a listed path changes. `release-candidate.yml` calls it (`workflow_call`), and it runs the whole matrix on the candidate's commit with no skip. Pull requests run it for early feedback, and the nightly run covers `main`. The earlier triggers, pull requests, pushes to `main` and the nightly run, all run before or after the tree that lands or ships;
  - **The host runtime's digest** is this spec's CI digest: the SHA-256 of the sorted list of each file's repository-relative path and the SHA-256 of its bytes, over the files under `inputs.toml`'s paths. It isn't spec 010's provider `codeDigest` (010 R14), which hashes a provider's code roots and an environment-key trailer;
  - **Candidates**: the suite installs a `candidate` entry's pinned archive through the download step's install path. A promotion to `supported` is a change of its own that passes the gate;
  - **Checksums**: the nightly run and each list change compare each entry's sha256 with the release's published checksum asset (`checksums_url`).

## R11. The prototype oracles ported as tests

Each prototype case is ported only if it guards behaviour benchhand still has (`docs/testing.md`). From `reference/skills/cad-flow/tests/test_preflight.py`:

| Prototype case | Ported as | Change |
| --- | --- | --- |
| `test_configured_command_takes_priority` | `test_freecadcmd_wins_over_every_place` | none |
| `test_required_freecad_rejects_an_unusable_override_without_falling_back` | `test_unusable_freecadcmd_is_refused_without_fallback` | now without `CAD_REQUIRE_FREECAD`: it always refuses (FR-006) |
| `test_path_command_precedes_app_bundle_and_user_command` | `test_managed_then_path_then_bundle_then_appimage` | the managed folder comes first (clarify Q2) |
| `test_macos_bundle_precedes_user_command` | covered by the order case above | none |
| `test_installer_managed_appimage_location_is_not_searched` | `test_freecad_outside_the_searched_places_is_not_found` | the prototype's `/opt` location becomes any unsearched folder |
| `test_missing_configured_freecad_fails_with_install_hint` | `test_absent_freecad_fix_names_setup` | the fix names `benchhand setup`, not a manual install (spec 009 FR-028) |
| `test_templates_listed_inside_freecad_pass_after_its_mount_is_gone` | `test_appimage_paths_are_read_during_the_run` (F6) | none |

From `reference/skills/cad-motion/tests/test_freecad_assembly.py`, in F5's runner tests:

| Prototype case | Ported as |
| --- | --- |
| `test_result_must_be_valid_and_for_this_run` | `test_stale_or_invalid_result_is_refused` |
| `test_run_job_returns_on_valid_result_and_reaps_lingering_child` | `test_valid_result_returns_and_reaps_the_group` |
| `test_a_job_that_writes_its_result_and_exits_after_the_first_read_is_read_again` | `test_result_written_at_exit_is_read_again` |
| `test_a_partial_result_read_before_the_job_exits_is_read_again` | `test_partial_result_is_read_again_after_exit` |
| `test_the_job_never_leaves_a_partial_result_at_the_result_path` | `test_interrupted_job_leaves_no_partial_result` |

Not ported:

- `test_setup.py`'s cases that stop setup on a missing FreeCAD. The owner made the FreeCAD check optional (spec 009, lead decision 009-Q4), so they guard behaviour benchhand no longer has;
- `test_clean_envs.py`. Spec 010 retires the environment cleaner (010 FR-034);
- `freecad_views_job.py`. It is the drawings spec's golden case, not a runtime test.

## R12. The limits

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md) and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). The "project may raise" column is dropped, because precedence is plain. A key that became a fixed constant or was removed is retired and gives `settings.retired_key`. The table below stays as history.*

- **Decision**: F1 registers the four entries of FR-040 in spec 009's registry, with `project may raise` false and ceilings of 16 times the default (ADR-0024 decision 7). F3 holds the download and extraction bounds as the fixed constants of spec 009 (`benchhand_core.env.limits`; 009 FR-068; ADR-0026; security cut S24). The keys `setup.download_timeout_s` and `setup.download_max_bytes` are retired and no registry entry holds them (earlier text read them from spec 009's registry, `bhn-9ljy`). F5 registers no limit of its own, because the hook deadlines are spec 010's.
- **Rationale**: ADR-0024 decisions 2, 5 and 7.
- **Alternatives**: hook-level deadlines for each job. They would double spec 010's timers.
- **Amended at analyze (2026-12-18)**: `freecad.addon_fetch_max_bytes` is the fixed constant `ADDON_FETCH_MAX_BYTES`, 512 MiB, because ADR-0026 replaces tunable work caps with constants (FR-070). The three remaining entries are waits.

## R13. The runtime report in the provenance stamp

- **Decision**: the report has one shape and travels in three steps, each owned by one spec:
  1. one shape, `Common.Runtime.RuntimeReport` in `contracts/common/runtime.tsp`, which both contracts below reference;
  2. the provider sends it in its `initialize` result (spec 010's protocol, minor; FR-033);
  3. the host keeps it per process and puts it on `ProviderUse` (spec 010);
  4. spec 011's provenance step copies it into the stamp's provider entry, with a new optional `runtime` object on `ProvenanceProvider`. It is a `RuntimeReport` (spec 011's `tool/provenance`, minor; FR-050; bead `bhn-jo67`). The determinism rule covers it (FR-053).
- **Test**: `test_runtime_report_reaches_the_stamp` (F5, API) starts the FreeCAD provider with a stand-in `freecadcmd` and two addons, calls a hook through spec 011's chain, and reads FreeCAD's version and both commits from the emitted stamp. `test_stamp_follows_the_runtime_report` makes two calls with the same arguments, input bytes and provider code: equal stamps under the same FreeCAD, different stamps after a switch to another FreeCAD version (FR-053). Until spec 010's protocol minor and `bhn-jo67` land, both tests are marked with the stub's swap bead and are expected to fail.
- **Rationale**: `contracts/tool/provenance.tsp` has `name`, `version` and `code_sha256` on a provider, and no place for the FreeCAD version or the addon commits (review round 1, P1).
- **Alternatives**: packing them into `version` as text. That loses the addon list's structure, and a reader would have to parse it.
