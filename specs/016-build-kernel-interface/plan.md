<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Build kernel interface

**Branch**: `specs/016-build-kernel-interface` | **Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/016-build-kernel-interface/spec.md`, owner's list item 29. The owner signed off the clarified spec on 2026-12-03 (Inbox `msg_01M8XMKGT1F84FWFT5JFB54T6D`).

## Summary

The plan gives the `kernel` provider kind real hook contracts, two built-in kernel providers, the `model.*` tools over them and the part SDK. It builds them in this order:

1. **K1, the contracts.** The kernel hook params and results, the tool inputs and descriptors, the version-diff result, the part build record, the kernel settings table and the internal child-job contracts. This is what other specs block on, so it lands first and alone.
2. **K2, the part SDK** (`benchhand-sdk`). It needs no host and no provider, so it runs in parallel with K3.
3. **K3, the kernel provider package**: header parsing, the worker pool, quiet OCCT logs and the stdout capture.
4. **K4, the build**, in two halves. K4a is the `kernel/build` hook in the provider, with its `parts` and `assemble` stages. K4b is `model.build` in the server: its build coordinator runs one child job per provider and one for the assembly, then writes the staged build.
5. **K5, export** (STL and the 3MF writer). **K6, inspect.** **K7, diff.** These three can run in parallel once K4a lands.
6. **K8, the standalone script** (FR-050), and the closing end-to-end build.

Every block is Phase 4. Until K4b passes its end-to-end test, the `model.*` tools ship behind the flag `kernel-tools`, which is off by default.

## Technical Context

**Language/Version**: Python 3.12 and later for the host and core (`pyproject.toml:6`, ruff `py312`). Each kernel provider runs the Python that its lock names, CPython 3.12 for both at first: CadQuery on OCP 7.9, and build123d on OCP 8.0 (plan §6; ADR-0013). TypeSpec 1.18.0 for the contracts.

**Primary Dependencies**:

- Host side: `benchhand-core`, with spec 010's `benchhand_core.providers`, spec 004's job service, spec 003's storage, spec 006's resolver, spec 007's completeness rule, spec 005's parameter specs and spec 011's chain. Nothing new.
- Provider side: `benchhand-provider` (spec 010's runtime package) and `benchhand-contracts`. The kernel itself comes from each provider's lock, never from the workspace environment (research R1).
- Kernel pins: `cadquery` for one provider; `build123d`, `bd_warehouse==0.4.0` and `bd_materials==0.2.6` for the other (CAD D-10; bead `bhn-s63`).
- The 3MF writer uses the standard library only: `zipfile` and `xml` (research R6). The test suite reads the result back with `trimesh`, which the prototype already uses, and with `lib3mf` in strict mode where a wheel exists.
- One digest helper: `benchhand_core.record.evidence.fingerprints.digest`. The part key uses it (research R4). No second canonical-JSON hasher is written.

**Storage**: none of its own. `model.build` writes the staged build into spec 003's `.benchhand/staging/<job-id>/`, with `build.json` last (FR-014). A provider writes only under the request's `outDir` (FR-055).

**Testing** (`docs/testing.md`):

- Unit tests: `packages/benchhand-core/tests/kernel/` for the host side (part key, build coordinator, tree message, staging write, limits), and `providers/kernel/tests/unit/` for the parts that need no kernel (header parser, 3MF writer, mesh checks, STEP header fixer, the diff budget logic).
- Contract tests in `tests/`, for the new contracts' examples.
- API tests in `packages/benchhand-core/tests/api/test_model_tools.py`. They drive the tools through spec 011's chain and spec 010's host against a fake kernel provider, with no real kernel.
- Kernel tests, which need a real kernel, are the provider's own tests (`docs/testing.md`, Rules). They live in `providers/kernel/tests/kernel/` and `packages/benchhand-sdk/tests/`, and run in each kernel's environment as their own CI job (`just kernel-test cadquery|build123d`).
- End to end: `tests/e2e/test_lamp_arm_build.py`, the public lamp-arm example built and exported through MCP.
- The prototype oracles are ported as named cases; see [Prototype oracles](#prototype-oracles).

**Target Platform**: macOS and Linux natively, Windows through the container (spec 010, FR-069).

**Project Type**: one provider package in the uv workspace, a library package (the SDK) published to PyPI, host-side modules in `benchhand-core`, and new contracts.

**Performance Goals** (estimates; bead `bhn-3muc.1` re-measures them):

- A cold build of one small part takes under about 5 s beyond the kernel import. No measurement backs this estimate yet.
- An unchanged rebuild is served from stored records, with zero kernel calls (SC-003).
- A diff of two lamp-arm versions finishes inside `kernel.diff_time_budget_s`, default 30 s.

**Constraints**:

- ruff at zero, with `C901` at 10, and `just typecheck` clean;
- no host or core module imports a kernel (spec 010 FR-040, and its import test);
- limits come from the registry, marked `STUB(bhn-ektj)` until an entry exists (ADR-0024);
- no new dependency in `benchhand-core`.

**Scale/Scope**: 63 FRs, 7 stories, 8 tools. The largest fixture is lamp-arm, with 19 STEP files.

## Constitution Check (before design)

*Gate: must pass before Phase 0 research. Rechecked after Phase 1 design, below. Constitution v1.0.0.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | Each `model.*` tool is a spec 011 descriptor, which spec 014 registers. `sdk://describe` is an enhancement over the baseline tool `sdk.describe` (FR-049). No step needs more than tool calls with text results. |
| II. Contracts have one source | Pass | Every new shape is TypeSpec under `contracts/` (K1). This spec has no `contracts/` folder of its own. The generated pydantic models are the only Python form. |
| III. Every integration is a provider | Pass | The kernels run only in `kernel-cadquery` and `kernel-build123d`. The core imports no kernel (FR-040 of spec 010, and its import test). |
| IV. Flow is data, gates guide | Pass | `model.build` runs at any stage (FR-015). The kernel tools hold no stage rule and give no verdict over the record. `model.check` moves to list item 31 (clarify Q1). |
| V. Results are honest | Pass | A missing hook gives UNKNOWN (FR-004). An abstaining agreement is UNKNOWN (FR-024). A diff past its budget labels each unreached part `approximate` or `unknown` (FR-040). Kernel warnings are diagnosis text only (FR-046). |
| VI. Record is the truth | Pass | A provider writes only under its `outDir` (FR-055). The staged build is derived state, and spec 003's seal takes it. |
| VII. STEP AP242 | Pass | Every build writes STEP AP242 with a fixed header (FR-019, FR-022), and a product file and a scene file (FR-021). |
| VIII. Rewrite to the prototype's behaviour | Pass | No prototype code is copied. The prototype's tests are ported as named cases, and `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | Kernel tests run the real kernels in their own environments. API tests use a fake provider over the real host. All fixtures are synthetic or lamp-arm. |
| X. Public by default | Pass | New files carry SPDX headers, and logs carry no home paths (spec 010 FR-073). The `benchhand-sdk` licence is MPL-2.0 (the owner's licence decision, 2026-12-03; spec FR-054, A-13). The provider code ships as `benchhand-kernel`, also MPL-2.0 and published to PyPI at every release (owner decision D1, 2026-12-03; spec FR-063). |
| Constraints | Pass, with one flag | The kernel tools sit behind the flag `kernel-tools` until K4b's end-to-end test passes. The flag's owner is this spec, and its removal date is the Phase 4 review gate. |

No principle fails.

## Project Structure

### Documentation (this feature)

```text
specs/016-build-kernel-interface/
├── spec.md
├── plan.md              # this file
├── research.md          # Phase 0
├── data-model.md        # Phase 1
├── quickstart.md        # Phase 1
└── checklists/requirements.md
```

No `contracts/` folder here: `contracts/` at the root is the only source of shapes (ADR-0017).

### Source code (repository root)

```text
contracts/
├── provider/protocol.tsp             # changed: kernel hook params and results (K1)
├── model/
│   ├── build.tsp                     # new: model.build input, payload, descriptor
│   ├── export.tsp                    # new: model.export
│   ├── inspect.tsp                   # new: model.measure, section, mass_props, interference, inspect
│   └── diff.tsp                      # new: model.diff and VersionDiffResult, the contract list item 30 reuses
├── sdk/describe.tsp                  # new: sdk.describe, the baseline tool of sdk://describe
├── record/part-build.tsp             # new: the per-part build record in a staged build
├── kernel/settings.tsp               # new: KernelSettings, the limits' table
└── kernel/build-jobs.tsp             # new: the internal child-job inputs, result and descriptors (FR-060)

providers/kernel/                     # one distribution, benchhand-kernel; a uv workspace member (research R1)
├── pyproject.toml                    # no kernel dependency; each environment's lock adds the kernel
├── manifests/kernel-cadquery.toml, kernel-build123d.toml
├── locks/                            # one hash-pinned lock per provider, generated in CI
├── src/benchhand_kernel/
│   ├── provider.py                   # hook registration on benchhand-provider
│   ├── header.py                     # the model.py inline script header (FR-008)
│   ├── pool.py                       # the per-part worker pool (FR-018)
│   ├── quiet.py                      # OCCT printers to $/log (FR-012)
│   ├── capture.py                    # part stdout and stderr, the report hook (FR-013)
│   ├── build.py, readback.py, manufacture.py, fonts.py
│   ├── assemble.py                   # the assemble stage: product and scene files from verified geometry (FR-058)
│   ├── step.py                       # AP242 write, fixed header, data-section sha256
│   ├── glb.py                        # per-face GLB and the edge layer
│   ├── threemf.py, stl.py, mesh.py   # kernel-free: the 3MF writer and the mesh checks
│   ├── inspect.py, diff.py
│   └── adapters/cadquery.py, build123d.py
└── tests/unit/, tests/kernel/

packages/benchhand-sdk/src/benchhand_sdk/
├── safe.py, guards.py, warnings.py, fillets.py, holes.py, components.py, fonts.py, report.py
├── threads.py                        # build123d only (FR-048)
└── describe.py                       # the signature listing (FR-049)

packages/benchhand-core/src/benchhand_core/kernel/
├── tools.py                          # the model.* and sdk.describe handlers
├── build.py                          # model.build: budget, completeness, part keys, dispatch
├── coordinator.py                    # the parent build: one child job per provider, then the assembly, then staging (FR-057)
├── jobs.py                           # the three own-tool job kinds and the child start checks (FR-060, FR-061)
├── keys.py                           # the part key, on fingerprints.digest
├── trees.py                          # the product and scene tree message, from spec 006's resolver
├── staging.py                        # the writer half of the staged build, on spec 003's storage
├── limits.py                         # kernel.* entries, STUB(bhn-ektj) until the registry entry lands
└── diff.py                           # the STEP-sha256 fast path; the rest goes to the provider
```

**Structure decision**: the provider code is one distribution, `benchhand-kernel`, under `providers/kernel/`, as a uv workspace member. That follows the lead ruling of 2026-12-03 for spec 015, which adds `providers/*` to the workspace members. Two manifests make two providers from it, `kernel-cadquery` and `kernel-build123d` (FR-006). It ships as the PyPI package `benchhand-kernel`, MPL-2.0, published at every release (owner decision D1, 2026-12-03; FR-063).

## Contracts (TypeSpec under `contracts/`)

Each new contract starts provisional at `0.1.0` (`docs/contract/versioning.md`). The fields are in [data-model.md](data-model.md). Each file takes one bump for this spec's delta.

| File | Change | Kind | Owner |
| --- | --- | --- | --- |
| `contracts/provider/protocol.tsp` | `KernelBuildParams`, `KernelBuildResult`, `KernelExportParams`, `KernelExportResult`, `KernelInspectParams` and `KernelInspectResult` replace the hook-base placeholders. `KernelBuildPart` and `KernelBuildPartResult` gain their fields. The build params and result are a union on `stage`, `parts` or `assemble`, and the assemble stage adds `PartGeometry` and `ExportTree` (FR-058). The inspect params carry an operation union, which includes `diff`. | minor, the next free minor at merge (`1.3.0` if no other lands first). Narrowing an open `input` is allowed before the first release, and no provider implements the kernel hooks yet (spec 010 plan, its own 1.2.0 note). | spec 016 (spec 010 FR-063 leaves them here) |
| `contracts/model/build.tsp` | New `Model.Build`: `BuildInput`, `BuildPayload` and the `model.build` descriptor. | new, 0.1.0 provisional | spec 016 |
| `contracts/model/export.tsp` | New `Model.Export`: `ExportInput`, `ExportPayload` and the descriptor. | new, 0.1.0 provisional | spec 016 |
| `contracts/model/inspect.tsp` | New `Model.Inspect`: one input model per tool, with five descriptors, and a shared `InspectPayload`. | new, 0.1.0 provisional | spec 016 |
| `contracts/model/diff.tsp` | New `Model.Diff`: `DiffInput`, the descriptor, and `VersionDiffResult`, the tool payload, which the host builds from the `diff` operation's rows and its fast-path rows (FR-042). | new, 0.1.0 provisional | spec 016 |
| `contracts/sdk/describe.tsp` | New `Sdk.Describe`: `DescribeInput`, `SdkDescription` and the `sdk.describe` descriptor. | new, 0.1.0 provisional | spec 016 |
| `contracts/record/part-build.tsp` | New `Records.PartBuild`: `PartBuildRecord`, written per part into the staged build and listed in `build.json`'s `outputs`. | new, 0.1.0 provisional | spec 016 |
| `contracts/kernel/settings.tsp` | New `Kernel.Settings`: `KernelSettings` with `build_workers`, `diff_time_budget_s` and `diff_reply_headroom_s`. | new, 0.1.0 provisional | spec 016 |
| `contracts/kernel/build-jobs.tsp` | New `Kernel.BuildJobs`: `PartsJobInput`, `AssembleJobInput` and `BuildJobResult`, each naming the protocol's kernel build models by reference, and the internal descriptors `kernel.build_parts` and `kernel.build_assemble`, which no surface lists (FR-060; research R18). It doesn't exist on `main`, and no open PR touches it. Its contract task gets its own independent review on GPT-6.2-sol. | new, 0.1.0 provisional | spec 016 |
| `contracts/config/benchhand.tsp` | An optional `kernel: Kernel.Settings.KernelSettings` table. | a separate minor after spec 009's `bhn-9ljy` bump lands, taking the next minor at that time | spec 009 (009 FR-062; requested here, made in spec 009's contract task) |
| `contracts/jobs/job.tsp` | Three members added to `OwnToolJobKind`: `model/build`, `kernel/build_parts` and `kernel/build_assemble` (FR-061; analyze, security review S7). | additive minor | spec 004 (requested here; K1 makes it) |

**Not changed**: `contracts/record/staged-build.tsp` and `bundle-manifest.tsp` (spec 003). The part build records are ordinary outputs of the staged build, so `build.json` needs no new field (research R3). `contracts/record/assembly.tsp` and `part.tsp` (specs 005 and 006): the tree message refers to their `role`, `context_group` and `purchased_class` as they are (spec 006 plan, M6).

**Generated**, never written: the pydantic models, the TypeScript types, the reference docs and each tool's bundled schemas.

`docs/contract/versioning.md` gains the eight new provisional entries. No breaking change.

## Build order and phases

Each block becomes one feature bead at the tasks step, with its tasks under it. A block that needs another spec's work blocks on that spec's contract bead only. Where code stands in for that work, it has a stub swap bead (beads ledger rule). All blocks are Phase 4.

| Block | Waits on | Stub until then, and its swap point |
| --- | --- | --- |
| **K1. Contracts** (first deliverable) | nothing | none |
| **K2. Part SDK** | K1 (the `sdk.describe` payload only) | none |
| **K3. Kernel provider package** | K1; spec 010's runtime package and conformance kit | none. The block waits on spec 010's runtime feature. |
| **K4a. The `kernel/build` hook** | K2, K3 | none |
| **K4b. `model.build` in the server** | K1 and K4a, and six other specs (list below the table) | The `kernel.*` limits are constants marked `STUB(bhn-ektj)`. **Swap**: spec 009's swap task registers them once the separate minor of `contracts/config/benchhand.tsp` lands, taken after spec 009's `bhn-9ljy` bump, at the next minor at that time. The environment key comes from a stand-in marked `STUB(bhn-cy83)` that gives no key, so nothing is reused (research R4). **Swap**: K4b's swap task calls spec 010's preflight accessor once it lands on `bhn-cy83`, and turns on the reuse tests marked below. |
| **K5. Export** | K4a; K4b for the tool | none |
| **K6. Inspect** | K4a; K4b for the tools | none |
| **K7. Diff** | K6 (the inspect hook); spec 003's version snapshots | none |
| **K8. Standalone script** | K2; list item 42 for the PyPI publish | SC-009 installs a locally built wheel of the same version (spec A-11), and the rc.9 gate repeats it with the candidate's prerelease wheel. **Swap**: the test switches to the index once list item 42 publishes. Nothing publishes to PyPI before Phase 7 (`release-candidate.yml`), so the swap, `bhn-w137b`, moved to spec 42's epic `bhn-x4uy` at phase 7 (analyze, lead decision 2026-12-18). |
| **Closing** | K4b to K8, K4b's `bhn-cy83` swap, and the analyze swaps: the real-host uv launch (spec 010 `bhn-5lyd`), the `PARAMS` comparison on spec 005's service (`bhn-t069`), the failed-build envelope (needs-011) and full kernel conformance | The flag `kernel-tools` is removed once the end-to-end test passes. SC-003 needs reuse, so the closing test waits on that swap. The review gate runs the candidate's wheels against a copy of `benchhand-test-project` (task review T3). |

K4b waits on these other specs:

- spec 010's host and `ProviderRequestWork`, the preflight environment-key accessor and the dispatch seam for the remaining deadline (both `bhn-cy83`, behind its stub);
- spec 004's `JobWork` (B8);
- spec 003's staged builds (B6);
- spec 006's resolver (B2, `bhn-trjk`);
- spec 007's `completeness.py` (B5);
- spec 005's `parameters.py`;
- spec 009's registry entry (`bhn-ektj`), behind the stub.

What each block holds:

- **K1**:
  - the ten contract rows above;
  - the catalogue's `model-*` and `part-sdk` tool rows, filled with their inputs and outputs;
  - the capability owner fields, changed to `providers/kernel`;
  - `sdk.describe` as `part-sdk`'s baseline tool;
  - `docs/contract/kernel.md`.
- **K2** (FR-043 to FR-049, FR-054):
  - `safe.py`, with the volume bounds and the slack (FR-044);
  - the opt-in guards of `bhn-0ml` and `bhn-96l` (FR-045);
  - the kernel warnings of `bhn-a7y` (FR-046);
  - the fillet rule (FR-047), the hole helper, components and fonts;
  - the report hook, FR-013's SDK half;
  - the build123d thread helper with its always-on guard and its checked inputs (FR-048);
  - `describe.py` (FR-049);
  - the MPL-2.0 licence and the PyPI metadata (FR-054).
- **K3** (FR-006 to FR-013, FR-063, and from analyze FR-066 to FR-068):
  - the distribution `benchhand-kernel`, two manifests and two locks, with the MPL-2.0 licence and the PyPI metadata (FR-063);
  - the inline header parser (FR-008) and the kernel adapters;
  - the worker pool, with results in request order (FR-018);
  - the worker's working directory is `outDir` (FR-011, FR-056); the write guard and its test are superseded by ADR-0026;
  - quiet OCCT logs, beads `bhn-bjed` and `bhn-8ru` (FR-012);
  - the stdout and stderr capture, bead `bhn-i7m` (FR-013);
  - the pins, bead `bhn-s63`, and the bd_warehouse row audit (FR-009);
  - the conformance kit in CI (FR-007): a registration smoke case per manifest in K3, run by the kit's per-manifest runner with explicit inputs inside each pinned environment, and the full typed build, export and inspect cases once K5 to K7 land, before the flag goes (task review T7);
  - the per-part scratch folder, the worker reset and the drained output (FR-066), the server-wide worker bound (FR-067) and each worker's own process group (FR-068);
  - the `just kernel-env` and `just kernel-test` recipes, and the CI job that runs the kernel suites.
- **K4a** (FR-002 to FR-005, FR-019, FR-021 to FR-027, FR-058's provider half, and from analyze FR-070 and FR-073):
  - STEP AP242, with the fixed header and the data-section sha256;
  - the per-face GLB and its edge layer;
  - the `assemble` stage: the product and scene files from the tree message and the verified geometry of every leaf, whichever kernel built the part or whether it was reused, bead `bhn-cpd` (research R17);
  - the GLB-to-STEP agreement, and the solid and validity read-back;
  - the manufacturing state, fonts and the error location.
- **K4b** (FR-014 to FR-020, FR-028, FR-029, FR-051 to FR-053, FR-055, FR-057, FR-058's host half, FR-059 to FR-062, and from analyze FR-064, FR-065's host half, FR-069, FR-071 and FR-072):
  - the descriptor;
  - the budget and completeness checks before dispatch;
  - the part key on spec 010's environment key behind `STUB(bhn-cy83)`, the one eligibility rule for both caches, and reuse (research R4);
  - the tree message and the assembly key (research R17);
  - the build coordinator: every build as a parent job, a call that waits on it, one child job per provider, then the assembly job, the aggregated progress, cancel-all and the all-or-nothing staging write (research R16);
  - the three own-tool job kinds, the child start checks of FR-061, the wait-or-pending choice before launch, each child through the chain with its private descriptor, server ownership, the recovery action and the fail-fast slot rule (FR-016, FR-060 to FR-062; research R16, R18);
  - the slot minimum in `docs/contract/kernel.md` (FR-062);
  - the `PARAMS` comparison and the limits.
- **K5** (FR-030 to FR-033): STL, the 3MF writer, the mesh checks and `model.export`.
- **K6** (FR-034 to FR-038): the five inspect operations, the STEP query, the strict Boolean report and the five tools.
- **K7** (FR-039 to FR-042): the fast path on the host, the budget in force from the host's remaining deadline less the headroom, the exact partition under it with each Boolean in a pool worker that is killed at the deadline (research R13), the labelled fallback, error rows and `model.diff`.
- **K8** (FR-050, SC-009): the standalone run of a build123d `model.py` with the pinned SDK, in a fresh environment.
- **Closing**: `tests/e2e/test_lamp_arm_build.py`, which builds, exports, inspects and diffs lamp-arm through MCP. Then the flag's removal, and the kernel section of `docs/phases/phase-4.md`.

**What lands first for other specs**: K1. Each of these specs blocks on K1's contract bead, never on its implementation:

- list item 30, fast edit loop: `VersionDiffResult` and the kernel build result;
- list item 31, checks: `KernelInspectResult` and `PartBuildRecord`'s read-back;
- list items 35 and 36, renders, drawings and release: `PartBuildRecord` and the export payload;
- list item 39, viewer: the per-face GLB's layout in `PartBuildRecord`;
- list items 33 and 34: K2's SDK, for the generators.

## Prototype oracles

Each case is ported as behaviour under the name given, never as code. Kernel cases run in the provider's own suites.

| Prototype test (`reference/skills/cad-model/tests/`) | Ported to | FR |
| --- | --- | --- |
| `test_runner_parallel.py`: `test_default_is_half_the_cpus_capped_by_parts_and_four`, `test_results_follow_request_order_not_completion_order`, `test_a_failing_part_fails_alone_with_the_serial_error`, `test_one_job_and_several_give_the_same_results_and_step_bytes`, `test_a_worker_that_dies_fails_only_the_parts_it_did_not_finish`, `test_killing_the_runners_group_takes_the_server_and_every_worker` | `providers/kernel/tests/kernel/test_pool.py`. The default case changes with the lead's ruling: 4, capped by the CPU count and the parts, in place of half the CPUs. | FR-018, FR-019 |
| `test_scriptenv.py`: `test_a_script_without_one_header_block_is_rejected`, `test_pins_and_dependency_names_come_from_the_header` | `providers/kernel/tests/unit/test_header.py` | FR-008 |
| `test_cad_model.py`: `test_explicit_kernel_must_match_every_part`, `test_ap242_header_and_product_names_read_back`, `test_an_invalid_made_part_blocks_the_version`, `test_the_hashed_manifest_holds_no_volatile_field`, `test_kernels_produce_identical_json`, `test_text_fixtures_build_identically_in_both_kernels`, `test_runner_refuses_text_without_font_path` | `providers/kernel/tests/kernel/test_build.py` | FR-008, FR-019, FR-022, FR-025, FR-027 |
| `test_cad_model.py`: `test_a_hook_needs_its_declaration_and_a_declaration_its_callable_hook`, `test_a_different_state_without_a_tolerance_is_refused_before_the_kernels`, `test_volume_drift_solid_count_and_an_invalid_state_block_the_version` | `providers/kernel/tests/kernel/test_manufacture.py` | FR-026 |
| `test_cad_model.py`: `test_only_the_changed_part_is_built_and_unchanged_outputs_are_stored_once`, `test_a_part_whose_stored_object_went_is_built_again`; `test_store.py`: `test_the_key_changes_with_every_build_input_and_never_with_output_paths`, `test_a_record_stands_in_only_for_a_successful_build_with_the_files_it_needs` | `packages/benchhand-core/tests/kernel/test_keys.py` and `tests/api/test_model_tools.py` | FR-020 |
| `test_cad_model.py`: `test_metrics_volumes_and_mass`, `test_check_measures_each_read_back_shape_once`, `test_check_reads_declarations_from_the_version_snapshot_not_hw` | `providers/kernel/tests/kernel/test_inspect.py` | FR-034, FR-037 |
| `test_cad_model.py`: `test_diff_reports_the_arm_extension`; `test_safe_edits.py`: `test_diff_splits_identical_parts_into_shared_only`, `test_diff_splits_overlapping_and_nested_parts`, `test_diff_reports_any_failure_as_an_error_row_and_keeps_going` | `providers/kernel/tests/kernel/test_diff.py` | FR-039, FR-041 |
| `test_threemf.py`: `test_entries_are_in_the_fixed_order_stored_and_dated_1980`, `test_two_writes_of_the_same_mesh_are_byte_identical`, `test_a_name_and_material_with_markup_are_escaped`, `test_a_colour_or_material_change_stales_the_3mf_artifact_of_that_part_and_a_finish_change_does_not`, `test_a_missing_triangle_is_a_crack`, `test_the_3mf_holds_the_triangles_the_stl_holds`, `test_every_xml_part_validates_against_the_3mf_consortium_schemas`; `test_cad_model.py`: `test_a_cracked_stl_fails_check` | `providers/kernel/tests/unit/test_threemf.py` and `test_mesh.py`, with the schemas under `fixtures/3mf-schema/` copied as test data | FR-029, FR-031 to FR-033 |
| `test_agreement.py`: `test_a_mesh_of_the_same_shape_agrees`, `test_a_cylinder_of_the_blocks_volume_does_not_agree`, `test_a_reference_mesh_beyond_its_budget_makes_the_verdict_unknown`; `test_agreement_reference.py`: `test_compare_agrees_on_the_reference` | `providers/kernel/tests/kernel/test_agreement.py` | FR-024 |
| `test_safe_edits.py`: the volume bound, slack, input, result and wrapper cases, such as `test_the_slack_has_a_floor_of_one_millionth_of_a_cubic_millimetre`, `test_a_cut_cannot_add_volume`, `test_the_first_bad_input_in_argument_order_is_the_one_reported`, `test_an_empty_result_is_refused_by_each_edit`, `test_the_modules_import_without_loading_a_kernel`, `test_a_workplane_gets_one_new_workplane_with_one_object_back` | `packages/benchhand-sdk/tests/test_safe.py` | FR-043, FR-044 |
| `test_fillets.py`: `test_successful_smaller_radius_is_returned_after_kernel_retry`, `test_exhausted_cosmetic_edge_is_logged_and_leaves_shape_unchanged`, `test_functional_edge_raises_last_kernel_failure`, `test_model_warning_is_carried_in_runner_part_result` | `packages/benchhand-sdk/tests/test_fillets.py` | FR-047, FR-046 |
| `test_occ_derived.py`: `test_volume_slack_is_relative_with_an_absolute_floor` | `packages/benchhand-sdk/tests/test_safe.py` | FR-044 |

New cases with no prototype oracle:

- the opt-in guards with the study's B1 and B2 control cases (SC-007; beads `bhn-0ml`, `bhn-96l`);
- the coplanar Boolean warning (bead `bhn-a7y`);
- the OCCT banner test, which writes a STEP file and finds no banner byte and no ANSI escape on stderr (SC-006);
- the stdout capture by part (IR-219);
- the GLB node mesh check (IR-158), and the product and scene trees (IR-227);
- the diff's status and verdict (IR-201), and a small valid intersection (IR-125);
- the standalone script (FR-050).

New cases from plan review round 1 (lead ruling, 2026-12-03):

- **The build coordinator** (FR-057; research R16), in `packages/benchhand-core/tests/kernel/test_coordinator.py`, against two fake kernel providers over spec 010's real host and spec 004's real job service:
  - `test_a_two_kernel_build_returns_one_handle_and_runs_one_request_per_provider_connection`: each fake provider counts the requests on its connection, and each count is 1;
  - `test_the_parent_progress_sums_the_parts_of_every_child_and_never_decreases`;
  - `test_cancelling_the_parent_cancels_every_active_child_and_stages_nothing`: both children are mid-request when the cancel arrives, and the staging folder holds no file afterwards;
  - `test_a_failing_child_cancels_the_other_and_stages_nothing`: the parent ends `failed`, and its payload lists each part as `built`, `failed`, `cancelled` or `not_run` with the model error first (FR-064);
  - `test_a_failed_child_after_a_sibling_completed_keeps_the_siblings_rows_and_stages_nothing` (FR-064);
  - `test_staging_is_written_only_after_the_last_child_finishes`;
  - `test_a_child_refused_for_the_job_limit_fails_the_parent_at_once`: with `jobs.max_running_jobs` at 2, a two-kernel build fails with `jobs.too_many_running`, cancels the child that started, never waits, and stages nothing. With 3 it succeeds;
  - `test_a_build_that_ends_inside_the_sync_window_returns_the_parent_jobs_finalised_result`: the payload carries the parent's `job_id`, the bytes equal `jobs.result`'s, and the staging folder is named by that id;
  - `test_a_child_result_that_fails_its_contract_fails_the_parent`, with `chain.job.output_invalid` on the child;
  - `test_jobs_result_on_a_child_id_returns_a_chain_finalised_envelope`: the envelope validates against `kernel.build_parts`'s output schema, carries its stamp, and its payload is `BuildJobResult`;
  - `test_the_parents_journaled_arguments_equal_the_model_build_call`: no journaled argument of the parent or a child holds anything the call didn't send (FR-061);
  - `test_the_wait_or_pending_choice_is_made_before_the_parent_starts`: an estimate over 30 s returns `pending` with no wait, and one under it waits and returns the finalised bytes unchanged;
  - `test_jobs_start_refuses_every_build_kind_as_an_own_tool_kind`: `model/build`, `kernel/build_parts` and `kernel/build_assemble` are refused with `jobs.kind_requires_own_tool`, and no journal row is written;
  - `test_a_child_start_with_a_wrong_parent_stage_or_provider_is_refused_before_journaling`: a parent that isn't running or isn't this server's, a parts input on the assemble kind, and an unapproved provider each give `kernel.build_job_mismatch` or `jobs.provider_not_approved`, with no row (FR-061);
  - `test_the_internal_descriptors_are_listed_and_dispatched_on_no_surface`: `view(surface)` for `mcp`, `debug` and `cli` holds neither, and a call naming either on each surface gets `chain.dispatch.unknown_tool` (FR-060);
  - `test_a_child_payload_names_artifacts_by_role_and_digest_not_by_path`: a provider reply whose path differs from the verified artifact stages the verified copy only (FR-060, FR-069);
  - `test_cancel_before_publication_leaves_no_build_json_and_after_it_the_build_stands`, `test_death_just_before_and_just_after_publication`, and `test_a_disk_error_in_the_staging_write_fails_the_parent_and_leaves_no_build_json` (FR-071);
  - `test_a_restart_mid_build_answers_interrupted_removes_staging_and_names_the_model_build_rerun`: the parent and both children answer `interrupted`, the next service start removes the folder, and each next action is the original `model.build` call;
  - `test_a_second_server_leaves_a_running_build_and_its_folder_alone`.
- **The assembly request** (FR-058; research R17):
  - `providers/kernel/tests/kernel/test_assemble.py::test_a_tree_of_parts_from_both_kernels_assembles_on_one_provider`: one CadQuery part and one build123d part in one synthetic assembly, with the trees compared against spec 006's expected groups;
  - `test_assemble.py::test_a_geometry_file_whose_sha256_differs_fails_the_request`;
  - `tests/api/test_model_tools.py::test_a_mixed_kernel_build_stages_one_product_and_one_scene_file`;
  - `test_model_tools.py::test_a_warm_build_assembles_reused_parts_without_a_parts_request`: every part is reused and one placement changes, so only the assembly request is sent, and its product file matches a cold build's byte for byte (SC-010);
  - `test_model_tools.py::test_an_unchanged_build_sends_no_request` (SC-003);
  - `test_keys.py::test_an_assembler_whose_code_the_key_does_not_cover_never_reuses_an_assembly`: every leaf's geometry is unchanged, the assembling provider's code is installed from a directory, and the assembly request is sent, with `kernel.reuse_unkeyed`;
  - `test_keys.py::test_a_changed_assembler_wheel_misses_the_stored_assembly`.

  The warm-build, unchanged-build and changed-assembler tests need an environment key, so each runs against a fake of spec 010's preflight accessor. While the real accessor is behind `STUB(bhn-cy83)`, `test_keys.py::test_the_stub_gives_no_key_and_nothing_is_reused` holds. K4b's swap task deletes that test.
- **The reuse rule** (FR-059; research R4), in `packages/benchhand-core/tests/kernel/test_keys.py`:
  - `test_the_key_takes_the_environment_key_and_is_known_before_the_provider_starts`: the host computes it with no provider process running;
  - `test_a_changed_initialize_digest_alone_leaves_the_key_unchanged`;
  - `test_a_provider_whose_code_has_no_wheel_hash_never_reuses`, which reports `kernel.reuse_unkeyed`;
  - `test_an_absent_digest_is_never_a_match`;
  - `test_keys_py_holds_no_copy_of_the_environment_key_rule`: `keys.py` takes the key from spec 010's accessor and hashes no distribution itself.
- **The slow Boolean in a diff** (FR-040; research R13):
  - `providers/kernel/tests/unit/test_diff_budget.py::test_a_running_operation_is_killed_at_the_deadline_and_completed_rows_are_kept`: a fake exact operation for one part blocks past a 1 s budget, while two others return. The blocked worker is killed, its row is `unknown` with the reason `budget`, the two rows are kept, and the reply comes within the budget plus one second;
  - `providers/kernel/tests/kernel/test_diff.py::test_one_slow_part_is_unknown_and_the_others_are_exact`: one synthetic part with a high face count under a 1 s budget, and a queue of unreached parts in a second case;
  - `test_model_tools.py::test_a_provider_that_dies_in_a_diff_leaves_the_fast_path_rows_and_unknown_rows`;
  - `test_model_tools.py::test_a_lowered_inspect_deadline_caps_the_diff_budget_and_keeps_completed_rows`: a project `benchhand.toml` lowers the `kernel/inspect` deadline to 4 s, below the 30 s diff budget, and one fake part blocks. The request carries `budget_s` of at most 4 s less the headroom, the blocked part is `unknown` with the reason `budget`, the completed exact rows are kept, and the reply arrives before the deadline, with no `provider-timeout`;
  - `test_model_tools.py::test_a_deadline_already_below_the_headroom_sends_no_diff_request`.

**Not ported**: `test_holes.py` and `test_check_recipe.py`, which test the prototype's form check and read-back recipe. They belong to list item 31 (clarify Q1). `test_output_budget.py` tests the prototype's summary output, which spec 008 owns. `test_store.py`'s garbage collection cases belong to spec 003.

## Existing beads

Each bead is enrolled under its block's feature at the tasks step with `bd update <id> --parent <feature> --spec-id 016-build-kernel-interface`. None is reparented now.

| Bead | Block | FR | Single task? |
| --- | --- | --- | --- |
| `bhn-0ml`, safe_cut guard | K2 | FR-045 | Yes |
| `bhn-96l`, safe_fuse guard | K2 | FR-045 | Yes |
| `bhn-a7y`, Boolean warnings | K2 | FR-046 | Yes |
| `bhn-s63`, pin bd_materials | K3 | FR-009 | Yes |
| `bhn-bjed`, quiet OCCT logs | K3 | FR-012 | Yes |
| `bhn-8ru`, IR-203 | K3 | FR-012 | No task. It is a duplicate of `bhn-bjed`, which closes it once `bhn-wav` lands (lead triage, 2026-12-02). |
| `bhn-i7m`, model print output | K3 (capture) and K2 (report hook) | FR-013 | Yes, as one task in K3 that adds the hook to the SDK too |
| `bhn-cpd`, product export apart from the check scene | K4a | FR-021 | Yes |
| `bhn-hdy4`, parametric output decision | K8 | FR-050, FR-054 | No task. It is a decision bead; K8 cites it. |

## Cross-spec interfaces

| # | Spec | What this spec needs | How it is met |
| --- | --- | --- | --- |
| X1 | spec 010 | The runtime package, the conformance kit, the host, `ProviderRequestWork`, the verified copies (010 FR-015) | K3 and K4b block on spec 010's runtime and host features. |
| X2 | spec 004 | `JobWork` (B8) and the job handle | K4b. |
| X3 | spec 003 | Staged builds (B6), the seal and the version snapshots | K4b writes the staged build through spec 003's storage. K7 reads sealed versions. The handover was confirmed by the clarify answer to Q4 (cross-epic note on `bhn-zmoz`). |
| X4 | spec 006 | The resolver's roles, groups and tree paths (B2, `bhn-trjk`); the record budget (FR-055) | K4b builds the tree message from them (spec 006 plan M6). |
| X5 | spec 007 | `completeness.py` (B5) | K4b calls it before dispatch (007 FR-018). |
| X6 | spec 005 | `parameters.py` (FR-068) | K4b compares `PARAMS` defaults (FR-028). |
| X7 | spec 009 | The `kernel` table in `config/benchhand.tsp` and the registry entries | Contract row above; `STUB(bhn-ektj)` until it lands. |
| X8 | spec 011 | The descriptor, the chain and the provenance stamp | K1 declares the descriptors; K4b runs through the chain. |
| X9 | spec 014 | Registration and the `sdk://describe` resource | Nothing to wait on. Spec 014 registers from the registry. |
| X10 | spec 015 | The STEP file is the only boundary (015 A-3, X6). Analyze: the mixed-kernel AP242 fixture of FR-073, with its expected hierarchy, names and placements (critique C8) | This spec ships the fixture and waits on nothing. Spec 015's compatibility suite owns its FreeCAD read-back (015 FR-045), added by the first FreeCAD hook that reads a kernel STEP. The kernel providers never depend on FreeCAD. |
| X11 | list items 30, 31, 33, 34, 35, 36, 39 | Consumers of K1 and K2 | They block on K1's or K2's contract bead. |
| X12 | list item 42 | PyPI publishing of `benchhand-sdk` and `benchhand-kernel` at every release, in its release workflow (owner decision D1, 2026-12-03) | K8's swap. The first publish of each name is an owner action, which the orchestrator tracks on an owner-review bead. This spec plans no publishing task. |
| X20 | spec 015 | One package per provider family (owner decision D1, 2026-12-03) | Spec 015's plan ships `providers/freecad` as `benchhand-freecad`, MPL-2.0, published at every release. This spec needs nothing from it. |
| X13 | spec 010 and spec 015 | The kernel's pins (FR-005) | Spec 010's environment key (010 FR-030) is the single source. Spec 015's `RuntimeReport` reports what is installed and pins nothing, so this spec doesn't read it (lead ruling, 2026-12-03). |
| X14 | spec 010 | A provider-backed job is one request on one connection (010 FR-047). This spec builds within that constraint and leaves spec 010 unchanged. | The build coordinator runs one child job per provider, and one for the assembly, under one parent build job (FR-057; research R16). Spec 010 stays unchanged (lead ruling, plan review round 1, 2026-12-03). |
| X15 | spec 010 | The environment key before a provider starts (010 FR-030), and the code digest of 010 FR-029 as provenance only | Both reuse keys use the environment key, and the `initialize` digest stays provenance (FR-059; research R4). Spec 010 owns the key's rule. |
| X16 | spec 010 (`bhn-cy83`) | A preflight accessor on spec 010's host that gives a provider's verified environment key from its manifest and lock, once the interpreter, platform and locked wheels are selected, before the environment is built or the provider starts. Analyze: it reuses the builder's `resolve()`/`build_resolved()` split and returns the key and the resolved distributions apart (FR-072; critique C7) | The lead filed the cross-epic request on `bhn-cy83` (plan review round 2, Q4). K4b uses `STUB(bhn-cy83)`, which gives no key, so nothing is reused. K4b's swap task, and through it the closing end-to-end test and SC-003, wait on it. No second copy of the key rule is kept (spec A-14). |
| X17 | spec 004 | A `JobWork` that isn't a POSIX process (004 FR-056, FR-058), kinds registered with argument contracts and provider ids (004 FR-054), child jobs started through the same service, its cancel path, process-identity ownership and `interrupted` recovery (004 FR-032 to FR-035, FR-052), and its running-jobs limit (004 FR-055) | The parent build is such a `JobWork`, and every build is one. Spec 004 needs no parent field, because the coordinator holds its children's ids. The three kinds are own-tool kinds, three additive members of `OwnToolJobKind`, so `jobs.start` refuses them (004 FR-048; analyze, security review S7). After a crash past publication spec 004 keeps the complete folder and the job answers `interrupted` (FR-071). A refused child slot fails the build at once (FR-061, FR-062; research R16). |
| X18 | spec 010 (`bhn-cy83`) | A host dispatch seam that gives the time left on a request's deadline at dispatch. `Deadlines` holds configured durations only (010 FR-019; 010 data model) | The lead added the seam to the cross-epic request on `bhn-cy83` (addendum, 2026-12-03). K7's diff caps its budget with it, less the headroom (FR-040; research R13). Until it lands, `STUB(bhn-cy83)` gives no remaining budget, and the lowered-deadline tests wait on K4b's `bhn-cy83` swap. This spec keeps no copy of the timer rules. |
| X19 | spec 011 | The chain and its finaliser of FR-062 for each child's private descriptor and for the parent's `model.build` result, and descriptors declared in TypeSpec (011 FR-003, FR-023) | Each child runs through the chain with its private descriptor, so `jobs.result` on a child's id returns a chain-finalised envelope (004 FR-049). Only the parent emits the public `model.build` result. No surface lists the private descriptors: they are generated into a registry that only the coordinator's chain loads (FR-060; research R18). Analyze: FR-064 needs 011 FR-062 to build the envelope from a failed job's typed output instead of discarding it (needs-011 item 1). Spec 004 gains only the three `OwnToolJobKind` members. |

## Constitution Check (after design)

| Principle | Result | Change from the first check |
| --- | --- | --- |
| II | Pass | Eight new contracts and two changed ones, all in `contracts/`, the internal child-job contracts included. The diff result is one contract that list item 30 reuses. |
| III | Pass | One provider distribution with two manifests, so no kernel code sits in two places. The import test of spec 010 covers `benchhand_kernel`. |
| V | Pass | The fast path compares data-section hashes, so a header change never reads as a geometry change (edit-loop Q6). A Boolean stopped at the diff deadline reports `unknown`, never unchanged. A provider's code that the environment key doesn't cover is never reused. |
| VI | Pass | A failed or cancelled build writes nothing to staging (FR-057). |
| IX | Pass | Kernel tests run in the kernels' own environments, as `docs/testing.md` asks. |

Every other row is unchanged. No principle fails.

## Decisions for the owner

The owner decided the one open decision on 2026-12-03.

- **D1. How the provider code reaches a user's machine. Decided by the owner (Inbox, 2026-12-03): one package per provider family.** It covers the kernel providers and spec 015's FreeCAD provider with one rule. Spec 010 installs a provider's code into its environment from the manifest's dependencies (spec 010 research, discovery).
  - `benchhand-kernel`, at `providers/kernel/` as a uv workspace member, holds the CadQuery and build123d kernel providers, with two manifests in one package (FR-006, FR-063).
  - `benchhand-freecad` holds spec 015's FreeCAD provider, `providers/freecad` (X20).
  - Both are MPL-2.0, and each is published to PyPI at every release at benchhand's exact version, as `benchhand-sdk` is. Each manifest pins its distribution with `==<version>` beside its other pins. In development and CI, the manifest's source is a wheel built from the workspace member.
  - Publishing at every release belongs to list item 42's release workflow (X12). The first PyPI publish of each name is an owner action, which the orchestrator tracks on an owner-review bead, so no block or bead of this spec holds it.

## Rulings on the plan's decisions

The lead ruled on the plan at `1a37c5e7` on 2026-12-03.

- **Approved as written**: the delivery order K1 to K8 with the lamp-arm end-to-end test, the flag `kernel-tools` off until that test passes, the contract list and the bead map. `bhn-8ru` is marked as a duplicate of `bhn-bjed` with a note and a related edge. It stays open until the lead confirms.
- **D2, the write guard: accepted, then superseded by ADR-0026; see FR-056.** The guard is not built. The original ruling follows as history. A Python audit hook in the kernel worker refuses each write, rename, remove and `chdir` outside the run folder, and each subprocess start, before the model runs (research R9). Its stated limit is in spec FR-056, and the same words go into the `model.build` descriptor's `description`: "The write guard is a guard against accidents in agent-written model code, not a sandbox: native code can bypass it. Run untrusted models through the container." K3's test `providers/kernel/tests/kernel/test_guard.py::test_a_write_outside_the_run_folder_is_refused` shows the refusal, with `kernel.write_refused` and the part failed.
- **Kernel pins**: spec 010's environment key is the single source (spec A-12). Spec 015's `RuntimeReport` only reports what is installed and pins nothing. See X13.
- **`benchhand` depends on `benchhand-sdk`**: approved. Both are MPL-2.0 (spec A-13; research R15).
- **`kernel.build_workers`**: a registry entry with default 4, minimum 1 and ceiling 64, which is 16 times the default (ADR-0024 decision 7). It is an estimate. Precedence is plain within the ceiling (ADR-0024, amendment). The pool caps it at use by the CPU count and the number of parts. It stays a constant marked `STUB(bhn-ektj)` until the entry lands (research R11).

## Rulings on plan review round 1

The lead approved the fix list for the round 1 review of `30e2b0c9` on 2026-12-03.

- **P1-1, several providers in one build: ruling (A).** A host-side build coordinator in this spec runs one spec 010 job per provider, each obeying 010 FR-047, under one parent build handle. It aggregates part progress across the children, cancels every active child, and stages only after every child finishes. A failed or cancelled child stages nothing. Spec 010 stays unchanged (FR-057; research R16; X14).
- **P1-2, the assembly request.** A post-build request carries verified geometry for every product and scene leaf, so a tree can mix parts that either kernel built with parts reused from storage (FR-058; research R17).
- **P1-3, the reuse key.** Wheel-pinned provider code is keyed by spec 010's environment key, which is known before the provider starts, so reuse never needs the `initialize` digest of 010 FR-029. Code that key doesn't cover is reused only under a digest the host verified itself, and an absent digest is never a match (FR-059; research R4).
- **P2, a Boolean running at the diff deadline.** It runs in a pool worker, which is killed at the deadline. Its part is `unknown`, and completed rows are kept (FR-040; research R13).
- **Low.** The constitution check marks the provider code's licence pending under D1, which the owner has since decided (see D1), and the quickstart uses `just contracts-check`.

## Rulings on plan review round 2

The lead ruled on the round 2 review of `3afce7cc` on 2026-12-03.

- **Every build is job-backed.** A `model.build` that waits starts the parent job and waits on it, so staging and recovery follow one path through spec 004's staging removal (004 FR-033, FR-052). The separate synchronous path is gone (FR-016, FR-057; research R16).
- **Child contracts.** Generated internal child input and result contracts, and internal descriptors that aren't public tools, in the new file `contracts/kernel/build-jobs.tsp` at 0.1.0. Only the parent finalises the public `model.build` result, which meets 011 FR-062. Its contract task gets its own review on GPT-6.2-sol. This PR names the delta and doesn't write `contracts/` (FR-060; research R18; X19).
- **The environment key before a build (Q4).** The lead filed the request for a preflight accessor on `bhn-cy83`. This spec uses `STUB(bhn-cy83)` until it lands, and keeps no second copy of the key rule (spec A-14; X16; K4b's swap).
- **In-spec fixes.** R4's eligibility rule covers the assembly cache too (FR-058, FR-059; research R4, R17). The diff budget comes from the host's remaining deadline with headroom for the reply, tested with a lowered override (FR-040; research R13; X18). The coordinator's admission, ownership and recovery follow spec 004 (FR-061). A refused child slot fails the build at once, and the docs state the slots a build needs (FR-062).

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`. It is optional, and isn't run in this step. The lead runs it if wanted.

## Complexity Tracking

| Item | Why it's needed | Simpler option rejected because |
| --- | --- | --- |
| The flag `kernel-tools` | Eight tools arrive over five blocks, and a half-built `model.build` must not reach users. | Merging all of K4 to K7 in one PR gives a change too large to review. |
| Two test homes for kernel tests | `docs/testing.md` keeps kernel tests out of the PR job. | One home would put a kernel install in every PR run. |
