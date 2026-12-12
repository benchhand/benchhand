<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: FreeCAD runtime

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md)

The published shapes are TypeSpec under `contracts/` (ADR-0017). This page lists their fields and the rules beyond them. Models marked *in-process* are Python types in `benchhand_core.freecad` or `providers/freecad`, with no wire form.

## Supported-version list (`contracts/env/freecad-versions.tsp`, new, 0.1.0)

`FreecadVersions`: `versions`, at least one.

`FreecadVersion`:

| Field | Rule |
| --- | --- |
| `version` | three numbers, `^[0-9]+\.[0-9]+\.[0-9]+$`; unique in the list |
| `status` | `supported`, `deprecated` or `removed` (FR-003) |
| `release_url` | https, the release page the downloads and checksums come from |
| `platforms` | at least one `FreecadPlatform`, each platform name at most once (FR-001) |

`FreecadPlatform`: `name` (`macos-arm64`, `linux-x86_64`, `linux-aarch64`; FR-004), `kind` (`dmg`, `appimage`), `url` (https), `sha256` (64 lowercase hex).

Rules beyond the schema, checked by `versions.py` at load:

- the list ships as package data, and a list that fails its contract stops the lookup with a finding, not a crash;
- the newest `supported` version for the platform is the one offered (FR-014).

## Install record (`contracts/env/freecad-install.tsp`, new, 0.1.0)

`FreecadInstall`, kept as `install.json` in each managed install, written last:

| Field | Rule |
| --- | --- |
| `version`, `platform`, `kind`, `url`, `sha256` | as in the list entry it came from |
| `freecadcmd` | relative to the install folder, `/` separators, no drive and no `..` segment |
| `installed_at` | spec 004's `Timestamp` |

A folder without a valid record is not an install. A record whose executable resolves outside its install is not listed. Superseded by ADR-0026; see FR-012 (removed): the lookup checks no ownership, ancestry or install-relative path.

## Probe report (`contracts/env/freecad-probe.tsp`, new, 0.1.0)

`FreecadProbeReport`:

| Field | Rule |
| --- | --- |
| `verdict` | `supported`, `deprecated`, `unsupported` (a failed import or a non-zero exit) or `unknown`. An absent or refused FreeCAD gets no report: the lookup's refusal is the answer (ruling D3, FR-037) |
| `executable`, `found_via` | the lookup's selection; `found_via` is `environment`, `managed`, `path`, `macos-app` or `appimage` |
| `version`, `version_status` | the version read and what the list holds for it, or `unlisted` |
| `modules` | one boolean per module of FR-039's base cases; a module the job didn't report is false |
| `facts`, `fix` | `env/doctor`'s `DoctorFact` and fix text, so doctor and the probe say the same thing |

`supported` and `deprecated` need a clean exit and every module imported (FR-037).

## Lookup (*in-process*)

- **Host**: the platform name, the home folder, the environment, and the managed root of R4. Tests build one by hand, and spec 009's `test_freecad_check_uses_spec28_lookup` uses that.
- **Candidate**: an executable, the place that found it, and its version when read.
- **LookupResult**: one of three outcomes (FR-008):
  - `Selected`: the executable, the place, the version and its status, `supported` or `deprecated`;
  - `Refused`: the candidate, its version and status, and a fix naming the supported versions and the managed download;
  - `Absent`: no candidate, and the fix `benchhand setup`.

  Each carries the findings for skipped managed installs (superseded by ADR-0026; FR-012 is removed: none is skipped for ownership or a writable folder).

Order and selection (FR-005, FR-006, FR-042):

1. When `FREECADCMD` is set, it is the only candidate. An unusable or unsupported one is `Refused`.
2. Otherwise the places are tried in order: managed (newest version first), PATH (`freecadcmd`, then `FreeCADCmd`), the macOS bundle, the AppImage location. The first supported or deprecated candidate is `Selected`.
3. With no such candidate, the first one found is `Refused`. With none, the result is `Absent`.

With `--allow-unsupported`, an unlisted or unreadable candidate is `Selected` with status `unlisted`, and every result it gives is UNKNOWN (FR-009). `find()` hands the status on with the executable, and spec 010's host downgrades every result of an `unlisted` process to UNKNOWN, treating a missing or unknown status as `unlisted` (FR-052, `bhn-dfpt`). A `removed` one stays `Refused`.

## Download step (*in-process*)

`DownloadStep` takes the platform's offer, the consent, the registry's bounds and a transport. Tests pass a local transport. Its outcome is `installed` with the record, or `failed` with a finding. The step is in one of these states:

```text
offered → staging → verified → extracted → published
   └─────────┴─────────┴──────────┴──→ failed (staging cleaned, any earlier install untouched)
```

Each arrow past `offered` checks its bounds. `published` is one atomic rename into a destination resolved again just before it (FR-016).

## FreeCAD environment (*in-process*)

`FreecadEnvironment`, one for each environment key (FR-024):

| Part | Content |
| --- | --- |
| key | FreeCAD version, platform and Python ABI, each addon's url and commit, the lock's sha256, each pinned file's sha256 |
| `site/` | the lock's packages for FreeCAD's Python (R6) |
| `Mod/<addon>/` | each addon, extracted from its commit archive after the lock's SHA-256 matched (R7) |
| `user/` | the private FreeCAD user folder |
| marker | spec 010's ready marker with the complete key (spec 010 FR-039) |

A failed build leaves no marker, and gives `provider-environment-failed` (FR-025).

## Provider lock (`providers/freecad/requirements.lock`, ruling D1)

A requirements file with a hash for every entry, referenced by the manifest's `lock` with its SHA-256 (spec 005 FR-032):

- the provider's own packages and the addons' packages, as wheels for FreeCAD's bundled ABI, `cp311` for 1.1.4, on each of the three platforms;
- one entry for each addon's commit archive, its URL and its SHA-256. F4 reads these itself and doesn't pass them to the installer.

A wheel for another ABI fails the build with `freecad.lock_abi_mismatch` (FR-046).

## Runtime report (`contracts/common/runtime.tsp`, new, 0.1.0; ruling D2)

`RuntimeReport`: the runtime's name (`freecad`) and version, and each addon's url and commit. It is the one shape: spec 010's `initialize` result and spec 011's `ProvenanceProvider` (bead `bhn-jo67`) both reference it. It is an optional object in the `initialize` result. The host keeps it per process, as it keeps `codeDigest`, and gives it to spec 011's stamp through `ProviderUse`. Until spec 010's minor lands, F5 carries it as a provider-side stub that the host ignores.

## FreeCAD job (`contracts/provider/freecad-job.tsp`, new, 0.1.0)

The runner writes the job spec to a file that a separate FreeCAD process reads, and the job writes its result back, so both are published contracts (ADR-0017, FR-048). Their bindings are generated into `benchhand-contracts`, which the job imports under FreeCAD's Python.

`JobSpec`:

| Field | Rule |
| --- | --- |
| `run_id` | a fresh id for each call |
| `hook` | the `cad-app` hook id, such as `cad-app/drawing` |
| `params` | the hook's params, as the params model that the hook's own spec adds to `provider/protocol` |
| `result_path` | inside the request's `outDir` |
| `deadline` | spec 004's `Timestamp` |

`JobResult`:

| Field | Rule |
| --- | --- |
| `run_id` | equal to the spec's, or the result is refused (FR-029) |
| `status` | `ok` or `failed` |
| `result` | with `ok`: the hook's result, as the result model that the hook's own spec adds |
| `finding` | with `failed`: one finding, filtered as FR-035 says |

A result that isn't complete JSON, or that fails the contract, is refused (FR-029).

Each job's watchdog leads its own process group and session. It holds the read end of a pipe from the provider from before FreeCAD starts, and ends the group at that pipe's end-of-file (FR-047, FR-051, research R8).

```text
written → running → result seen → its own group reaped → provider answers
             ├──→ deadline or cancel → its own group killed → hook fails with spec 010's outcome
             └──→ provider gone (pipe EOF) → the job ends its own group
```

## Qualification evidence (CI record, research R10)

One record per platform and run: the platform, the result, the run's URL and the key of FR-049. The key holds the FreeCAD archive's SHA-256, the host runtime's code digest, the lock's SHA-256 and the suite revision. The record is a CI artifact that only the gate job reads, so it stays outside `contracts/`, as the plan's ADR-0017 exception records.

## Limits (`contracts/config/benchhand.tsp`, `freecad` table, minor)

| Entry | Default | Ceiling |
| --- | --- | --- |
| `freecad.version_read_timeout_s` | 15 | 240 |
| `freecad.probe_timeout_s` | 120 | 1,920 |
| `freecad.addon_fetch_timeout_s` | 600 | 9,600 |
| `freecad.addon_fetch_max_bytes` | 536,870,912 | 8,589,934,592 |

Precedence is plain within each ceiling (spec 009 FR-074); the earlier "Project may raise" column, all "no", is superseded by ADR-0026.

The defaults are estimates, measured when the runtime lands (ADR-0024 Consequences; bead `bhn-3muc.1`).

## Finding codes

All under `freecad.`, with severity and a fix:

- `freecad.absent` and `freecad.unsupported_version`;
- `freecad.unusable_override` (FR-006);
- `freecad.cache_unsafe` and `freecad.cache_untrusted` (FR-012, from the prior branch). Superseded by ADR-0026: FR-012 is removed and these two codes are not raised;
- `freecad.download_digest_mismatch`, `freecad.download_limit` and `freecad.extract_refused` (FR-015 to FR-017);
- `freecad.addon_digest_mismatch`, `freecad.addon_fetch_failed` and `freecad.addon_extract_refused` (FR-020, FR-021);
- `freecad.lock_abi_mismatch`, naming the lock's ABI and FreeCAD's (FR-046);
- `freecad.job_result_invalid` (FR-029);
- `freecad.module_missing` (FR-037).

Host diagnostics such as timeouts stay spec 010's `provider.*` codes.
