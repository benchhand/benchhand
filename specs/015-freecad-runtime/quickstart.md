<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating the FreeCAD runtime

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md)

These runs prove each block once it lands. The test files are named in the plan's structure. The shapes are in [data-model.md](data-model.md).

## Prerequisites

- `uv sync --all-packages` in a checkout of the branch.
- No FreeCAD is needed, except for the last run.

## 1. The list and the contracts (F1)

```sh
just contracts-check
uv run pytest -q tests/test_freecad_contracts.py packages/benchhand-core/tests/freecad/test_freecad_versions.py
```

Expected: the three env schemas compile and their examples validate. The shipped list loads, holds 1.1.4 as `candidate` until F7's promotion makes it `supported` (FR-054), offers it on each platform it lists once supported, and refuses a list with a platform twice.

## 2. The lookup (F2, User Story 1)

```sh
uv run pytest -q packages/benchhand-core/tests/freecad/test_freecad_lookup.py
```

Expected, on fixture machines with stand-in executables:

- an absent FreeCAD gives the fix `benchhand setup`, within 2 s, with no provider started and no network used (SC-002);
- with a supported managed install and an unsupported FreeCAD on PATH, the lookup selects the managed one;
- an unusable or unsupported `FREECADCMD` is refused by name, with no fallback;
- an unlisted version is refused without `--allow-unsupported`, and gives UNKNOWN with it;
- a managed install in a folder others can write is still used: no ownership or folder check runs (FR-012 is removed, ADR-0026).

Then spec 010's swap test runs against the real locator:

```sh
uv run pytest -q packages/benchhand-core/tests/api/test_provider_environments.py -k freecad
```

## 3. The download step (F3, User Story 3)

```sh
uv run pytest -q packages/benchhand-core/tests/freecad/test_freecad_install.py
```

Expected: the eleven producer tests of `bhn-unr7` pass against a local transport, from `test_select_platform_version` to `test_interrupted_publish_keeps_install`, and so do the analyze tests for each managed format and for publication (plan, F3). Then spec 009's swap runs the real step: `uv run pytest -q packages/benchhand/tests/test_setup_freecad_download.py`.

## 4. The environment build (F4, User Story 4)

```sh
uv run pytest -q packages/benchhand-core/tests/freecad/test_freecad_environment.py
```

Expected, with two addon commit archives on a local fixture server and a lock:

- the environment holds both addons at their commits and the locked packages;
- an archive served with other bytes fails the build with `freecad.addon_digest_mismatch`, and the provider's hooks give UNKNOWN;
- an archive with a member that escapes staging, or one the extraction filter refuses (009 FR-068), is refused with `freecad.addon_extract_refused`, and nothing is written outside staging;
- a lock with only wheels for another ABI is refused with `freecad.lock_abi_mismatch`, and a lock that mixes a universal wheel builds (FR-061);
- a lock with one byte changed is refused before any install;
- a fixture FreeCAD install and user folder are byte for byte unchanged after every build (SC-005).

## 5. The provider and the runner (F5, User Story 2)

```sh
uv run pytest -q providers/freecad/tests
uv run benchhand-provider conformance -- <the provider's command with a stand-in freecadcmd>
```

Expected: the provider answers its next request after a lingering job is reaped (`test_provider_answers_after_a_lingering_job_is_reaped`), with the runner's tests run through a test manifest's test-only `cad-app` hook (FR-056). The runtime report reaches the provenance stamp once `bhn-mol-psm3.12` lands (`test_runtime_report_reaches_the_stamp`). The five ported runner cases pass. Over 3 jobs in a row on one provider, zero processes of a job's group are left 5 s after each hook returns, and the provider answers a further request on the same lease after the third cleanup (SC-003; amended 2026-12-20, `bhn-4ryy0`). Every kit case passes or doesn't apply.

## 6. The probe (F6, User Story 5)

```sh
benchhand freecad probe
```

Run it with a stand-in FreeCAD that imports every module, then one that fails an import. Expected: verdict `supported` with exit 0, then `unsupported` naming the module with exit 1. With no FreeCAD, the command exits 2 and prints the lookup's refusal, with the fix `benchhand setup`. An unlisted FreeCAD under `--allow-unsupported` gives `unknown` (FR-057). A copy of a project's record, sealed output, releases and flow state are byte for byte unchanged.

## 7. The compatibility suite (F7, User Story 6), with a real FreeCAD

```sh
uv run pytest -q tests/freecad_compat --freecad-version 1.1.4
```

This run downloads FreeCAD, so it runs in its own workflow: on the merge queue when a listed path changes, on each candidate tag in full, and nightly (FR-055). Expected: the base cases pass on each platform runner, and the gate refuses a `supported` entry that has no passing record for its full key on every listed platform: the archive's sha256, the CI digest, the lock's sha256 and the suite revision (SC-007).
