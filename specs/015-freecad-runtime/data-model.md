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
| `status` | `candidate`, `supported`, `deprecated` or `removed` (FR-003, FR-054). A `candidate` is never offered and the lookup treats it as unlisted |
| `release_url` | https, the release page the downloads and checksums come from |
| `checksums_url` | https, where the release publishes each platform's sha256. A change to the entry is checked against it (FR-063). It is a checksum asset of sha256 and file name lines, or, ending in `/`, the release's download folder, with `<file>-SHA256.txt` beside each download |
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

A folder without a valid record is not an install. A record whose executable resolves outside its install is not listed: the lookup validates the record against its published schema and checks that the resolved executable stays inside the install folder. Superseded by ADR-0026; see FR-012 (removed): the lookup checks no ownership or ancestry of the install.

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

1. When `FREECADCMD` is set, it is the only candidate. One that is missing, isn't executable or can't be started is `Refused` with `freecad.unusable_override`. A runnable one that isn't `supported` or `deprecated` is `Refused` unless `--allow-unsupported` is given and it is unlisted (below). Nothing falls back to another place (FR-006).
2. Otherwise the places are tried in order (FR-005):
   - managed: each install under the managed root with a valid record, at its `freecadcmd`, newest version first and then by folder name;
   - PATH: `freecadcmd`, then `FreeCADCmd`;
   - the macOS bundle, on macOS only: `FreeCAD.app/Contents/Resources/bin/freecadcmd` under `~/Applications`, then `/Applications`;
   - the user AppImage location: `~/.local/bin/freecadcmd`, the link a manual AppImage install makes.

   The first supported or deprecated candidate is `Selected`.
3. With no such candidate, the first one found is `Refused`. With none, the result is `Absent`.

With `--allow-unsupported`, an unlisted, unreadable or `candidate` version is `Selected` with status `unlisted`, and every result it gives is UNKNOWN (FR-009). `find()` hands the status on with the executable, and spec 010's host downgrades every result of an `unlisted` process to UNKNOWN, treating a missing or unknown status as `unlisted` (FR-052, `bhn-dfpt`). A `removed` one stays `Refused`, and so does a file that is missing, isn't executable or can't be started.

Tie-break: with several unsupported candidates and `--allow-unsupported`, the first `unlisted` candidate in the order of step 2 is `Selected`. A `removed` candidate and one that can't be started are skipped; when only those remain, the first one found is `Refused`. Without the option, the first one found is `Refused` (FR-042).

The same rules as a table (spec.md, the lookup table):

| Situation | Without `--allow-unsupported` | With `--allow-unsupported` |
| --- | --- | --- |
| `FREECADCMD` missing, not executable or can't be started | `Refused`, no fallback | `Refused`, no fallback |
| `FREECADCMD` runnable, `supported` or `deprecated` | `Selected` | `Selected` |
| `FREECADCMD` runnable, unlisted, `candidate` or no version | `Refused`, no fallback | `Selected` as `unlisted`, no fallback |
| `FREECADCMD` runnable, `removed` | `Refused`, no fallback | `Refused`, no fallback |
| unset, a `supported` or `deprecated` candidate | the first in order is `Selected` | the same |
| unset, only unsupported candidates | the first found is `Refused` | the first `unlisted` is `Selected`, else the first found is `Refused` |
| unset, nothing found | `Absent`, fix `benchhand setup` | the same |

The three platform names of FR-004 are the supported platform set, not assets that every entry must have. An entry lists one platform or more, and where no entry lists the machine's platform, setup offers no download and the doctor's fix is the manual install of a supported FreeCAD.

## Download step (*in-process*)

`DownloadStep` takes the platform's offer, the consent, the fixed bounds and a transport. Tests pass a local transport. Its outcome is `installed` with the record, `already_installed` with the existing record, `unconfirmed` with the record and a finding when the folder fsync after the rename fails, or `failed` with a finding. A staging folder that can't be removed adds a `freecad.staging_left` note to any outcome. The compatibility suite calls its install path with a `candidate` entry directly (FR-054). The step is in one of these states:

```text
offered → locked → staging → verified → extracted → recorded → published
   │        └─→ already_installed (a valid install.json with the same sha256)
   └─────────┴─────────┴──────────┴───────────┴──────────→ failed (staging cleaned, any earlier install untouched)
```

`locked` holds the exclusive lock on `freecad/.<version>.lock`. Staging lies inside the managed root. `extracted` ends with an fsync of every file and folder of the tree, and its `freecadcmd` must pass the lookup's runnable check. `recorded` writes `install.json` by ADR-0026's atomic write. `published` is one no-replace rename of staging to `freecad/<version>` and a folder fsync. A `freecad/<version>` folder without a valid record fails with `freecad.install_conflict` and stays (FR-065). Each state past `offered` checks its bounds, and extraction checks them while it writes (FR-064).

## FreeCAD environment (*in-process*)

`FreecadEnvironment`, one for each environment key (FR-024):

| Part | Content |
| --- | --- |
| key | spec 010's canonical key (`key.py`) with the FreeCAD version, platform and Python tags, and each addon's url and commit, added; it covers the lock's sha256 and each pinned file's name and sha256 (FR-024, FR-059) |
| `site/` | the lock's packages for FreeCAD's Python (R6), never written after the build |
| `Mod/<addon>/` | each addon, extracted from its commit archive after the lock's SHA-256 matched (R7), never written after the build |
| `user/` | the template of the FreeCAD user folder. Each job gets its own user, data and temp folders in its call's scratch folder, with `Mod` linked to `Mod/` (FR-069) |
| marker | spec 010's ready marker with the complete key (spec 010 FR-039) |

The build runs as FreeCAD steps inside spec 010's builder, which owns the lock bytes, the deadline and cancel, staging, publication and the marker (FR-059). A failed build leaves no marker, and gives `provider-environment-failed` (FR-025).

## Provider lock (`providers/freecad/requirements.lock`, ruling D1)

A requirements file with a hash for every entry, referenced by the manifest's `lock` with its SHA-256 (spec 005 FR-032):

- the provider's own packages and the addons' packages, as pinned distributions with a hash for each wheel, for FreeCAD's bundled Python on each of the three platforms. The installer picks a wheel whose tags FreeCAD accepts: `cp311` for 1.1.4, `abi3` or `py3-none-any` (FR-061). In development and CI, the `benchhand-freecad` entry is replaced by the wheel built from the workspace member (FR-060);
- one entry for each addon's commit archive, its URL and its SHA-256. F4 reads these itself and doesn't pass them to the installer.

A pinned distribution with no compatible wheel fails the build with `freecad.lock_abi_mismatch`, naming FreeCAD's tag and the distribution (FR-046, FR-061).

## Runtime report (`contracts/common/runtime.tsp`, new, 0.1.0; ruling D2)

`RuntimeReport`: the runtime's name (`freecad`) and version, and each addon's url and commit. It is the one shape: spec 010's `initialize` result and spec 011's `ProvenanceProvider` (bead `bhn-jo67`) both reference it. It is an optional object in the `initialize` result. The host keeps it per process, as it keeps `codeDigest`, and gives it to spec 011's stamp through `ProviderUse`. Until `bhn-mol-psm3.12` lands the `initialize` field, F5 keeps it in the provider's process and sends nothing (FR-058).

## FreeCAD job (`contracts/provider/freecad-job.tsp`, new, 0.1.0)

The runner writes the job spec to a file that a separate FreeCAD process reads, and the job writes its result back, so both are published contracts (ADR-0017, FR-048). Both files live in the call's scratch folder, outside `outDir`, which the runner removes before it answers (FR-068). Their bindings are generated into `benchhand-contracts`, which the job imports under FreeCAD's Python.

`JobSpec`:

| Field | Rule |
| --- | --- |
| `run_id` | a fresh id for each call |
| `hook` | the `cad-app` hook id, such as `cad-app/drawing` |
| `params` | the hook's params, as the params model that the hook's own spec adds to `provider/protocol` |
| `result_path` | inside the call's scratch folder, outside `outDir` (FR-068) |

`JobSpec` has no deadline: the host owns it and sends `$/cancelRequest` (FR-062). The earlier `deadline` row is dropped.

`JobResult`:

| Field | Rule |
| --- | --- |
| `run_id` | equal to the spec's, or the result is refused (FR-029) |
| `status` | `ok` or `failed` |
| `result` | with `ok`: the hook's result, as the result model that the hook's own spec adds |
| `finding` | with `failed`: one finding, its text capped at the sink as spec 010 FR-073 says (FR-035, FR-067) |

A result that isn't complete JSON, that fails the contract, that isn't a regular file inside the scratch folder, or that passes the result cap is refused (FR-029, FR-068).

Each job's watchdog leads its own process group and session. It holds the read end of a pipe from the provider from before FreeCAD starts, and ends the group at that pipe's end-of-file (FR-047, FR-051, research R8). The provider holds the only write end (FR-066).

```text
written → running → result seen → its own group reaped → scratch removed → provider answers
             ├──→ $/cancelRequest (host deadline or client cancel) → its own group reaped → request-cancelled
             └──→ provider gone (pipe EOF) → the watchdog ends its own group
```

## Qualification evidence (CI record, research R10)

One record per platform and qualification key, from each run: the version, the platform, the result, the run's URL and the key of FR-049. Each record has a file of its own, named by the version and the platform, so two supported versions on one platform each satisfy the gate with a record of their own. The key holds the FreeCAD archive's SHA-256, the host runtime's CI digest over `inputs.toml` (FR-055), the lock's SHA-256 and the suite revision. The record is a CI artifact that only the gate job reads, so it stays outside `contracts/`, as the plan's ADR-0017 exception records.

## Limits (`contracts/config/benchhand.tsp`, `freecad` table, minor)

| Entry | Default | Ceiling |
| --- | --- | --- |
| `freecad.version_read_timeout_s` | 15 | 240 |
| `freecad.probe_timeout_s` | 120 | 1,920 |
| `freecad.addon_fetch_timeout_s` | 600 | 9,600 |

Amended at analyze (FR-070): the addon byte bound is the fixed constant `ADDON_FETCH_MAX_BYTES`, 536,870,912 (512 MiB), not an entry. The earlier row `freecad.addon_fetch_max_bytes` (default 536,870,912, ceiling 8,589,934,592) never shipped.

Precedence is plain within each ceiling (spec 009 FR-074); the earlier "Project may raise" column, all "no", is superseded by ADR-0026.

The defaults are estimates, measured when the runtime lands (ADR-0024 Consequences; bead `bhn-3muc.1`).

## Finding codes

All under `freecad.`, with severity and a fix:

- `freecad.absent` and `freecad.unsupported_version`;
- `freecad.unusable_override` (FR-006);
- `freecad.cache_unsafe` and `freecad.cache_untrusted` (FR-012, from the prior branch). Superseded by ADR-0026: FR-012 is removed and these two codes are not raised;
- `freecad.download_digest_mismatch`, `freecad.download_limit` and `freecad.extract_refused` (FR-015 to FR-017, FR-064);
- `freecad.install_conflict`, a version folder without a valid record, or a version lock that is a link or not a regular file (FR-065);
- `freecad.install_unconfirmed`, an install published whose folder fsync failed, and `freecad.staging_left`, a staging folder left behind (FR-065);
- `freecad.addon_digest_mismatch`, `freecad.addon_fetch_failed` and `freecad.addon_extract_refused` (FR-020, FR-021);
- `freecad.lock_abi_mismatch`, naming the lock's ABI and FreeCAD's (FR-046);
- `freecad.job_result_invalid` (FR-029, FR-068);
- `freecad.module_missing` (FR-037).

Host diagnostics such as timeouts stay spec 010's `provider.*` codes.
