---
spec: build-kernel-interface
title: Build kernel interface
status: in-progress
capabilities:
  - model-build
  - model-export
  - model-inspect
  - model-diff
  - part-sdk
questions:
  - artifact-placement
rules:
  - RULE-05
  - RULE-22
  - RULE-43
issues:
  closes: []
  defers:
    - id: IR-130
      to: step-import
      reason: >-
        A part whose model is a hashed supplier STEP is an imported STEP, not a model.py build. No requirement of spec
        016 builds one; step-import freezes the bytes and their sha256 that the build would read.
    - id: IR-160
      to: assembly-steps-and-coupons
      reason: >-
        A flexible member's attachment is a joint of the record's assembly. The kernel build places what the joint record
        resolves and adds no joint kind of its own.
    - id: IR-162
      to: product-scene-structure
      reason: >-
        Assembly structure findings are spec 006's resolver's, which the build calls before it dispatches anything
        (REQ-9). The build reports no structure finding of its own.
    - id: IR-202
      to: job-journal
      reason: >-
        Every build stages under its parent job's id (REQ-9), and spec 004 removes a staging folder whose job ended
        without build.json. The removal and its test are spec 004's.
    - id: IR-227
      to: product-scene-structure
      reason: >-
        Spec 006 owns the product and scene structure and its acceptance. BK-4 writes the two files from spec 006's tree
        message (REQ-12), and the release refusal is release packaging's.
blocks:
  - id: BK-1
    title: The kernel contracts
    size: M
    requirements: [REQ-1, REQ-2, REQ-3]
    depends_on: []
  - id: BK-2
    title: The part SDK
    size: L
    requirements: [REQ-19, REQ-20]
    depends_on: [BK-1]
  - id: BK-3
    title: The kernel provider package
    size: L
    requirements: [REQ-4, REQ-5, REQ-6, REQ-7, REQ-8, REQ-10]
    depends_on: [BK-1, capability:provider-host]
  - id: BK-4
    title: The kernel/build hook
    size: L
    requirements: [REQ-12, REQ-13, REQ-14, REQ-15]
    depends_on: [BK-2, BK-3]
  - id: BK-5
    title: model.build in the server
    size: L
    requirements: [REQ-9, REQ-11, REQ-16, REQ-23, REQ-24]
    depends_on:
      - BK-1
      - BK-4
      - capability:provider-host
      - capability:job-journal
      - capability:version-snapshots
      - capability:product-scene-structure
      - capability:middleware-chain
  - id: BK-6
    title: Export
    size: M
    requirements: [REQ-17]
    depends_on: [BK-4, BK-5]
  - id: BK-7
    title: Inspect
    size: M
    requirements: [REQ-18]
    depends_on: [BK-4, BK-5]
  - id: BK-8
    title: Diff
    size: M
    requirements: [REQ-21]
    depends_on: [BK-7, capability:version-snapshots]
  - id: BK-9
    title: The standalone script
    size: S
    requirements: [REQ-22]
    depends_on: [BK-2]
  - id: BK-10
    title: The lamp-arm build end to end
    size: M
    requirements: [REQ-25]
    depends_on: [BK-5, BK-6, BK-7, BK-8, BK-9]
---

# Build kernel interface

Baseline: pointers checked against `main` at `d5ed596b`.

This is the capability page of Spec Kit spec `specs/016-build-kernel-interface`. Where the two differ, the Spec Kit spec holds the decision. Its plan's blocks map to this page's blocks one to one: K1 is BK-1, K2 is BK-2, K3 is BK-3, K4a is BK-4, K4b is BK-5, K5 is BK-6, K6 is BK-7, K7 is BK-8, K8 is BK-9, and the closing block is BK-10 (`specs/016-build-kernel-interface/plan.md#prototype-oracles`). Its tasks are beads under the spec's run, and this page restates no task.

The spec's analyze step amended it, and the amendment is on the spec's branch `specs/016-build-kernel-interface-tasks`, not yet on `main`: it adds FR-064 to FR-073 and rewords FR-005, FR-011 and FR-061, among others. Where a requirement below follows the amended spec, it says so and names the amended FR; the `main` lines it cites hold the earlier plan's wording. The amended spec holds the decision.

## Capabilities

- [`model-build`](../architecture/capabilities.md#model-build): build a version from the agent's `model.py` in the CadQuery or build123d kernel provider, and stage STEP AP242, GLB and the build manifest. Tool: `model.build` (planned, Phase 4). Contracts: `provider/protocol#/$defs/KernelBuildParams`, `provider/protocol#/$defs/KernelBuildResult`, with the bodies `KernelBuildInput` and `KernelBuildOutput`, and `record/part-build`.
- [`model-export`](../architecture/capabilities.md#model-export): export a version's parts as STL and 3MF. Tool: `model.export` (planned, Phase 4). Contracts: `provider/protocol#/$defs/KernelExportParams`, `provider/protocol#/$defs/KernelExportResult`, with the bodies `KernelExportInput` and `KernelExportOutput`.
- [`model-inspect`](../architecture/capabilities.md#model-inspect): measure, section, mass properties, interference and a static inspection of a built version, and a read-only STEP query. Tools: `model.measure`, `model.section`, `model.mass_props`, `model.interference` and `model.inspect` (planned, Phase 4). Contracts: `provider/protocol#/$defs/KernelInspectParams`, `provider/protocol#/$defs/KernelInspectResult`, with the bodies `KernelInspectInput` and `KernelInspectOutput`.
- [`model-diff`](../architecture/capabilities.md#model-diff): compare two versions part by part. Tool: `model.diff` (planned, Phase 4). Contract: `model/diff`, whose `VersionDiffResult` is also the `diff` operation's output.
- [`part-sdk`](../architecture/capabilities.md#part-sdk): the package `model.py` imports, and `sdk://describe` over the baseline tool `sdk.describe`. Contract: `kernel/settings` holds the kernel limits the build and the diff read.

## Problem and users

Every later stage reads a build: checks, drawings, release and the viewer. The prototype builds parts in one runner per kernel, writes the check scene as its only assembly, and returns wrong geometry from a Boolean that silently did nothing (IR-231, IR-125). Without kernel contracts no provider can be written, and without a staged build nothing can be sealed.

- **The agent** writes geometry in `model.py`, calls `model.build`, and gets each failing part with its file and line. It exports, measures and diffs through tools, and scripts no export.
- **The user** reads a product file and a scene file for every model, and meshes for printing.
- **A provider author** implements the three `kernel` hooks against published bodies.
- **A maintainer** runs kernel tests in each kernel's own environment, apart from the PR job.

## Requirements

- **REQ-1.** The params and results of `kernel/build`, `kernel/export` and `kernel/inspect` are defined in `contracts/provider/` as a minor version of the protocol contract, with no Python or TypeScript copy. A build request carries each part's number, model, frame, outputs and manufacturing state, and the result gives one part result per request part, in request order. A failed part carries its error text, file and line. Every result states its coverage, and the kernel and its version. The pinned distributions come from the selected environment's resolved inputs, never from a provider's reply (amended FR-005 and FR-072). Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-2.** The version-diff result is its own contract that list item 30's edit loop reuses unchanged, and each staged part has a build record with its kernel, key, outputs, metrics, read-back and GLB layout. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/research.md#r3-where-the-per-part-build-facts-go`.
- **REQ-3.** The limits `kernel.build_workers` (4, ceiling 64), `kernel.diff_time_budget_s` (30, ceiling 480) and `kernel.diff_reply_headroom_s` (5, ceiling 80) are registered in spec 009's limit registry, with plain precedence within the ceiling. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-4.** benchhand ships two `kernel` providers, `kernel-cadquery` and `kernel-build123d`, each in its own environment and never in one process, from one MPL-2.0 package `benchhand-kernel`, and each passes spec 010's conformance kit in CI. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-5.** A part's kernel comes from exactly one inline script header in its `model.py`. A kernel the call names must match every part. A record may mix kernels, and build123d becomes the default kernel for new parts. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-6.** The build123d environment pins `bd_warehouse` at 0.4.0, with a row-audit test over its known-bad hex-nut rows, and pins `bd_materials`. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-7.** Model code runs in the kernel provider's process, in a worker whose working directory is the part's own scratch folder, `outDir/scratch/<pn>/`, which the provider removes before it replies (amended FR-011 and FR-066). The earlier plan made `outDir` itself the working directory. No provider writes into the record, staging or sealed versions; the server alone writes staging. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-8.** A kernel worker silences OCCT's printers and sends its messages as `$/log` lines (IR-203), and a part's stdout and stderr reach the build log under its part number (IR-219). Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-9.** `model.build` is a spec 011 descriptor that runs at any stage, as one spec 004 parent job whose id names the staged build. It runs spec 006's budget check and spec 007's completeness rule before it dispatches anything, writes the host's verified copies into staging with `build.json` last, and never writes a sealed version. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-10.** Each part builds in its own worker, up to `kernel.build_workers` and at most the number of parts. A failing part fails alone with the error a serial build gives, and the STEP bytes, GLB bytes and manifest are the same for one worker and for several. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-11.** A build builds again only the parts whose inputs changed (IR-185). The runtime input of every reuse key is spec 010's environment key, and a part or an assembly whose provider code that key doesn't cover is reused only under a digest the host verified. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-12.** Every exported model, an assembly or a single part, gets a product file and a scene file with GLB files of the same occurrences, written by one assembly request from the trees and the verified geometry of every leaf. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-13.** Each STEP is AP242 with the record's product names, and each GLB holds one primitive per B-rep face and an edge layer, with no empty node (IR-158). Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-14.** The build reads each part back: a GLB that doesn't depict its STEP shape fails, an abstaining agreement is unknown and never a pass (RULE-05), and a made part that is invalid or has the wrong solid count fails the build. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-15.** A different manufacturing state builds from its declared hook within its tolerance, the pinned font reaches every hook and text without one is refused (IR-124), and record text is written as data in each format. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-16.** The build compares a part's `PARAMS` defaults with the record's parameter specs and reports each mismatch. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-17.** `model.export` returns an STL and a 3MF per part with their sha256. The 3MF writer is deterministic and valid against the 3MF Consortium schemas, a colour or material change stales only that part's 3MF, and the export check fails an open, inward or cracked mesh. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-18.** The inspect hook offers exact measure, section, mass properties, interference and a static inspection of a built version, and a read-only STEP query whose malformed form gives one finding (IR-197). No inspect operation gives a verdict (IR-201), and the strict Boolean check is a report. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-19.** `benchhand-sdk` offers the safe Booleans, holes, fillets, components and fonts, imports without a kernel, checks each edit's inputs and its result's volume bounds, offers the opt-in cut and fuse guards (IR-231), and reports kernel warnings for diagnosis only. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-20.** A refused functional fillet fails and leaves the model unchanged (IR-128). The printed-thread helper is build123d only, with its guard always on (RULE-43, IR-024). One read tool lists the SDK's signatures, and `sdk://describe` is a resource over it. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-21.** `model.diff` compares two versions part by part on the inspect hook: equal STEP data-section hashes are unchanged, a changed part gives its shared, A-only and B-only volumes, a part the budget doesn't reach is approximate or unknown and never unchanged, and one failing part is an error row. The budget is the smaller of `kernel.diff_time_budget_s` and the host's deadline less the headroom. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-22.** A build123d `model.py` runs standalone on build123d and the `benchhand-sdk` version its header pins from PyPI, refuses a parameter outside its range, and no bundle vendors the SDK. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-23.** A build runs one child job per kernel provider and one assembly job under its parent, aggregates their progress, cancels them together and stages only after all finish. Each child has an internal contract and a private descriptor, `kernel.build_parts` or `kernel.build_assemble`, that no surface lists, and a refused job slot fails the build at once. The parent and child job kinds are the spec 004 own-tool kinds `model/build`, `kernel/build_parts` and `kernel/build_assemble`, additive members of `OwnToolJobKind`, so `jobs.start` refuses each with `jobs.kind_requires_own_tool` before anything is journaled, and no input holds an admission field (amended FR-061). The earlier plan gave them an out-of-band admission context instead. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`, `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-24.** This spec defines no resident worker, `warm` field or fact cache, and the kernel tools leave validation, policy, audit, provenance and caching to spec 011's chain. Source: `specs/016-build-kernel-interface/spec.md#functional-requirements`.
- **REQ-25.** Until the lamp-arm build passes end to end, the `model.*` tools ship behind the flag `kernel-tools`, off by default, and the closing block removes the flag. Source: `specs/016-build-kernel-interface/plan.md#summary`, `specs/016-build-kernel-interface/plan.md#prototype-oracles`.

## Interfaces

- **MCP tools**, Phase 4: `model.build`, `model.export`, `model.measure`, `model.section`, `model.mass_props`, `model.interference`, `model.inspect`, `model.diff` and `sdk.describe`, each a spec 011 descriptor behind the flag `kernel-tools`. The private child descriptors `kernel.build_parts` and `kernel.build_assemble` are internal and listed on no surface. They are distinct from the job kinds: the parent and children run as the own-tool job kinds `model/build`, `kernel/build_parts` and `kernel/build_assemble` (slash form, `OwnToolJobKind`), which `jobs.start` refuses (amended FR-061). Registering the three kinds is a separate BK-1 task on `contracts/jobs/job.tsp`.
- **CLI:** none of its own.
- **Contracts:**
  - changed: `provider/protocol` 1.5.0 adds the kernel hook bodies as new definitions, a minor bump (BK-1). The hook params and results stay the hook-base unions, as the 2026-12-16 ruling for `cad-app/unfold` keeps them;
  - new: `model/diff` 0.1.0, provisional, with `VersionDiffResult` (BK-1). The `model.diff` input and descriptor join it later;
  - new: `record/part-build` 0.1.0 and `kernel/settings` 0.1.0, provisional (BK-1);
  - new: `model/build`, `model/export`, `model/inspect`, `sdk/describe` and `kernel/build-jobs`, each 0.1.0 provisional, with the tool and child descriptors (BK-1's later tasks);
  - changed: `config/benchhand` gains the optional `kernel` table, a minor bump in spec 009's contract task.
- **Provider methods:** `kernel/build` with its `parts` and `assemble` stages, `kernel/export`, and `kernel/inspect` with its seven operations.
- **Code:** `providers/kernel/` (`benchhand-kernel`), `packages/benchhand-sdk/`, and `packages/benchhand-core/src/benchhand_core/kernel/`.

## Issue register

This spec closes no register entry yet; its blocks' tests are still to be written.

| Entry | Deferred to | Why |
|---|---|---|
| IR-130 | `step-import` | A part whose model is a supplier STEP is an import that the kernel never builds. |
| IR-160 | `assembly-steps-and-coupons` | A flexible member's attachment is a joint of the record. |
| IR-162 | `product-scene-structure` | Assembly structure findings are spec 006's resolver's. |
| IR-202 | `job-journal` | Spec 004 removes a staging folder whose job ended without `build.json`. |
| IR-227 | `product-scene-structure` | Spec 006 owns the structure; BK-4 writes its two files. |

## Prototype behaviour replaced

| Prototype | Inventory | Replaced by | Oracle tests |
|---|---|---|---|
| `cadmodel/build.py` `run` | `docs/architecture/prototype-inventory.md#cad-model` | the kernel/build hook (BK-4) and `model.build` (BK-5) | `reference/skills/cad-model/tests/test_runner_parallel.py#BuildJobs`, `reference/skills/cad-model/tests/test_runner_parallel.py#ParallelBuilds`, `reference/skills/cad-model/tests/test_store.py#BuildKeyTests` |
| `run_cadquery.py`, `run_build123d.py` | `docs/architecture/prototype-inventory.md#cad-model` | the two kernel providers (BK-3) | `reference/skills/cad-model/tests/test_scriptenv.py#ScriptEnvTests` |
| `cadmodel/agreement.py` | `docs/architecture/prototype-inventory.md#cad-model` | the GLB read-back (BK-4) | `reference/skills/cad-model/tests/test_agreement.py#AgreementTests` |
| `cadmodel/stepfile.py` | `docs/architecture/prototype-inventory.md#cad-model` | the AP242 writer with its fixed header (BK-4) | `reference/skills/cad-model/tests/test_cad_model.py#KernelChecks.test_ap242_header_and_product_names_read_back` |
| `cadmodel/threemf.py` | `docs/architecture/prototype-inventory.md#cad-model` | the 3MF writer (BK-6) | `reference/skills/cad-model/tests/test_threemf.py#PackageTests` |
| `cadmodel/diff.py` `diff` | `docs/architecture/prototype-inventory.md#cad-model` | the diff (BK-8) | `reference/skills/cad-model/tests/test_safe_edits.py#ProbeChecks.test_diff_splits_disjoint_parts_into_their_own_volumes` |
| `cadmodel/safe.py` | `docs/architecture/prototype-inventory.md#cad-model` | the SDK's safe edits (BK-2) | `reference/skills/cad-model/tests/test_safe_edits.py#ProbeChecks` |
| `cadmodel/fillets.py` | `docs/architecture/prototype-inventory.md#cad-model` | the SDK's fillet rule (BK-2) | `reference/skills/cad-model/tests/test_fillets.py#FilletFallbackTests` |

The plan names each ported case and its new home (`specs/016-build-kernel-interface/plan.md#prototype-oracles`). No prototype code is copied.

## Non-goals

- Resident kernels, the `warm` field, the fact cache and the edit loop: list item 30, which reuses `model/diff` unchanged.
- `model.check` and every verdict over the record: list item 31, checks. This spec measures and never judges.
- The fragment generators and the sheet flanges: list items 33 and 34.
- Publishing `benchhand-sdk` and `benchhand-kernel` to PyPI: list item 42.
- The write guard of the kernel worker: superseded by ADR-0026, so nothing refuses a stray write beyond the part's scratch working directory.

## Open questions

- `artifact-placement` is resolved: the owner decided on 2026-12-03 (clarify Q4) that `model.build` writes the host's verified copies into spec 003's staging folder and spec 003's seal moves them. It blocks no block, and BK-5 builds the answer.

## Blocks

### BK-1: The kernel contracts

Size M. No dependencies.

**Scope.** The kernel hook bodies in `contracts/provider/protocol.tsp` as protocol 1.5.0: the build input and output as a union on `stage`, with the part request and result, the part geometry and the export trees; the export input and output; and the inspect input and output as a union on `operation`, `diff` included. New provisional contracts: `record/part-build`, `kernel/settings` and `model/diff`. Later tasks of the block add the tool contracts, `sdk/describe` and `kernel/build-jobs`.

**Acceptance.** `just contracts-check` is clean and records the bumps. `tests/test_kernel_contracts.py` checks the following. Every example validates. `kernel/build` accepts a `parts` and an `assemble` example and refuses an unknown stage. `kernel/inspect` accepts each operation and refuses an unknown one. The contracts refuse an export or inspect request without geometry or with a version. They refuse a STEP query without `select` or with a bare path, and a diff pair of bare STEP files. They refuse a provider reply that names pins, and every diff row off the data model's table. The contracts accept a STEP distance to a point. They accept a part whose agreement abstained, passing with its record and a `kernel.agreement_unknown` finding. They accept a nested tree at its stated depth and node bounds, and a two-field GLB layout. Every output names a destination the host made. The contracts refuse an oversized string, list, tree node or report, and the report's byte bound is stated in its schema.

### BK-2: The part SDK

Size L. After BK-1.

**Scope.** `packages/benchhand-sdk`: the safe edits with their volume bounds and slack, the opt-in guards, the kernel warnings, the fillet rule, holes, components, fonts, the report hook, the build123d thread helper and the signature listing. MPL-2.0 with its PyPI metadata.

**Acceptance.** The SDK's own tests in both kernel environments: a guarded cut that misses is refused, a guarded fuse that leaves two solids is refused, the same calls unguarded pass, a refused functional fillet raises, and a small valid intersection of a large solid is kept.

### BK-3: The kernel provider package

Size L. After BK-1, and spec 010's runtime.

**Scope.** `providers/kernel/` as `benchhand-kernel`, with two manifests and two locks. The inline header parser and the kernel adapters. The worker pool, with results in request order. Each part's scratch folder, `outDir/scratch/<pn>/`, is its worker's working directory and is removed before the reply (amended FR-066). Quiet OCCT logs and the stdout and stderr capture. The pins and the `bd_warehouse` row audit. The conformance kit in CI.

**Acceptance.** `test_header.py` refuses a script with no header block or two. `test_pool.py` ports the prototype's parallel-runner cases, with the default of 4 capped by the CPUs and the parts. A STEP write leaves no banner byte and no ANSI escape on stderr. Both providers pass the conformance kit.

### BK-4: The kernel/build hook

Size L. After BK-2 and BK-3.

**Scope.** The `parts` stage: STEP AP242 with the fixed header and the data-section sha256, the per-face GLB and its edge layer, the read-back, the manufacturing state, fonts and the error location, and each part's build record. The `assemble` stage: the product and scene files from the trees and the verified geometry of every leaf, whichever kernel built it.

**Acceptance.** `test_build.py` and `test_manufacture.py` port the prototype's build cases. `test_assemble.py`: a tree of a CadQuery part and a build123d part assembles on one provider and matches spec 006's expected groups, and a geometry file whose sha256 differs fails the request.

### BK-5: model.build in the server

Size L. After BK-1 and BK-4, and the host, job, storage, resolver and chain work of specs 010, 004, 003, 006 and 011.

**Scope.** The descriptor. The budget and completeness checks before dispatch. The part key and the assembly key on spec 010's environment key, and reuse. The tree message. The build coordinator, with its child jobs, aggregated progress, cancel-all and all-or-nothing staging. The three own-tool job kinds (amended FR-061). The `PARAMS` comparison. The limits. The slot count in `docs/contract/kernel.md`.

**Acceptance.** `test_coordinator.py` and `test_keys.py` with the cases the plan lists, and `tests/api/test_model_tools.py`: a mixed-kernel build stages one product and one scene file, an unchanged build sends no request, and a cancelled two-kernel build stages nothing.

### BK-6: Export

Size M. After BK-4 and BK-5.

**Scope.** STL, the 3MF writer, the mesh checks and `model.export`.

**Acceptance.** `test_threemf.py` and `test_mesh.py` port the prototype's 3MF cases: two writes are byte-identical, every XML part validates against the consortium schemas, a colour change stales only that part's 3MF, and a missing triangle is a crack.

### BK-7: Inspect

Size M. After BK-4 and BK-5.

**Scope.** The five inspect operations, the STEP query, the strict Boolean report and the five tools.

**Acceptance.** `test_inspect.py` ports the prototype's metrics and single-read cases. A STEP query reads faces, bounds and a distance and leaves the record unchanged, and a malformed query gives one `kernel.query_invalid` finding.

### BK-8: Diff

Size M. After BK-7, and spec 003's version snapshots.

**Scope.** The fast path on the host, the budget in force, the exact partition with each Boolean in a pool worker killed at the deadline, the labelled fallback, error rows and `model.diff`.

**Acceptance.** `test_diff.py` ports the prototype's diff cases. `test_diff_budget.py`: a blocked part is unknown with the reason `budget`, the completed rows are kept, and the reply comes within the budget plus one second.

### BK-9: The standalone script

Size S. After BK-2.

**Scope.** The standalone run of a build123d `model.py` with the pinned SDK in a fresh environment.

**Acceptance.** A synthetic part with its parameters file builds in an environment that holds only build123d and the pinned SDK, and an out-of-range parameter is refused by its range check.

### BK-10: The lamp-arm build end to end

Size M. After BK-5 to BK-9.

**Scope.** `tests/e2e/test_lamp_arm_build.py` builds, exports, inspects and diffs the public lamp-arm example through MCP. Then the flag `kernel-tools` goes, and the kernel section of the Phase 4 page is written.

**Acceptance.** The end-to-end test passes on Linux CI, an unchanged rebuild rebuilds no part, and the flag is gone from `packages/benchhand/src/benchhand/flags.yaml`.
