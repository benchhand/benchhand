<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Feature Specification: Build kernel interface

**Feature Branch**: `specs/016-build-kernel-interface`

**Created**: 2026-12-03

**Status**: Draft

**Owner's spec list**: item 29, "Build kernel interface"

**Capabilities**: `model-build`, `model-export`, `model-inspect`, `model-diff` and `part-sdk` (all planned, Phase 4, baseline)

**Input**: User description: "Build kernel interface: the `kernel` provider kind's hooks `build`, `export` and `inspect`, the CadQuery and build123d kernel providers that implement them, the tools `model.build`, `model.export`, the inspect tools and `model.diff` over them, and the part SDK that `model.py` imports. Resident kernels and the edit loop are list item 30."

## Clarifications

### Session 2026-12-03

The owner answered the five clarify questions on 2026-12-03, each with the recommended option A.

- Q: Does `model.check` belong to this spec or to list item 31, checks? → A: List item 31. This spec gives the kernel measurements and the build-time read-back: validity, solid count and GLB-to-STEP agreement (FR-024, FR-025), and the inspect operations (FR-034 to FR-038). `model.check` and every verdict over the record move to list item 31, and the catalogue entry moves with it. A kernel provider measures and never judges (IR-201).
- Q: Is the `generators` capability part of this spec? → A: No. This spec keeps the SDK's hole helper, the bd_warehouse pin and its row audit (FR-009, FR-043). List item 33, part sourcing, specs the fragment generators, and list item 34, sheet metal, specs the sheet flanges.
- Q: Does this spec own `model.diff` and its result contract, or list item 30? → A: This spec. It owns `model.diff` and publishes the version-diff result contract (FR-039 to FR-042), as an operation on the `kernel/inspect` hook, not a new hook (A-1). List item 30 reuses the contract and diffs from the shapes its resident kernel holds.
- Q: Which component moves a build's verified artifacts into the record's storage (catalogue open question `artifact-placement`)? → A: `model.build`, in the server, writes the host's verified copies (spec 010 FR-015) into spec 003's staging folder, with `build.json` last (FR-014). Spec 003's `version.seal` moves the staged outputs into `.benchhand/sealed/` and the object store. No provider writes into the record (FR-055). This resolves `artifact-placement`.
- Q: How does the standalone build123d script get the part SDK, a PyPI pin or a vendored copy? → A: A PyPI pin. `benchhand-sdk` is published to PyPI under MPL-2.0 with each release (the owner's licence decision, 2026-12-03). The script's inline header pins its exact version, and the bundle's lock file (list item 36) hashes it. No bundle vendors a copy (FR-050, FR-054). Publishing belongs to list item 42, distribution.

## Current state

**On `main`** (origin/main at `8683d139`):

- **The protocol contract.** `contracts/provider/protocol.tsp` is at contract version 1.2.0, protocol version 1. It lists the `kernel` hooks `kernel/build`, `kernel/export` and `kernel/inspect`. Their params and results are placeholders: each is the generic hook base (`projectRoot`, `outDir`, an open `input` object; `coverage`, `artifacts`, an open `output` object). Two shapes exist beside them, `KernelBuildPart` (a part number, an optional name, the `model.py` path, an optional model frame, the STEP path and an optional manufacturing STEP path) and `KernelBuildPartResult` (a part number, `pass` or `fail`, an optional error text and the seconds taken). No hook uses them yet.
- **The prose rules.** `docs/contract/provider-protocol.md` describes the `kernel` kind and gives a `kernel-build123d` manifest as its example.
- **The staged build.** `contracts/record/staged-build.tsp` (0.1.0, provisional) defines `build.json`, the complete mark of a staged build, and its generated model is in `benchhand-contracts`. Spec 003 owns the staging layout (003 FR-022, FR-054).
- **The part SDK.** `packages/benchhand-sdk` is a stub: a package with a docstring and no dependencies.
- **The runtime package.** `packages/benchhand-provider` is a stub. Spec 010 builds it.
- **Nothing else.** No kernel provider, no build, export, inspect or diff tool, and no 3MF writer exists.

**The prototype** (`reference/`, read-only) is the behavioural oracle (ADR-0012, ADR-0015): `reference/skills/cad-model/tests/` (about 400 tests over the build, the runner, the script environments, the safe edits, the 3MF writer, the store, fillets, holes, the check recipe, the output budget and the GLB-to-STEP agreement), the fixtures under `fixtures/build123d/` and `fixtures/cadquery/`, and the example `reference/examples/lamp-arm/reference/build123d/`.

## Scope

This spec owns:

- the params and results of the three `kernel` hooks, in `contracts/` (ADR-0017; spec 010 FR-063 leaves them to this spec);
- two built-in kernel providers, `kernel-cadquery` and `kernel-build123d`, each in its own environment;
- the tools `model.build`, `model.export`, `model.measure`, `model.section`, `model.mass_props`, `model.interference`, `model.inspect` and `model.diff`, each as a spec 011 descriptor;
- the part SDK `benchhand-sdk` and its `sdk://describe` listing;
- the 3MF writer (CAD D-42), the per-face GLB (CAD D-21) and the STEP AP242 writer with a fixed header (ADR-0023 Decision 12).

It does not own, and names as dependencies:

- **Spec 010, provider runtime:** the host, the protocol behaviour, environments, discovery, timers, artifact verification, the conformance kit and session residency (010 FR-063, FR-064).
- **List item 30, fast edit loop** (epic `bhn-znpm`): resident kernels with a worker forked per job, the `warm` field, the fact cache and `model.edit_loop` (capabilities `resident-kernels`, `edit-loop`, `fact-cache`; beads `bhn-6t0`, `bhn-s57`, `bhn-ufw`, `bhn-9x4`).
- **Spec 004, jobs:** a long build, export or diff runs as a job, with its handle, progress and cancel.
- **Spec 003, project storage:** the staging folder and its `build.json`, the seal, the object store and garbage collection. Its `version.seal` moves a staged build's outputs into `.benchhand/sealed/` and the object store (clarify Q4; epic `bhn-zmoz`).
- **Spec 010, provider runtime, for the handover:** the host hands `model.build` verified copies of each artifact, never the provider's path (010 FR-015, A-9; clarify Q4; epic `bhn-cy83`).
- **Spec 005 and spec 006:** the part, parameter and assembly shapes, the product and scene structure (006 FR-034 to FR-047, FR-052) and the record budget (006 FR-055).
- **Spec 007, record validation and evidence:** the completeness rule the build calls (007 FR-018) and evidence rows.
- **Spec 011, tool contract and middleware:** descriptors, argument validation, policy, audit, provenance, caching and telemetry.
- **Spec 008:** the result envelope, its bounds and the finding order.
- **Spec 015, FreeCAD runtime:** the `cad-app` kind and the FreeCAD environment. This spec writes the STEP files its drawing and assembly hooks read.
- **Spec 014, MCP server:** registers the tools from their descriptors and serves `sdk://describe` as a resource over its baseline tool (014 FR-030).
- **List item 31, checks** (epic `bhn-bqja`): check orchestration, `model.check` and every verdict over the record, the collision provider, the interference rule (RULE-39) and process checks. This spec gives them kernel measurements and the build-time read-back (clarify Q1).
- **List item 33, part sourcing** (epic `bhn-agwd`): the fragment generators for holes, counterbores, bd_warehouse fasteners and bearings, bosses and ribs (clarify Q2).
- **List item 34, sheet metal** (epic `bhn-usmm`): the sheet-flange generator (clarify Q2).
- **List item 42, distribution** (epic `bhn-x4uy`): publishing `benchhand-sdk` and `benchhand-kernel` to PyPI under MPL-2.0 with each release (clarify Q5; owner decision D1, 2026-12-03).
- **List item 4, CONCEPT stage with sketch mode; list item 38, preview host; list item 39, viewer:** preview builds, sketch builds and the viewer consume the build's outputs.
- **List item 35, renders and drawings; list item 36, BOM and release packaging:** they read the build's STEP, GLB and 3MF files, and list item 36 ships the standalone script (decision bead `bhn-hdy4`).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The agent builds a version from `model.py` (Priority: P1)

The agent writes or edits a part's `model.py` in CadQuery or build123d and calls `model.build`. The build runs every changed part in its kernel provider, writes STEP AP242, GLB and the manifest into a staged build, and returns the per-part results. A failing part names its part number, file and line. Tools do every export, so the agent scripts only geometry.

**Why this priority**: Every later stage, check, drawing and release reads a build (ADR-0007, plan §12). Nothing in Phase 4 works without it.

**Independent Test**: Build a synthetic two-part record, one part per kernel, through `model.build`. Check these results:

- the staged build holds each part's STEP and GLB and a complete `build.json`;
- each STEP reads back with its product name and AP242 header;
- a part with a deliberate fillet failure fails alone, with its part number, file and line, and the other part passes.

**Acceptance Scenarios**:

1. **Given** a record whose parts use CadQuery and build123d, **When** the agent calls `model.build`, **Then** each part builds in its own kernel's provider. The staged build holds a STEP AP242 and a GLB per part, and the build manifest.
2. **Given** one part whose `model.py` raises, **When** the build runs, **Then** that part fails with its part number, the model file and the line. The other parts still build, and the build's status is a failure.
3. **Given** an unchanged record built twice, **When** the second build runs, **Then** no part is built again, and the STEP and GLB bytes and each part's build record match the first build. `build.json` carries each job's own id and time, so its digest is not compared (FR-019).
4. **Given** a record that a part's `model.py` edit changed, **When** the agent builds, **Then** only that part is built again.
5. **Given** the same record built with one worker and with several, **When** both finish, **Then** the per-part results come in the request's order and the STEP bytes are identical.
6. **Given** a record past spec 006's budget (006 FR-055), **When** the agent builds, **Then** the build is refused before any provider is called.

---

### User Story 2 - Each export has a product file and a scene file (Priority: P1)

A build writes `product.step` with what ships and `scene.step` with everything, with GLB files that hold the same occurrences. This holds for an assembly and for a single part. The checks read the scene; the release and the BOM read the product.

**Why this priority**: The owner decided the structure on 2026-11-28 (constitution VII; IR-227). Spec 006 left the writing of it to this spec (006 FR-034 to FR-047, FR-052). FR-021 names the scene items and saved views that the assembly request can't carry yet, and their owners.

**Independent Test**: Build a synthetic assembly with one made part, one purchased part, one context part, one tool and one kit item. Read `product.step` and `scene.step` back and compare their trees with spec 006's expected groups and hidden flags.

**Acceptance Scenarios**:

1. **Given** that assembly, **When** it is built, **Then** `product.step` holds the made and purchased parts in their groups and the kit, and no context or tooling occurrence, and `scene.step` holds all of them.
2. **Given** a single part, **When** it is built, **Then** it gets its own product file and scene file with the same structure.
3. **Given** a GLB node that points at a missing or empty mesh, **When** the export is checked, **Then** it fails (IR-158).

---

### User Story 3 - The agent exports meshes for printing (Priority: P1)

The agent calls `model.export` for a built version and gets STL and 3MF files for its parts. The 3MF writer is benchhand's own, deterministic, and carries the part's colour and material from the record.

**Why this priority**: Printing needs meshes, and CAD D-42 moves the 3MF writer into the kernel provider.

**Independent Test**: Export a synthetic part with a colour and a material. Check that two writes are byte-identical, that every XML part validates against the 3MF Consortium schemas, that the mesh is closed and wound outward, and that the STL and 3MF hold the same triangles.

**Acceptance Scenarios**:

1. **Given** a built version, **When** the agent exports, **Then** each part gets an STL and a 3MF, each named in the result with its sha256.
2. **Given** the same mesh written twice, **When** the bytes are compared, **Then** they are identical.
3. **Given** a change to a part's colour or material, **When** the agent exports, **Then** that part's 3MF changes and its finish alone does not change it.
4. **Given** a mesh with a missing or reversed triangle, **When** the export is checked, **Then** it fails with the condition it breaks.

---

### User Story 4 - The agent measures geometry exactly (Priority: P2)

The agent or a check asks for a distance, a section, mass properties, an interference volume or a static inspection of a built version, and gets an exact value from a kernel call. A study can query a STEP file the same way, read-only.

**Why this priority**: A value the agent records or a gate cites is exact, from a kernel call (CAD D-21). Studies need a supported read-only query (IR-197).

**Independent Test**: Query the faces, bounds and one distance of a synthetic STEP file through `model.inspect`, and check that the record is unchanged. Send a malformed query and check that it gives one finding.

**Acceptance Scenarios**:

1. **Given** a built version, **When** the agent calls `model.mass_props`, **Then** it gets each part's volume, mass from the record's material, and centre of mass, from the kernel.
2. **Given** two occurrences that overlap, **When** the agent calls `model.interference`, **Then** it gets the pair and the overlap volume in mm³.
3. **Given** a part whose Boolean arguments fail OCCT's strict check, **When** the agent inspects it, **Then** the report lists the failure, and the build is not refused for it (CAD D-47).
4. **Given** a malformed query, **When** it runs, **Then** the result is one named finding and nothing is written.
5. **Given** any inspect operation, **When** it returns, **Then** it carries measurements or findings and no verdict over the record. `model.check` belongs to list item 31 (clarify Q1).

---

### User Story 5 - The agent compares two versions (Priority: P2)

The agent calls `model.diff` for two versions and gets the parts that changed, with their shared, A-only and B-only volumes, within a time budget.

**Why this priority**: The agent needs to see what an edit did. List item 30's edit loop reuses the diff's result.

**Independent Test**: Build two versions of a synthetic record that differ in one part. Diff them and check that the result has status ok and no verdict, lists only the changed part, and splits its volume.

**Acceptance Scenarios**:

1. **Given** two versions whose STEP files have equal sha256 for a part, **When** the agent diffs, **Then** that part is unchanged without a geometry comparison.
2. **Given** a part that changed, **When** the agent diffs, **Then** the result gives its shared, A-only and B-only volumes.
3. **Given** a diff that passes its time budget, **When** the budget runs out, **Then** the remaining parts are reported by a labelled approximate method or as unknown, never as unchanged.
4. **Given** two versions that differ, **When** the diff succeeds, **Then** its status is ok and it carries no verdict (IR-201).

---

### User Story 6 - The agent writes geometry with the part SDK (Priority: P2)

`model.py` imports `benchhand-sdk` for safe Booleans, holes, fillets, components, fonts and the printed-thread helper. Each helper refuses an impossible result with a named error instead of returning wrong geometry. `sdk://describe` lists the signatures.

**Why this priority**: Silent wrong geometry is the most expensive failure the prototype saw (IR-231, IR-125, IR-128).

**Independent Test**: Run the SDK's own tests in both kernel environments, and check these cases:

- a guarded cut whose tool misses the host is refused;
- a guarded fuse that leaves two solids is refused;
- the same calls unguarded pass;
- a refused functional fillet raises;
- a small valid intersection of a large solid is kept.

**Acceptance Scenarios**:

1. **Given** `safe_cut` with `require_change` and an expected net removal, **When** the tool misses the body, **Then** the cut is refused.
2. **Given** `safe_fuse` with `single_solid`, **When** the result has two solids, **Then** it is refused.
3. **Given** a kernel warning from a Boolean, **When** the edit fails, **Then** the warning text is in the error, and it never decides the verdict.
4. **Given** a functional fillet that the kernel refuses, **When** the part builds, **Then** the build fails with a finding and the model is unchanged. A cosmetic fillet may take a smaller radius, and that is reported.
5. **Given** a threaded part in CadQuery, **When** it builds, **Then** the build refuses it and names build123d (CAD D-9).

---

### User Story 7 - A user rebuilds a released part on build123d alone (Priority: P3)

A released bundle holds each part's build123d `model.py` and a parameters file. A user changes a parameter and runs the script with no benchhand installed. The script's header pins the exact `benchhand-sdk` version, which comes from PyPI.

**Why this priority**: The owner decided parametric output this way (decision bead `bhn-hdy4`). The bundle itself is list item 36.

**Independent Test**: Run a synthetic part's `model.py` in a fresh environment that holds only build123d and the SDK version its header pins, installed from the package index. Change one editable parameter within its range and check that a valid solid comes out; set one out of range and check that the range check rejects it.

**Acceptance Scenarios**:

1. **Given** a build123d `model.py` and its parameters file, **When** it runs with build123d and the pinned SDK only, **Then** it builds without any context from a runner, such as a font path.
2. **Given** a parameter outside its spec 005 range, **When** the script runs, **Then** its range check rejects the value.

---

### Edge Cases

- A `model.py` has no inline script header, or more than one. The part is refused with a finding before any kernel runs.
- A record names a kernel for a part that differs from the one its `model.py` declares. The build refuses the part and names both.
- A part's `model.py` writes outside its run folder. Superseded by ADR-0026; see FR-056: nothing refuses the write. The provider writes only under `outDir` (FR-055), and the server alone writes staging.
- A worker dies mid-build. Only the parts it hadn't finished fail; the finished ones keep their results.
- A part's stored object is gone from the object store. The part is built again.
- A part with engraved text has no pinned font. The part is refused; no system font is used.
- A manufacturing state differs from the installed state with no tolerance. It is refused before the kernels run.
- A part prints to stdout. The build job's log shows the line under that part (IR-219).
- A part's process has no checks. The inspection gives a result with no checks and a not-applicable reason (IR-118).
- A strict Boolean check fails on a bd_warehouse thread. It is reported, never a gate (CAD D-47).
- A build needs both kernel providers, and the agent cancels it. Every active child job is cancelled, and nothing is staged (FR-057).
- A build needs both kernel providers, and one of them fails. The other child's results are reported, and nothing is staged (FR-057).
- A two-kernel build starts when the service has fewer than three free job slots. The refused child's refusal is the build's result, the other child is cancelled, and nothing is staged (FR-062).
- The server restarts during a build, before `build.json` is written. The parent and its children answer `interrupted`, the staging folder is removed, and each one's next action is the original `model.build` call (FR-061).
- The server dies just after `build.json` is written. The staged build is complete and stays sealable, the job answers `interrupted`, and its next action is still the `model.build` re-run (FR-071).
- Two parts write a scratch file with the same relative name. Each writes into its own scratch folder, and neither file reaches the reply (FR-066).
- A project lowers the deadline of `kernel/inspect` below the diff budget. The diff stops its exact operations before that deadline and keeps the rows it completed (FR-040).
- A diff's exact operation on one large part is still running when the budget runs out. That operation is stopped, its part is reported unknown, and the rows already completed are kept (FR-040).

## Requirements *(mandatory)*

### Functional Requirements

**Kernel hook contracts**

- **FR-001**: The params and results of `kernel/build`, `kernel/export` and `kernel/inspect` MUST be defined in `contracts/provider/` and replace the hook-base placeholders, as a minor version of the protocol contract. No Python or TypeScript copy of them MAY exist. (Source: ADR-0017; spec 010 FR-063; constitution II.)
- **FR-002**: A `kernel/build` request MUST carry the parts to build. Each part entry MUST hold its part number, its `model.py`, its model frame, its output paths and its manufacturing state. The result MUST give one part result per requested part, in request order. (Source: `KernelBuildPart` on `main`; prototype `test_runner_parallel.py`.)
- **FR-003**: A failed part's result MUST carry the error text and its location, the model file and the line, so the envelope's first finding names the part number, file and line. (Source: IR-200; spec 008.)
- **FR-004**: Every kernel hook result MUST state its coverage. A missing hook or provider MUST give UNKNOWN, never PASS. (Source: plan §6; constitution V.)
- **FR-005**: Each kernel result MUST report the kernel, its version and every pinned distribution it ran with, so spec 011's provenance stamp carries them. (Source: prototype `test_store.py` "runtime names the interpreter and every distribution"; spec 011.)

**Kernel providers**

- **FR-006**: benchhand MUST ship two built-in providers of kind `kernel`, `kernel-cadquery` and `kernel-build123d`, each declaring the hooks `build`, `export` and `inspect`, each in its own environment. They MUST never share a process. (Source: ADR-0013; plan §6; D13.)
- **FR-007**: Each provider MUST pass spec 010's conformance kit in CI. (Source: ADR-0006; spec 010 FR-060.)
- **FR-008**: A part's kernel MUST come from its `model.py`'s inline script header. A part MUST have exactly one header block, which pins its dependencies and one Python. A kernel that the call names explicitly MUST match every part, or the build is refused. (Source: prototype `test_scriptenv.py`, `test_cad_model.py` "explicit kernel must match every part".)
- **FR-009**: The build123d environment MUST pin `bd_warehouse` at 0.4.0 with a row-audit test that overrides its known-bad M3 and M14 hex-nut rows, and MUST pin `bd_materials` at the version the manifest records. The fragment generators over bd_warehouse belong to list item 33 (clarify Q2). (Source: CAD D-10; bead `bhn-s63`; CAD D-1 B16; owner, 2026-12-03, Q2.)
- **FR-010**: A record MAY mix kernels. build123d MUST become the default kernel for new parts once a build123d example part and a contract test exist; CadQuery stays supported for existing parts. (Source: CAD D-2; plan §12.)
- **FR-011**: Model code MUST run inside the kernel provider's process, in a worker whose working directory is the part's own scratch folder under `outDir` (FR-066). An argument that would write a shared record file MUST be refused. The provider writes only under `outDir`, and the server alone writes staging (FR-055). Superseded by ADR-0026; see FR-056: the restricted working tree and the refusal of a write outside the run folder. (Source: IR-189; ADR-0006; ADR-0013; constitution X.)
- **FR-012**: A kernel worker MUST silence OCCT's default message printers, so no banner bytes and no ANSI escapes reach stderr, and MUST send OCCT messages as `$/log` lines. (Source: IR-203; edit-loop note, gain 6; beads `bhn-bjed`, `bhn-8ru`.)
- **FR-013**: A part model's stdout and stderr MUST be captured in the build job's log under its part number, and the SDK's report hook MUST write its values to the part's metrics. (Source: IR-219; bead `bhn-i7m`.)

**The build (`model.build`)**

- **FR-014**: `model.build` MUST take a record and return STEP AP242, GLB and the build manifest as artifacts of a staged build in spec 003's staging folder. `model.build`, in the server, MUST write the verified copies that spec 010's host hands it, and MUST write `build.json` last. It MUST NOT write under `.benchhand/sealed/`. Spec 003's `version.seal` moves the staged outputs into `.benchhand/sealed/` and the object store. (Source: ADR-0007; spec 003 FR-015, FR-022, FR-054; spec 010 FR-015. The owner's answer to Q4, 2026-12-03, resolves `artifact-placement`.)
- **FR-015**: `model.build` MUST be a spec 011 tool descriptor. It MUST NOT be checked against `flow.stage`: building runs at any stage. (Source: spec 011; owner, 2026-11-28, capability `model-build` note.)
- **FR-016**: Every `model.build` MUST run as one spec 004 job, the parent build of FR-057, whose id names the staged build. The body MUST choose, before it starts the parent, between waiting and `pending`, from its own estimate of the work (spec 011 FR-011). When it waits, the call MUST return the parent job's finalised result. Otherwise it MUST return the parent's job handle at once, with progress per part. A build that needs several providers still returns one handle. (Source: spec 010 FR-047; spec 004; spec 011 FR-011; lead rulings on plan review rounds 2 and 3, 2026-12-03.)
- **FR-017**: The build MUST run spec 006's record budget check, and spec 007's completeness rule, before it dispatches anything to a provider. A refused record reaches no kernel. (Source: 006 FR-055; 007 FR-018.)
- **FR-018**: Each part MUST build in its own worker, in parallel up to the limit `kernel.build_workers`, inside the server-wide bound of FR-067. The effective count MUST be at most the number of parts. A failing part MUST fail alone, with the same error a serial build gives. (Source: prototype `test_runner_parallel.py`.)
- **FR-019**: Two builds of the same inputs MUST give the same STEP bytes, GLB bytes, `PartBuildRecord`s and `build.json` input and output maps. That holds whatever the worker count, and for a cold and a warm build. The STEP `FILE_NAME` timestamp MUST be fixed, and no hashed part record MAY hold a volatile field. `build.json` keeps spec 003's job id, completion time and build digest. Its digest therefore differs between jobs, and no test compares it. (Source: ADR-0023 Decision 12; plan, storage phases; prototype `test_cad_model.py` "the hashed manifest holds no volatile field". Critique C2, against spec 003 `record/staged-build`.)
- **FR-020**: A build MUST build again only the parts whose inputs changed. A part's key MUST change with every input that its output or its acceptance reads: its part folder files except metadata, its runner sources, its runtime (keyed as FR-059 states), and the request fields it is built from, which are the part number, product name, model frame, kernel, manufacturing state and tolerance, expected solid count, and the pinned font's sha256 when the part has text. It MUST NOT change with output paths, times or record metadata that no build reads. On a key hit the build still runs FR-017's checks, FR-028's comparison and FR-072's header check. A stored part result stands in only for a successful build whose files are all present and still hash to their names. (Source: IR-185; prototype `test_store.py`; critique C3.)
- **FR-021**: The build MUST write a product file and a scene file for each exported model, an assembly or a single part. GLB files MUST hold the same occurrences. The assembly request of FR-058 writes them, and it carries the occurrences and the groups that hold them, nothing else. Both files therefore follow spec 006 FR-034 to FR-040 and FR-042, FR-041's product, `[Context]` and `[Tooling]`, FR-047's part body, `[Made]`, `[Purchased]`, `[Context]` and `[Tooling]`, and FR-045, FR-046 and FR-052 for the definitions, occurrences and groups they hold. The request has no representation for the rest of 006 FR-041 to FR-047, so this spec writes none of it, and its owner adds it to the request, with a minor version of the protocol, when its producer lands. A receiver drops a member it doesn't know (spec 010 FR-009), so that owner also makes the host refuse to send the new content to a provider whose protocol version predates it:
  - FR-041's `[Joints]`, one marker per joint, and `[Poses]`: capability `motion-analysis`;
  - FR-041's and FR-047's `[Envelopes]` and `[Findings]`, with the overlap solids, the blocked access points and FR-043's naming: list item 31, checks (capabilities `check-orchestration` and `motion-analysis`);
  - `[Construction]`: no owner is named yet;
  - FR-044's saved views with clipping planes (sections, cut-throughs and slices), the exploded and kit views, and FR-047's saved section views: list item 35, renders and drawings; PMI stays a trial (A-7);
  - FR-052's stable ids for the items of `[Joints]`, `[Poses]`, `[Envelopes]` and `[Findings]`, with those items.

  An export MUST NOT claim content it doesn't write: neither file holds an empty group, a marker or a view in place of a left-out item, and the result lists only the files written. (Source: IR-227; constitution VII; bead `bhn-cpd`; spec 006 sync-conflicts, bead `bhn-ktmb.speckit.implement.3`.)
- **FR-022**: Each STEP MUST be AP242, with each part's product name read back as the record names it. (Source: constitution VII; prototype "ap242 header and product names read back".)
- **FR-023**: Each part's GLB MUST hold one glTF primitive per B-rep face, plus an edge layer, and every node's mesh MUST exist with at least one primitive. (Source: CAD D-21; IR-158.)
- **FR-024**: As a build-time read-back, the build MUST check that each GLB depicts the STEP shape it is placed for. An agreement that abstains MUST be UNKNOWN, never a pass. `agree` lets the part pass. `disagree` MUST fail the part with `kernel.glb_disagrees`, so nothing is staged. `unknown` passes the part with a `kernel.agreement_unknown` finding and records `unknown` in its `PartBuildRecord`; the part stages, and no later consumer MAY credit it as agreement. The result measures the build and judges nothing in the record. (Source: prototype `test_agreement.py`; constitution V; owner, 2026-12-03, Q1; critique C4.)
- **FR-025**: As a build-time read-back, a made part with an invalid shape, or with more or fewer solids than its record declares, MUST fail the build, so no version is sealed from it. (Source: prototype "an invalid made part blocks the version"; owner, 2026-12-03, Q1.)
- **FR-026**: A part whose record declares a different manufacturing state MUST build that state from the hook that `model.py` declares. The part MUST be refused when the hook or its declaration is missing, or when the volume drift passes the declared tolerance. (Source: `contracts/record/part.tsp` `manufacture`; prototype "a hook needs its declaration".)
- **FR-027**: The build MUST pass the pinned font to every hook it runs, manufacturing-state hooks included. Text with no font path MUST be refused, and no system font MAY be used. A hosted build passes the record's pinned font as a path and its sha256 (FR-070); a standalone model passes its font path to the SDK itself. A font that is unreadable, differs from its hash or doesn't load in the kernel MUST be refused with `kernel.font_unusable`. (Source: IR-124; prototype font tests; security review S6.)
- **FR-028**: The build MUST compare a part's `PARAMS` defaults with the record's parameter specs, read through spec 005's record service, and report each mismatch. (Source: spec 005 A-14, FR-068.)
- **FR-029**: Text from the record that reaches a STEP, GLB or 3MF, such as names and labels, MUST be written as data, encoded for each format. (Source: spec 006 FR-056; prototype "a name and material with markup are escaped".)

**Export (`model.export`)**

- **FR-030**: `model.export` MUST take a built version and return an STL and a 3MF per part, each with its sha256, as a spec 011 descriptor. (Source: capability `model-export`; ADR-0007.)
- **FR-031**: The 3MF writer MUST be written fresh in the kernel provider, with the prototype's writer and tests as the oracle. It MUST write:
  - its entries in a fixed order with fixed dates;
  - the core spec in millimetres, with one object per build item;
  - floats with six decimals and no negative zero;
  - the colour and material from the record.

  Two writes of one mesh MUST be byte-identical, and every XML part MUST validate against the 3MF Consortium schemas. (Source: CAD D-42; prototype `test_threemf.py`.)
- **FR-032**: A colour or material change MUST stale only that part's 3MF, and a finish change MUST NOT. (Source: prototype `test_threemf.py`.)
- **FR-033**: The export check MUST fail a mesh that is open, wound inward or cracked, by the condition it breaks, and MUST confirm that the 3MF and the STL hold the same triangles. (Source: prototype `test_threemf.py`, "a cracked STL fails check".)

**Inspect**

- **FR-034**: The inspect hook MUST offer measure, section, mass properties, interference and a static inspection of a built version, each exact from a kernel call, behind the tools `model.measure`, `model.section`, `model.mass_props`, `model.interference` and `model.inspect`. Each MUST be a read tool and MUST write nothing to the record. No inspect operation MAY give a verdict over the record. `model.check` and those verdicts belong to list item 31. (Source: capability `model-inspect`, CAD D-21, IR-197 and IR-201. Owner, 2026-12-03, Q1.)
- **FR-035**: `model.inspect` MUST also query a STEP file that isn't a part of the record, in the provider's pinned environment. The query MUST name its selectors: the file's faces, its bounds, or a distance between two targets, each a face index or a point in millimetres. A malformed query MUST give one named finding. (Source: IR-197; critique C5.)
- **FR-036**: OCCT's strict Boolean argument check MUST be an inspect report, never a gate. (Source: CAD D-47.)
- **FR-037**: Each inspection MUST measure each read-back shape once, and MUST read its version's shapes and declarations from the version snapshot, not the working record, through the host's resolution of FR-065. (Source: prototype "check measures each read back shape once", "check reads declarations from the version snapshot".)
- **FR-038**: The static inspection of a part whose process has no checks MUST return the part's measurements, with no process check and a not-applicable reason. Whether that satisfies an obligation is list item 31's verdict. (Source: IR-118; owner, 2026-12-03, Q1.)

**Diff (`model.diff`)**

- **FR-039**: `model.diff` MUST compare two versions part by part, as an operation on the `kernel/inspect` hook. A part whose STEP data sections hash equal MUST count as unchanged without a geometry comparison. A changed part MUST give its shared, A-only and B-only volumes, by an exact partition. (Source: capability `model-diff`; edit-loop Q6; prototype `test_safe_edits.py` diff cases; owner, 2026-12-03, Q3.)
- **FR-040**: The exact partition MUST run under one budget, the smaller of the limit `kernel.diff_time_budget_s` and the host's effective deadline for the request (spec 010 FR-019) less the limit `kernel.diff_reply_headroom_s`. A part the budget doesn't reach MUST be compared by a fallback labelled approximate, within FR-067's fixed caps, or reported unknown, never unchanged. An exact operation that is still running when the budget runs out MUST be stopped, and its part reported unknown. Every row completed before the budget ran out MUST be kept in the result, and the provider MUST reply before the host's deadline. (Source: CAD D-1 B17a; capability `model-diff`; spec 010 FR-019; lead rulings on plan review rounds 1 and 2, 2026-12-03.)
- **FR-041**: A successful diff MUST return status ok and no verdict. A failure on one part MUST be an error row for that part, and the diff MUST continue. Each row MUST take one of the combinations that data-model.md lists for `DiffRow`. A `changed` row carries its three volumes, an `unknown` row its reason and no volumes, and an `error` row its message. `complete` MUST be false when any row is `approximate`, `unknown` or `error`. The result holds a row for every part, unchanged ones included. (Source: IR-201; prototype "diff reports any failure as an error row and keeps going"; critique C6.)
- **FR-042**: This spec MUST publish the version-diff result as its own contract in `contracts/`, and list item 30's edit loop MUST be able to reuse it unchanged. (Source: capability `model-diff`; capability `edit-loop`; owner, 2026-12-03, Q3.)

**Part SDK (`benchhand-sdk`)**

- **FR-043**: `benchhand-sdk` MUST offer `safe_cut`, `safe_fuse` and an intersection, holes, fillets, components and fonts, with stable imports, and MUST import without loading a kernel. The generators that emit `model.py` fragments aren't part of the SDK this spec specs: list item 33 owns them, and list item 34 owns the sheet flanges. (Source: plan §12; capability `part-sdk`; prototype `test_safe_edits.py`; owner, 2026-12-03, Q2.)
- **FR-044**: Each safe edit MUST check its inputs and its result:
  - it MUST refuse a null, invalid, inside-out or solid-less input before any Boolean, and name the first bad input in argument order;
  - it MUST refuse an empty or invalid result;
  - it MUST check the result's volume against the bounds of its operation. The slack is relative to the largest magnitude, with an absolute floor, so a small valid intersection of a large solid is kept.

  (Source: prototype `test_safe_edits.py`; IR-125.)
- **FR-045**: `safe_cut` MUST offer an opt-in guard that requires a change and checks the net removal against an expected value within a tolerance. `safe_fuse` MUST offer an opt-in guard that requires one solid, a change and a net gain within tolerance of an expected value. Unguarded calls keep the generic contract. (Source: RULE-43; CAD D-16; IR-231; beads `bhn-0ml`, `bhn-96l`.)
- **FR-046**: A Boolean's kernel warnings MUST appear in the result or the error text, for diagnosis only. They MUST NOT decide acceptance, and the fuzzy tolerance MUST NOT change. (Source: IR-231; CAD D-1 B3; bead `bhn-a7y`.)
- **FR-047**: A refused functional fillet MUST fail with a finding and leave the model unchanged. A smaller radius MAY be used only for a fillet marked cosmetic, and that MUST be reported. (Source: IR-128; prototype `test_fillets.py`.)
- **FR-048**: The printed-thread helper MUST exist in the build123d environment only. It MUST take its included angle from the process profile, at least 92 degrees at a 45-degree overhang limit, and its radial allowance from a per-printer calibration. Its guard MUST always be on: one valid solid, with a net volume change within tolerance of the expected value. Its inputs are finite numbers in millimetres and degrees: the included angle from the process profile, the radial allowance from the printer calibration (0 or more), and the expected volume change and its tolerance (above 0). A missing calibration MUST be refused with `sdk.thread_calibration_missing` and an invalid value with `sdk.thread_input_invalid`, before any kernel call. (Source: CAD D-3, D-4, D-9, D-16; RULE-43; IR-024; security review S6.)
- **FR-049**: The SDK's signatures MUST be listed by one read tool, and `sdk://describe` MUST be a resource over that tool. (Source: plan §12; spec 014 FR-030.)
- **FR-050**: A build123d `model.py` MUST run standalone on build123d and `benchhand-sdk` alone, with no context that a runner supplies, and MUST refuse a parameter outside its spec 005 range. Its inline header MUST pin the exact `benchhand-sdk` version from PyPI, and no bundle MAY vendor a copy of the SDK. (Source: decision bead `bhn-hdy4`; owner, 2026-12-03, Q5.)

**Limits and boundaries**

- **FR-051**: Every limit this spec adds MUST be registered in spec 009's limit registry, with the name, default, minimum and ceiling below. Precedence is plain within the ceiling (ADR-0024, amendment). (Source: ADR-0024.)

  | Name | Default | Ceiling | Note |
  |---|---|---|---|
  | `kernel.build_workers` | 4 | 64 | Capped at use by the CPU count and the number of parts. An estimate. Plain precedence within the ceiling (ADR-0024, amendment). Ceiling 16 times the default (lead ruling, 2026-12-03). |
  | `kernel.diff_time_budget_s` | 30 | 480 | Estimate; bead `bhn-3muc.1` re-measures it. The budget in force is also capped by the host's effective deadline less the headroom below (FR-040). |
  | `kernel.diff_reply_headroom_s` | 5 | 80 | The time left between the diff budget's end and the host's deadline for the reply. An estimate. |

- **FR-052**: This spec MUST NOT define a resident worker, the `warm` field or the fact cache. A kernel provider MAY declare `resident = true` only once list item 30 lands. (Source: spec 010 FR-064; capability `resident-kernels`.)
- **FR-053**: The kernel tools MUST NOT validate arguments, check policy, write audit entries, build the provenance stamp or cache results themselves. Spec 011's chain does that. (Source: spec 011; spec 010 FR-070.)
- **FR-054**: `benchhand-sdk` MUST be licensed MPL-2.0 and MUST be published to PyPI with each benchhand release, so that the version a standalone script pins can be installed. The publishing pipeline belongs to list item 42. (Source: owner, 2026-12-03, Q5 and its licence decision; decision bead `bhn-hdy4`.)
- **FR-055**: No kernel provider MAY write into the record, `.benchhand/staging/` or `.benchhand/sealed/`. It writes only under the request's `outDir`, and the server is the only writer of the staged build. (Source: owner, 2026-12-03, Q4; spec 010 FR-015; IR-189.)
- **FR-056**: Removed (ADR-0026). The worker's working directory is `outDir`. The write guard (the Python audit hook and the `kernel.write_refused` refusal) and its test are superseded: native code could always bypass the guard, and a model's stray write is an ordinary bug.

**Build coordination, assembly and reuse**

- **FR-057**: A `model.build` MUST send one build request to each kernel provider that its parts need, and then one assembly request (FR-058). The build MUST be one spec 004 job, the parent build, which returns the build's one handle, whether the call waits for it or not (FR-016). Each request MUST run as its own child job, one request on one connection, as spec 010 FR-047 requires, and the parent MUST NOT send a second request on a child's connection. The parent's progress MUST aggregate the part progress of every child. Cancelling the parent MUST cancel every active child. The parent MUST write the staged build only after every child has finished, and MUST write nothing to staging when any child fails or is cancelled. No build writes staging outside its parent job. (Source: spec 010 FR-047, FR-048; spec 004 FR-033, FR-052, FR-056; spec 003 FR-022; lead rulings on plan review rounds 1 and 2, 2026-12-03.)
- **FR-058**: After every part is built or reused, the build MUST write the product and scene files of FR-021 through one assembly request, which runs as its own child job of the parent build. The request MUST carry each tree, and the verified geometry of every part that a leaf names. That geometry is the part's STEP and GLB with their sha256, taken from the host's verified copies (spec 010 FR-015) or from the stored outputs that a reused part stands in with. The provider MUST hash the bytes it reads and use only those bytes (FR-070), and MUST fail the request on a mismatch. A tree MAY mix parts built by either kernel and parts reused from storage. The provider that assembles MUST be a fixed function of the set of kernels the record uses, so the same inputs give the same bytes. An assembly whose trees, geometry digests and assembling provider's environment key are unchanged MUST be reused like a part (FR-020), under the same eligibility rule as a part (FR-059). (Source: IR-227; spec 010 FR-015, FR-047; lead rulings on plan review rounds 1 and 2, 2026-12-03.)
- **FR-059**: The runtime input of every reuse key, a part's and an assembly's, MUST be spec 010's environment key (010 FR-030) of the provider that builds or assembles, which the host gives before it starts that provider. Spec 010 owns the key's rule, and this spec MUST NOT compute a copy of it. Where the environment key names the provider's code as a distribution with its wheel sha256, that key covers the code. The reuse key MUST then leave out the code digest that a running provider reports in its `initialize` reply (010 FR-029). Where the environment key doesn't cover the provider's code, or the host can't give the key before the provider starts, a stored part or assembly MUST NOT stand in for a build unless a digest that the host verified itself covers that code. An absent digest, or one that only the provider reports, MUST never count as a match. (Source: spec 010 FR-029, FR-030; spec A-12; IR-185; lead rulings on plan review rounds 1 and 2, 2026-12-03.)
- **FR-060**: Each child job's input and result MUST have a generated internal contract in `contracts/`, with an internal descriptor per child kind. No MCP, debug or command-line surface MAY list or dispatch an internal descriptor: they live in a registry of their own that only the build coordinator's chain loads, so no surface's view holds them and a surface call that names one gets `chain.dispatch.unknown_tool`. Spec 011's descriptor contract is unchanged. A child's payload MUST name each artifact by part, role, sha256 and size, never by a path; the host keeps the verified copies for the coordinator, and `jobs.result` on a child is diagnostics only. Each child job MUST run through spec 011's chain with its private descriptor, so its result is a chain-finalised envelope whose payload is the child result contract, and `jobs.result` on a child's id returns that envelope. Only the parent job emits the public `model.build` result. (Source: spec 004 FR-049, FR-057; spec 011 FR-003, FR-023, FR-062; lead rulings on plan review rounds 2 and 3, 2026-12-03; security review S7.)
- **FR-061**: The parent kind `model/build` and the child kinds `kernel/build_parts` and `kernel/build_assemble` MUST be spec 004 own-tool kinds, each an additive member of `OwnToolJobKind`, as `version/seal` is. `jobs.start` therefore refuses each with `jobs.kind_requires_own_tool` before anything is journaled. Only the `model.build` body starts a parent, and only a running parent's coordinator starts its children, each with its generated argument contract. Before a child starts, the coordinator MUST check that its parent is running and owned by this server, that the child's stage matches its kind, and that its provider is one of the two kernel providers, and MUST refuse a mismatch with `kernel.build_job_mismatch` before anything is journaled. The server that starts a parent build MUST own it and its children, and only that server writes the build's staging folder. After a restart, the parent and each child MUST answer `interrupted`. Their staging folder MUST be removed by spec 004's rule for a folder with no `build.json`. The next action of each MUST be the parent's `model.build` call with its original arguments. (Source: spec 004 FR-032 to FR-035, FR-052, FR-054; spec 003 FR-022; lead ruling on plan review round 2, 2026-12-03; security review S7.)
- **FR-062**: A build MUST NOT wait for a job slot. When spec 004 refuses a child for its running-jobs limit (004 FR-055), the parent MUST cancel its other children, fail at once with that refusal, and write nothing to staging. The docs MUST state the most slots a build holds at once: one for the parent and one for each kernel that has parts to build, so three for a record that uses both kernels. (Source: spec 004 FR-055; lead ruling on plan review round 2, 2026-12-03.)
- **FR-063**: The two kernel providers' code MUST ship as one package, `benchhand-kernel`, at `providers/kernel/` as a uv workspace member, with the manifests `kernel-cadquery` and `kernel-build123d` in that package. It MUST be licensed MPL-2.0 and published to PyPI with each benchhand release, and each manifest MUST pin it at that release's exact version. The publishing pipeline belongs to list item 42. (Source: owner decision D1, Inbox, 2026-12-03, one package per provider family.)

**Analyze, 2026-12-18**

- **FR-064**: A build that fails or is cancelled MUST end its parent job `failed` or `cancelled`, and its finalised result MUST be an `error` envelope whose payload lists one row per requested part: `built`, `reused`, `failed` with its error, `cancelled` when its child was stopped, or `not_run` when no child reached it. Its first finding MUST be the first actionable one: the failed part's error with its file and line (FR-003), or spec 004's slot refusal (FR-062). The waiting call and `jobs.result` MUST return the same bytes. Nothing is staged, and a part that passed in a failed build is not stored. `BuildInput` MUST declare spec 004's optional idempotency key, and a re-run under that key after `failed`, `cancelled` or `interrupted` MUST start a fresh parent. This needs spec 011's finaliser to build the envelope from a failed job's typed output instead of discarding it (011 FR-062). (Source: critique C1.)
- **FR-065**: For `model.export`, the inspect tools and `model.diff`, the host MUST resolve the named version once per call, a sealed version from spec 003's snapshot or a staged build by its job id, and MUST send the provider that version's verified geometry as `PartGeometry` entries (FR-058) with only the record declarations the operation reads. A diff MUST send each compared part's two geometries. No provider resolves a version label. `model.export` MUST write nothing into the record, staging or `.benchhand/sealed/`: the server writes the verified STL and 3MF files under `.benchhand/exports/<version>/`, as machine data that no evidence credits. (Source: critique C5; owner question 1 of `analyze.md`.)
- **FR-066**: Each part MUST run with its own scratch folder, `outDir/scratch/<pn>/`, as the worker's working directory, apart from the folder its deliverables go to. The provider MUST remove each scratch folder before it replies, so no scratch file reaches spec 010's artifact check. Before a worker takes another part, it MUST restore its working directory, the SDK's report state and its standard streams, and a worker whose reset fails MUST be discarded. A worker's stdout and stderr MUST never reach the protocol stream. The provider drains them concurrently, keeps at most 64 KiB per part with each line cut at 4 KiB, and forwards them to the job log under the part number (FR-013). This contains ordinary mistakes and is not a sandbox (ADR-0026). (Source: security review S1.)
- **FR-067**: One server MUST run at most a fixed number of kernel workers at once, across every kernel request of every job: the CPU count, at most 16. A request's `workers` value is a preference inside that bound. The host grants each request at least one worker and at most its value at dispatch, and a request that gets none waits in arrival order within its own deadline. Job admission stays fail-fast (FR-062). The diff's voxel fallback MUST run only inside the budget in force, on a grid of at most 2^24 cells per part, and a part whose fallback doesn't fit is `unknown` with the reason `budget`. ADR-0026 makes these caps fixed constants. (Source: security review S2.)
- **FR-068**: Each kernel worker MUST lead its own process group, and the provider MUST hold a pipe whose end-of-file ends that group, as spec 015's job runner does (015 R8). On each exit path the provider MUST terminate the worker's group, wait at most 2 seconds, kill and join it, and close its pipes. The exit paths are a discard after a part, a crash, an operation's deadline and request cancellation. After a crash the part fails with `kernel.worker_died` and its queued siblings run on a replacement. After a deadline every row already returned is kept. Provider death and server shutdown end every worker through the pipe and spec 010's supervisor (010 FR-024). (Source: security review S3.)
- **FR-069**: The host MUST generate every output destination of a kernel request under a fresh request output root before dispatch, and MUST refuse a destination outside that root, or one that two outputs share, before any provider writes. At the reply it MUST match each expected output, by part or model and by role, to exactly one verified artifact, and stage only that copy. It MUST refuse a reply whose advertised artifact sizes pass a fixed cap of 1 GiB per file or 4 GiB per request before it copies any of them. This follows the destination preflight of `cad-app/unfold`; no inode check is needed (ADR-0026). (Source: security review S4.)
- **FR-070**: A provider MUST read each input file that comes with a digest once, as a copy of at most 1 GiB, hash those bytes and use only them: stored geometry, an external STEP and the pinned font. Where a library needs a path, it MUST write the verified bytes into the request's scratch and pass that path. A missing, unreadable, non-regular, oversized or mismatched input MUST give its named finding: `kernel.input_missing`, `kernel.input_unreadable`, `kernel.input_too_large` or `kernel.geometry_mismatch`. An external STEP's path passes spec 011's allowed-root and regular-file checks first (011 FR-065). (Source: security review S5.)
- **FR-071**: A staged build MUST become complete at one publication point: spec 003's writer writes `build.json` under the project lock. The coordinator MUST check for an accepted cancel under that lock immediately before it writes `build.json`. A cancel accepted before then leaves no `build.json`, and the parent ends `cancelled`. Once `build.json` is written, the parent ends `succeeded`, and a later cancel MUST NOT claim it stopped the build. A server that dies after publication and before the job's final write leaves a complete staged build, which spec 004 keeps (004 FR-033, FR-035): the job answers `interrupted`, its next action stays the `model.build` re-run, and the staged build stays sealable. A disk error in the staging write MUST fail the parent and leave no `build.json`. (Source: security review S8.)
- **FR-072**: The host MUST read each part's inline header once, with no kernel, before it chooses a provider, and MUST refuse with `kernel.header_incompatible` a header whose Python or pins the chosen manifest's lock doesn't satisfy. The lock selects what runs, and the header declares what the part needs. A part that a benchhand tool scaffolds MUST get the build123d header (FR-010). A result's pins MUST come from the selected environment's resolved inputs, which spec 010's accessor returns apart from the key, never from the provider's reply, and the provenance stamp MUST be checked against them. (Source: critique C7.)
- **FR-073**: This spec MUST ship a small mixed-kernel AP242 fixture: a product file with one part from each kernel, with its expected hierarchy, product names and placements. Spec 015's compatibility suite owns its FreeCAD read-back, added by the first FreeCAD hook that reads a kernel STEP (015 FR-045). The kernel providers never depend on FreeCAD. (Source: critique C8.)

### Key Entities

- **Kernel build request**: the parts to build, each with its part number, model file, model frame, output paths and manufacturing state.
- **Part build result**: per part, pass or fail, the error and its file and line, the seconds, and the kernel and its pins.
- **Kernel export request and result**: the built version, the formats, and one artifact per part and format with its sha256.
- **Kernel inspect request and result**: the operation (measure, section, mass properties, interference, static inspection, a STEP query or a diff), its targets, and exact values or findings, never a verdict over the record.
- **Version diff result**: a published contract that this spec owns. Per part, it gives unchanged, changed with its shared, A-only and B-only volumes and its method, or an error row, and never a verdict.
- **Part key**: the hash of a part's build inputs, its runner sources and its runtime, that decides reuse. Its runtime input is spec 010's environment key (FR-059).
- **Parent build**: the one spec 004 job of every `model.build`. It runs one child job per kernel provider and one assembly job, aggregates their progress, cancels them together, and stages the build only when all of them have finished (FR-057). Its server owns it and its children (FR-061).
- **Child job**: one request to one kernel provider, with an internal input and result contract and an internal descriptor that no surface lists (FR-060).
- **Assembly request**: the trees of each exported model, with the verified STEP and GLB of every part a leaf names, whichever kernel built it or whether it was reused (FR-058).
- **Part SDK**: the importable helpers and their signatures listing, published to PyPI under MPL-2.0.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Both kernel providers pass spec 010's conformance kit in CI, and every kernel message validates against the published schema in 100% of the contract tests.
- **SC-002**: Building the same inputs twice, cold with one worker and with four and then warm, gives byte-identical STEP and GLB files, part build records and `build.json` input and output maps in every tested case.
- **SC-003**: A one-part change to a record rebuilds exactly one part.
- **SC-004**: For a synthetic assembly with a context part, a tool and a kit item, `product.step` and `scene.step` match spec 006's expected trees in every case tested.
- **SC-005**: Every 3MF the writer produces validates against the 3MF Consortium schemas, and two writes of one mesh are byte-identical.
- **SC-006**: A STEP write leaves 0 banner bytes and 0 ANSI escapes on stderr.
- **SC-007**: Every wrong control cut and fuse of the prototype's study B1 and B2 cases fails its opt-in guard, and every unguarded call still passes.
- **SC-008**: A diff of two versions that differ in one part returns status ok, no verdict, that one part as its only `changed` row and every other part `unchanged`, and a diff past its budget reports no unreached part as unchanged.
- **SC-009**: A synthetic build123d part with its parameters file rebuilds in an environment with only build123d and the `benchhand-sdk` version its header pins, installed from the package index. Until PyPI publishing lands (Phase 7, list item 42), rc.9 shows it with the locally built wheel and with the candidate's prerelease wheel.
- **SC-010**: In every tested case, a build of a synthetic assembly that mixes parts from both kernels with parts reused from storage writes `product.step` and `scene.step` byte-identical to a cold build of the same inputs. A cancelled two-provider build leaves no file in staging.

## Assumptions

- **A-1**: The kernel hooks stay `build`, `export` and `inspect`. Diff runs on the inspect hook as an operation, not as a hook of its own (owner, 2026-12-03, Q3).
- **A-2**: Spec 010's host, timers, artifact checks and session residency are available. A task built before them uses spec 010's stub with a swap bead.
- **A-3**: Spec 015 (FreeCAD runtime, pending clarify) owns the `cad-app` kind. No FreeCAD kernel provider is in the plan. If one is added later, it implements this spec's kernel hooks unchanged in a `freecad` environment. The boundary with spec 015 is the STEP file: this spec writes it and spec 015's hooks read it.
- **A-4**: Spec 014 (MCP server, pending clarify) registers this spec's tools from their descriptors and serves `sdk://describe` as an enhancement over its baseline tool.
- **A-5**: `model.build` writes into staging only, and spec 003's seal moves the outputs. The owner's answer to Q4 on 2026-12-03 resolves the catalogue's open question `artifact-placement` this way. Spec 003 (epic `bhn-zmoz`) and spec 010 (epic `bhn-cy83`) are asked to confirm the handover.
- **A-6**: The interference measurement is this spec's. The interference verdict (RULE-39), `model.check` and the collision provider belong to list item 31 (owner, 2026-12-03, Q1).
- **A-7**: PMI in the STEP (CAD D-19) is a trial behind a pin and is not part of this spec's baseline.
- **A-8**: The limit defaults are estimates. Bead `bhn-3muc.1` re-measures every value.
- **A-9**: Test data is synthetic or the public lamp-arm example (RULE-22, constitution X).
- **A-10**: List item 33 specs the fragment generators and list item 34 the sheet flanges (owner, 2026-12-03, Q2). Neither has a spec dir yet.
- **A-11**: List item 42, distribution (epic `bhn-x4uy`), publishes `benchhand-sdk` to PyPI. Until it does, SC-009 runs against a locally built wheel of the same version.
- **A-12**: The pins of FR-005 have one source, spec 010's environment key (spec 010 FR-030). Spec 015's `RuntimeReport` only reports what is installed and pins nothing, so this spec doesn't read it (lead ruling, 2026-12-03).
- **A-13**: `benchhand` depends on `benchhand-sdk`, so that `sdk.describe` answers without a provider. Both are MPL-2.0 (owner, 2026-12-03; lead ruling, 2026-12-03).
- **A-14**: Spec 010's host gives a provider's environment key before the environment is built or the provider starts, once the interpreter, platform and locked wheels are selected. The cross-epic request is on `bhn-cy83`. Until it lands, the host gives no key, so FR-059 allows no reuse (lead ruling on plan review round 2, 2026-12-03).
