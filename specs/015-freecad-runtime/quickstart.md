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

Expected: the three env schemas compile and their examples validate. The shipped list loads, offers 1.1.4 on each platform it lists, and refuses a list with a platform twice.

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

Expected: the eleven producer tests of `bhn-unr7` pass against a local transport, from `test_select_platform_version` to `test_interrupted_publish_keeps_install`. Then spec 009's swap runs the real step: `uv run pytest -q packages/benchhand/tests/test_setup_freecad_download.py`.

## 4. The environment build (F4, User Story 4)

```sh
uv run pytest -q packages/benchhand-core/tests/freecad/test_freecad_environment.py
```

Expected, with two addon commit archives on a local fixture server and a lock:

- the environment holds both addons at their commits and the locked packages;
- an archive served with other bytes fails the build with `freecad.addon_digest_mismatch`, and the provider's hooks give UNKNOWN;
- an archive with a member that escapes staging, or one the extraction filter refuses (009 FR-068), is refused with `freecad.addon_extract_refused`, and nothing is written outside staging;
- a lock whose wheels are for another ABI is refused with `freecad.lock_abi_mismatch`;
- a lock with one byte changed is refused before any install;
- a fixture FreeCAD install and user folder are byte for byte unchanged after every build (SC-005).

## 5. The provider and the runner (F5, User Story 2)

```sh
uv run pytest -q providers/freecad/tests
uv run benchhand-provider conformance -- <the provider's command with a stand-in freecadcmd>
```

Expected: the provider answers its next request after a lingering job is reaped (`test_provider_answers_after_a_lingering_job_is_reaped`). The runtime report reaches the provenance stamp once spec 010's and spec 011's minors land (`test_runtime_report_reaches_the_stamp`). The five ported runner cases pass, with zero processes of a job's group left 5 s after its hook returns over 20 runs (SC-003), and every kit case passes or doesn't apply.

## 6. The probe (F6, User Story 5)

```sh
benchhand freecad probe
```

Run it with a stand-in FreeCAD that imports every module, then one that fails an import. Expected: verdict `supported` with exit 0, then `unsupported` naming the module with a non-zero exit. With no FreeCAD, the command exits 2 and prints the lookup's refusal, with the fix `benchhand setup`. A copy of a project's record, sealed output and flow state are byte for byte unchanged.

## 7. The compatibility suite (F7, User Story 6), with a real FreeCAD

```sh
uv run pytest -q tests/freecad_compat --freecad-version 1.1.4
```

This run downloads FreeCAD, so it runs in its own workflow, not on a PR without a list change. Expected: the base cases pass on each platform runner, and the PR check refuses a list in which a `supported` entry has no passing run for its sha256 (SC-007).
