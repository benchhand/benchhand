<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Project storage

**Branch**: `specs/003-project-storage` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/003-project-storage/spec.md`, owner's list item 18, Phase 2. Clarify
signed off by the owner on 2026-11-28.

_Partly superseded by [ADR-0026](../../docs/adr/0026-threat-model.md) and the S2 cut of the spec. The spec, research and data model govern. These parts of this plan are history: the `leases` table and block B4 (`leases.py`, `test_leases.py`), the build and seal leases, `fences.py` and the folder and object-store fences, object pins, the no-follow walks, the private modes of FR-065, the `.partial-<PID>` name and the whole-file `user_version`. The project lock (FR-069), atomic writes and the checks of FR-063 replace them._

## Summary

The plan builds ADR-0023's three zones and the services under them, in this order:

1. The `hw/` to `design/` rename, with prototype history read where it lies behind the `record-migration`
   flag. It lands first, because once a version is sealed, its paths are part of its seal.
2. The storage contracts: the completed bundle manifest, the staged build manifest and the storage settings.
   Specs 004, 007 and 011 block on these, so they are an early deliverable.
3. The state database, with its location override, reset rule and table registry. Spec 004's journal blocks on
   it, so it is the second early deliverable.
4. The object store, bundle publish and verification, and staged builds with their staged results.
5. The seal service, with labels, the main line, collisions, baselines and the presence check. Then the
   managed ignores and the evidence reader's sealed paths.
6. The `version.parts` and `version.seal` descriptors as spec 011 `const`s once its descriptor contract lands.
   `version.seal`'s `const` lands once, with spec 004's typed key. The MCP tools are phase 3.

Everything but the MCP tools is Phase 2, and nothing needs a feature flag. A bundle is published under
the project lock by one rename, refused onto any existing target, an empty folder included. The lock and that
check keep every label unique, so a deleted database can't corrupt history (FR-008, FR-069). The version folder's
rename is the seal's commit point, and the next seal completes an interrupted one (FR-060, research R6).

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand-core/pyproject.toml:7`; ruff `target-version =
"py312"`). TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- `benchhand-contracts`: the generated models and the validator for the changed and new contracts.
- The standard library: `sqlite3` (WAL), `hashlib.file_digest`, `os.link`, `os.open` and `os.fsync`
  (the `dir_fd` and `O_NOFOLLOW` opens of the earlier design are history, ADR-0026). A bundle is published by `os.rename` after a check that the target is absent, under the project lock (FR-008; research R2 is history on the no-replace calls).
- Spec 011's `benchhand_core.middleware.digest` for the RFC 8785 build digest. It brings in `rfc8785`, which
  spec 011 adds.
- `platformdirs` for the user state and cache folders, which spec 011 adds for its audit (FR-042).
- `benchhand_core.jobs.identity` for process identity, already on `main`.
- No other new dependency. The git CLI appears only in tests. The service reads `HEAD` itself (research R8).

**Storage**: files for everything that matters: `design/`, `.benchhand/sealed/`, `.benchhand/objects/`,
`.benchhand/staging/`, `.benchhand/logs/` and the managed files. One SQLite file holds the derivable and
disposable tables (FR-039 to FR-043).

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/storage/`, on real temporary folders;
- one API test that drives the services end to end,
  `packages/benchhand-core/tests/api/test_version_lifecycle.py`;
- the existing record and evidence tests, moved to `design/` and `.benchhand/sealed/`;
- contract examples through the existing contract tests in `tests/`.

The oracle cases are ported by file in research R15. Test data is synthetic or a copy of the public lamp-arm
fixture (`reference/examples/lamp-arm/`).

**Target Platform**: macOS and Linux natively, and Windows through the container (spec 010, FR-069). Process
identity is POSIX only, as on `main` (spec 004, A-12).

**Project Type**: a library subpackage of `benchhand-core`, with new and changed contracts.

**Performance Goals**: all estimates, measured in the API test and reported in the phase doc. A seal and a
verification grow with the record's files and bytes, so the estimates name both:

- a seal in under 2 s, once its objects are stored, for a record of up to about 1,300 files and 100 MB, and about
  6 s more for each further GB of record bytes on an SSD;
- verifying one version in under 1 s for a record of up to about 1 GB;
- opening the database with `quick_check` in under 20 ms;
- taking the project lock in under 10 ms when it is free.

Hashing is linear in the bytes sealed (research R3). The seal reads and hashes each record byte once, writes it
once into the assembly, syncs it, and hashes the record once more after the assembly (step 7). The syncs
dominate: the files are written and synced several at once, each synced on the descriptor that wrote it, then
each folder once, before the manifest is written.

Measured for bhn-ze7o9 on a Linux host (xfs on NVMe, shared with other jobs, warm file cache), with synthetic
records shaped like the 1.1 GB test-project record of the Phase 2 gate. "Before" is a sync of each file and its
folder in turn, and two more hash passes over the record, one to list it for the tracking check and one in step 4:

| Record | Seal before | Seal after | Verify |
|---|---|---|---|
| 41 files, under 1 MB (lamp-arm-sized) | 0.23 s | 0.12 s | 0.01 s |
| 1,202 files, 10 MB | 4.44 s | 1.06 s | 0.13 s |
| 1,247 files, 0.58 GB | 7.38 s | 3.60 s | 0.51 s |
| 1,292 files, 1.14 GB | 11.3 s | 7.2 s | 0.89 s |

On the largest record the profile gives the syncs 3.7 s, the step 4 read and hash 1.4 s, the step 7 hash 1.0 s
and the assembly's own hash of the bytes it writes 0.7 s. The Phase 2 gate measured the "before" seal of
the real record at 17.4 s (31.5 s on a cold file cache); this host gives the synthetic one 11.3 s.

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:43`): `C901` at most 10, and `PLR0912` (12), `PLR0915` (50) and
  `PLR0913` (5) at ruff's defaults. The services take one `ProjectLayout` and one context value, not long
  argument lists. The seal's eleven steps (research R6) are one function each.
- `just typecheck` must report no errors.
- Only the edge evaluates the `record-migration` flag and reads `BENCHHAND_STATE_DIR`. The core takes both as
  values.
- Phase 2 has no MCP server and no kernel provider. In Phase 2 a staged build is written by the staged-build
  writer, driven by tests and by the phase-gate run. The build and check tools write through the same writer
  from Phase 4.

**Scale/Scope**: tens to hundreds of versions per project, thousands of objects, and the staged builds made
between two seals (estimates). The lamp-arm study measured 36 authored files and 421 machine-written files
(ADR-0023 Context).

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The two tools are MCP tools through spec 011's chain. `benchhand setup` restores the managed files as an admin command (spec 009, FR-039). No storage behaviour needs a CLI path of its own. |
| II. Contracts have one source | Pass | Every new or changed shape is TypeSpec under `contracts/`. The manifest, the staged build manifest, the label claim, the storage settings and the two tools' contracts are listed below. The SQLite tables are disposable storage that only benchhand's own module reads, not message or record shapes (data-model, "The state database's tables"). |
| III. Every integration is a provider | Justified | The object store is core, as the catalogue places it (`object-store`, layer `core`). Constitution III names artifact storage as a provider kind, and the `store` kind is Phase 4. The store sits behind an `ObjectStore` protocol, so a provider can take over (research R14, Complexity Tracking, owner answer 003-Q3). The core imports no kernel. |
| IV. Flow is data, gates guide | Pass | `version.seal` is class `seal`, and spec 011's policy step applies spec 001's stage check (FR-053). The storage services hold no stage rule. Building and checking stay class `none`. |
| V. Results are honest | Pass | An absent binary is not assessed, never pass (FR-011). A carried check is listed, and so is each check not carried, with its reason (FR-057). Every refusal is an envelope with a reason and a next action (FR-052). A bad database is an `info` finding, never exit 2 (FR-041). |
| VI. Record is the truth | Pass | The three zones (FR-001 to FR-005), immutable bundles (FR-008), content addressing (FR-032), the main line (FR-023), and no table holding the only copy (FR-040). |
| VII. STEP AP242 | Not applicable | The store keeps STEP bytes as given. The STEP timestamp fix is Phase 4 kernel export. |
| VIII. Rewrite to the prototype's behaviour | Pass | No prototype code is ported. The oracle cases of research R15 are ported as tests, and `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | The tests use real folders, real hard links, real SQLite, real git and real processes. The API test drives one real path. All data is synthetic or the public fixture. |
| X. Public by default | Pass | Manifests hold project-relative paths only. The state folder's `project` file lives in the user's state directory. New files carry SPDX headers. |
| Constraints | Pass | Python in the uv workspace, the ruff limits above, pyright, and no new flag (FR-050). The existing `record-migration` flag is evaluated at the edge. `just check` runs before merge. |

No principle fails. Principle III is a justified exception, recorded in Complexity Tracking.

## Project Structure

### Documentation (this feature)

```text
specs/003-project-storage/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
├── quickstart.md    # Phase 1
└── checklists/
```

There is no `contracts/` folder under the spec. Shapes have one source, `contracts/` at the repository root
(ADR-0017), and the section [Contracts](#contracts-typespec-under-contracts) lists what this plan adds there.

### Source code (repository root)

```text
contracts/
├── main.tsp                          # imports the new files
├── record/
│   ├── bundle-manifest.tsp           # changed: Records.BundleManifest, 0.1.0 to 1.0.0
│   ├── staged-build.tsp              # new: Records.StagedBuild
│   ├── label-claim.tsp               # new: Records.LabelClaim (owner answer 003-Q1)
│   ├── seal-intent.tsp               # new: Records.SealIntent (analyze check C1)
│   └── product.tsp                   # changed: Records.Product storage block, 1.0.0 to 1.1.0 (lead 003-Q2)
└── version/
    ├── parts.tsp                     # new: Version.Parts, input, payload, VersionPartsTool
    └── seal.tsp                      # new: Version.Seal, input, payload, VersionSealTool

packages/benchhand-core/src/benchhand_core/storage/
├── __init__.py                       # the public names
├── layout.py                         # ProjectLayout, BundleKind, the zone paths, legacy_record
├── paths.py                          # root-relative paths: containment, regular files only (FR-063; the no-follow walk of R16 is history)
├── bounds.py                         # parse and walk budgets, disk-full and cancellation refusals (FR-064, R17)
├── hashing.py                        # streamed sha256 of files and trees (FR-009)
├── objects.py                        # ObjectStore protocol, the filesystem store, collection (R4; its pins are history)
├── bundles.py                        # assemble, publish by rename, verify (R2, FR-010, FR-011)
├── staging.py                        # staged builds and results, the order, the take, trust rows (R5)
├── seal.py                           # the seal service, its publish order and recovery (R6, R7)
├── labels.py                         # the next label, label claims, collisions (R8, R9)
├── git.py                            # the current branch through `git symbolic-ref`, the recorded branch (R8)
├── baseline.py                       # freeze and --since-version comparisons, the frozen marker, presence
├── ignores.py                        # the managed files (R10)
├── setup.py                          # the storage setup entry point (FR-066)
├── state.py                          # StateDatabase, its location, per-table versions, move-aside, table registry, user folders (R11, FR-040 to FR-043)
└── parts.py                          # the version.parts service

packages/benchhand-core/src/benchhand_core/record/   # changed
├── documents.py, store.py, validate.py              # zone paths from ProjectLayout (B1)
├── ignore.py                                        # its TODO goes: one fixed rule set (FR-017)
├── evidence/reader.py, paths.py, path_judge.py, digest.py, built.py   # sealed paths, scratch, digest keys (B9)
└── migrate/service.py                               # apply, --resume and --undo refuse (owner 003-Q4, B1)

packages/benchhand-core/tests/
├── storage/test_layout.py, test_paths.py, test_bounds.py, test_objects.py, test_bundles.py,
│   test_staging.py, test_seal.py, test_publication.py, test_labels.py, test_git_main_line.py, test_ignores.py,
│   test_setup.py, test_state.py, test_collect.py, test_privacy.py
├── storage/processes.py              # runs a build or a seal in a child process, for SC-007, SC-008, SC-013
├── api/test_version_lifecycle.py
└── record/                           # existing tests, moved to design/ and .benchhand/sealed/

tools/storage_run/                    # dev tool, not packaged: the review-gate run on a record copy
docs/contract/storage.md              # the layout, staging, the seal and the managed files, for maintainers
docs/contract/versioning.md           # entries for the changed and new contracts
docs/contract/record-migration.md     # migrate deprecated, and the future copy rule (owner 003-Q4)
docs/architecture/capabilities.yaml   # version-snapshots: one fixed junk rule set (M13)
docs/design-plan.md                   # Phase 2 bullet: the same (M13)
```

**Structure decision**: one subpackage, `benchhand_core.storage` (research R1). The record service and the
evidence reader stay in `benchhand_core.record`, and take their paths from `ProjectLayout`. No new package.

## Contracts (TypeSpec under `contracts/`)

The fields are in [data-model.md](data-model.md); this section lists the models, their files and their versions.

**Changed**:

1. `contracts/record/bundle-manifest.tsp`, namespace `Records.BundleManifest`, root `BundleManifest`.
   - Gains the optional fields `path`, `kind` (the new union `BundleKind`), `version`, `build_digest`, `inputs`
     and `binaries`, and `version_part` gains the optional `rev` and `outputs`, the paths within `build/` that
     belong to the part (FR-054, analyze C3).
   - `files`, `version_manifest_sha256` and `parts` stay. The descriptions say `.benchhand/sealed/` instead of
     `hw/`, and define the version digest (the sha256 of the raw `manifest.json` bytes, FR-059) apart from the
     build digest (RFC 8785, FR-054).
   - **Version**: `0.1.0` to `1.0.0`. `docs/contract/versioning.md` gives this contract `1.0.0` when Phase 2's
     versioning completes it. Every change is additive, so no prototype manifest is rejected.
   - **Migration note**: none. A manifest under `hw/` validates unchanged, and the writer adds the new fields to
     every new bundle.
2. `contracts/record/product.tsp`, namespace `Records.Product`, root `Product`.
   - `storage` gains `sealed_binaries`, the union `ignored`, `lfs` or `git`, where an absent value means
     `ignored` (FR-028).
   - It also gains `main_line`, the recorded branch (lead decision 003-Q2, FR-023).
   - **Version**: `1.0.0` to `1.1.0`, additive.
   - **Migration note**: none. A record without the fields gets the default choice, and a seal in git refuses
     until setup records the branch. Retiring `storage.results_in_git` and `flow.profile.storage_results_in_git`
     goes with spec 005's profile question (M4).

**New** (this spec). Each starts provisional at `0.1.0`, like the envelope. The two `version/*` contracts go to
`1.0.0` when spec 24 registers the tools in phase 3, as spec 011's contracts do.

1. `contracts/record/staged-build.tsp`, namespace `Records.StagedBuild`, root `StagedBuildManifest`: `job_id`,
   `completed_at`, `inputs`, `outputs`, `binaries` and `parts`. It reuses `Jobs.Job.JobId`, `Jobs.Job.Timestamp`,
   `Records.Common.sha256` and the bundle manifest's `version_part`, whose `outputs` associate outputs with
   parts. **This is the first deliverable**, with the bundle manifest: spec 004 reads its complete mark.
2. `contracts/record/label-claim.tsp`, namespace `Records.LabelClaim`, root `LabelClaim`: `version`,
   `manifest_sha256` (the version digest) and `build_digest`. Owner answer 003-Q1. With it,
   `contracts/record/seal-intent.tsp`, namespace `Records.SealIntent`, root `SealIntent`: `version`,
   `manifest_sha256`, `build_digest` and `carried[]` (analyze check C1; data-model.md, Seal intent).
3. `contracts/version/parts.tsp`, namespace `Version.Parts`:
   - the input model `VersionPartsInput`, the root, which carries `@extension("x-tool", VersionPartsTool)` and
     `@extension("x-tool-payload", VersionPartsPayload)`;
   - the payload model `VersionPartsPayload`, with `parts[].outputs[]` and `assembly_outputs[]`;
   - the descriptor `const VersionPartsTool: Tool.Descriptor.ToolDescriptor`.
4. `contracts/version/seal.tsp`, namespace `Version.Seal`: the input `VersionSealInput`, the payload
   `VersionSealPayload` with its `carried` and `not_carried` entries (reasons `other_build`, `changed_input`,
   `manifest_unverified` and `writer_unverified`), and `const VersionSealTool`, in the same form. The payload
   references `Records.BundleManifest.BundleKind`. `VersionSealInput.idempotency_key` and the `const` land
   together, once spec 004's `IdempotencyKey` scalar exists (analyze C6).

**Changed, in contracts other specs own** (requested here, made in the owning spec's contract task):

| File | Change | Owner | Version |
| --- | --- | --- | --- |
| `contracts/jobs/job.tsp` | the idempotency key's form as the named scalar `IdempotencyKey` that `VersionSealInput` references | spec 004, FR-026 and FR-043 (bead `bhn-vtvb`) | as spec 004's change, 2.0.0 |
| `contracts/record/product.tsp` | the project-start question becomes the three-way storage choice, and the two booleans retire | spec 005 (M4) | major, with a migrate rule |

**Generated** (never written): the published schemas, the pydantic models, the TypeScript types, the reference
docs, and the two tools' entries in spec 011's `registry.json`.

## Spec 011 conformance

This spec owns two tools, and both are described as spec 011 descriptors in
[data-model.md](data-model.md#versionparts). It adds no middleware: no validation, stage check, audit,
provenance, cache or telemetry step. The checklist, item by item:

| # | Item | Result |
| --- | --- | --- |
| 1 | Each tool is a descriptor with every field | Pass. `version.parts` and `version.seal` each give name, title, description, access, class, input and payload contracts, mode, key field, phase, flag and annotations (data-model). Each is a TypeSpec `const` typed by `ToolDescriptor` (spec 011, research R2). |
| 2 | Only `version.seal` and `release.package` are stage-checked; builds stay `none`, and a check cites the staged build | Pass. `version.seal` is `seal`, and `version.parts` is `none`. A build writes only to staging (FR-015), and a check of a staged build cites its build digest (FR-055). |
| 3 | Read tools change nothing; admin is CLI only | Pass. `version.parts` reads a sealed version and writes nothing. This spec owns no admin tool. `benchhand setup` is spec 009's. |
| 4 | The result is the envelope, with a payload contract in TypeSpec and shared shapes reused | Pass. Both payloads are in `contracts/version/`. They reuse `Records.Common.sha256`, `version`, `pn` and `revision`, and `Jobs.Job.JobId`. Refusals use spec 008's finding. No quantity appears. |
| 5 | Descriptions say what and the preconditions, not when | Pass. See the two descriptions in data-model. |
| 6 | No validation, stage, audit, provenance, cache or telemetry rules of its own; no own truncation | Pass. FR-053. The tool rules (main line, collision, staged build, record inputs) are tool-specific rules beyond schema validation. Long lists go to spec 008's builder. |
| 7 | Stage rules from spec 001 through the policy step | Pass. The seal service has no stage logic (research R6, step 1). |
| 8 | Every input file and provider is reported; seal tools hash bytes | Pass. `SealOutcome` and the parts service return the files read, with their sha256, for the chain's provenance step (FR-051). No provider is called. The seal hashes bytes (FR-009, research R3). Spec 011's FR-065 has a body read each reported input through the chain's handle; the seal reads the whole record through this spec's contained reads of regular files (FR-063). `needs-011`: the lead reconciles the two (analyze.md). |
| 9 | A job tool's work passes the chain with its own descriptor; its key follows spec 004 | Pass. `version.seal` is `sync-or-job`, and decides before any work by spec 011's FR-011 threshold (FR-050). Its job is started from its own body under its own descriptor, never through `jobs.start` (spec 004, FR-048; spec 011, FR-023), and its result is finalised once through spec 011's finaliser (its FR-062). Its key field is `idempotency_key`, with spec 004's replay and conflict rules. |
| 10 | A refusal is an envelope, first actionable finding first; the chain adds audit and stamp | Pass. FR-052, and the codes in data-model. The storage services return outcomes or findings, and never raise to the tool. |
| 11 | No audit entry is an input to a decision | Pass. FR-053 and FR-062. Staging and the trust in a staged result are judged from the database and the file system, never from `logs/audit/`. |
| 12 | Catalogue entries use the descriptor vocabularies; no writing tool is `gate: unspecified` | Pass. `version.parts` is in the catalogue (`docs/architecture/capabilities.yaml:4395`). Spec 011's B1 adds `version.seal` (its FR-059) and moves the entries to the new vocabulary. |

## Build order and phases

Each block is a label on flat task beads at the tasks step. A block that needs another spec's contract links to
that spec's producer task with `related` and an `external_dependency` note, with a stub swap bead where a stub
is possible (beads ledger rule).

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Rename and legacy read** | 2 | nothing in this spec but the layout; migrate's apply refuses (owner 003-Q4) | None. It merges before any block that seals. |
| **B2. Storage contracts** (first deliverable) | 2 | nothing | None. |
| **B3. State database** (early deliverable for spec 004) | 2 | nothing | The schema registers `objects_index`, `object_uses` and `staged_results` (FR-043: no `leases` table). **Swap**: spec 004 registers `jobs` when its journal lands (its `bhn-3hdo`). |
| **B4. Leases** | removed (ADR-0026) | | The project lock of B5 replaces it (FR-069). The number stays so the other blocks keep theirs. |
| **B5. Paths, bounds, object store, publish and verify** | 2 | B1's layout, B2, B3 | Borrowed-part roots are an empty set. **Swap**: Phase 4 part sourcing supplies them (FR-038). |
| **B6. Staged builds and staged results** | 2 | B2, B5; spec 004's staging rule (M5); spec 011's `digest.py` (M10) | No stub for the digest: a second JCS function would break spec 004's FR-020. The job id is the caller's argument, so no swap is needed. |
| **B7. Seal, labels, main line, baselines and setup** | 2 | B1, B5, B6, B8 | None. The baseline reads the frozen marker, `Records.Product`'s `frozen`, which is on `main` (ledger 003-M1). |
| **B8. Managed ignores** | 2 | B2 | None. B7's setup entry point calls it; spec 009's setup calls that in phase 3 (M9). |
| **B9. Evidence sealed paths and digest keys** | 2 | B1, B2, B5, B6; spec 007 coordination (M8) | None. |
| **B10. The two tools** | consts 2, tools 3 | spec 011 B1 for the consts; spec 004's key scalar for `VersionSealTool`; spec 011 B2 and B3, spec 24 for the tools; B7 | The input and payload models land in B2 without `x-tool`. `VersionPartsTool` goes in once spec 011 B1 merges. `VersionSealTool` and its key go in together, once spec 004's scalar lands too (analyze C6), so no descriptor without its key exists. |

What each block holds:

- **B1**:
  - `ProjectLayout`, and every zone path in the record service, validation, evidence and migrate taken from it
    (bead `bhn-aef`);
  - the `legacy_record` value from the edge's flag evaluation, and prototype bundles under `hw/` read where they
    lie, through B5's contained reads;
  - migrate deprecated (owner 003-Q4): its dry run and rules stay, its apply, `--resume` and `--undo` refuse
    and write nothing, and `docs/contract/record-migration.md` records the future copy rule;
  - the tests and fixtures moved to `design/`, and the contract descriptions and docs that say `hw/`.
- **B2**: the contract changes and new contracts above, with their examples and `docs/contract/versioning.md`
  entries.
- **B3**: `state.py`, with the location, the `BENCHHAND_STATE_DIR` subfolders and their `project` file, the user
  state and cache folders, WAL, the per-table versions, the move-aside of a corrupt file, the unavailable state and the table registry (FR-039
  to FR-043). Files take the default modes (FR-065). The state subfolder is found by name under the state folder
  and SQLite opens the database by path (FR-063).
- **B4**: removed (ADR-0026, FR-046 to FR-048). There is no `leases.py`, token, heartbeat or takeover.
- **B5**:
  - `paths.py` (FR-063) and `bounds.py` (FR-064), the primitives every later service uses: the project anchor
    and the roots of FR-063, with the git and state anchors;
  - the project lock (FR-069), which replaces `fences.py` and the folder fences;
  - `hashing.py`, `objects.py` and `bundles.py` (FR-006 to FR-011, FR-017, FR-018 and FR-032 to FR-036);
  - collection from the manifests, under the project lock, that skips an unreferenced object younger than 24
    hours (FR-035; the pins of research R4 are history, and the link-count guard stays as a safety net, 2026-12-21);
  - `ignore.py`'s TODO removed, with the fixed rule set kept.
- **B6**: `staging.py` (FR-019's build half, FR-022, FR-054, FR-055, FR-061 and FR-062's trust rows), the complete
  mark that spec 004 reads, and the staged-result writer that the check tools call. Beads
  `bhn-l9w`, `bhn-98o` and `bhn-dap` (the build half).
- **B7**: `seal.py`, `labels.py`, `git.py`, `baseline.py`, `setup.py` and `parts.py` (FR-015, FR-016, FR-019's
  seal half, FR-020, FR-021, FR-023, FR-024, FR-037, FR-056 to FR-062, FR-066 to FR-068), with the seal's
  assembly folder, its seal intent, its publish order and recovery (research R6). It includes the kill and race
  tests (SC-007, SC-008, SC-013).
- **B8**: `ignores.py` (FR-026 to FR-031), with `git check-ignore` and `git check-attr` tests. The two managed
  files are written through B5's project anchor (FR-063). The ten-seal and
  clone checks of SC-003 are in the API test.
- **B9**: the evidence reader accepts `.benchhand/sealed/**`. A cited path elsewhere under `.benchhand/` is
  `evidence.scratch_path`, a staged result included. The digest keys are project-relative paths, and prototype
  digests with `hw/` keys still verify (FR-012, FR-013).
- **B10**: the two `const`s, and in phase 3 the two tool bodies, one task each, that map the services' outcomes
  to the payloads and report their inputs (FR-050, FR-051).

**Phase 2 and later.** B1 to B9 and B10's contracts are Phase 2, and the Phase 2 review gate waits on every
Phase 2 task, the Phase 2 swap included. These come later, over this spec, each with its own review gate:

- **Phase 3**:
  - the two tool bodies; spec 24 registers `version.parts` and `version.seal` from `registry.json`;
  - spec 009's `setup` calls B7's storage setup entry point (M9);
  - the `version/*` contracts go to `1.0.0`.
- **Phase 4**:
  - the build and check tools write staged builds and staged results through B6's writers;
  - the docset producer, spec 37 (`bhn-svnu`), publishes `sealed/docsets/<V>/<S>/` through B5 (FR-014);
  - release packaging, spec 36 (`bhn-b4an`), uses B7's presence check and writes `releases/<REV>/` (FR-004,
    FR-037);
  - part sourcing supplies the borrowed-part roots (FR-038), the one Phase 4 swap of this spec;
  - kernel export fixes the STEP timestamp;
  - the `facts` table brings the fingerprint memo, which seal-class work never reads.
- **Phase 4, spec 48** (`bhn-n7f1`): the scratch workspaces build in `.benchhand/work/<unit>/` and record their
  ID block (FR-025).
  `work_units` lands with them.

**Beads enrolled at the tasks step**: `bhn-aef` in B1; `bhn-dap` in B6 and B7; `bhn-l9w` and `bhn-98o` in B6.
`bhn-5qa` is spec 004's, and uses B3. `bhn-1fn` stays outside this spec (Phase 4 supplier import).

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 001 at `33048e74`;
- 004 at `0850387a`;
- 005 at `52f683d2`;
- 006 at `8e1081c7`;
- 007 at `83056673`;
- 008 at `a1da84f1`;
- 009 at `99c500f2`;
- 010 at `260609ab`;
- 011 at `418f1f26`.

No other spec has a plan yet.

**Consistent**:

- Spec 001:
  - FR-043 to FR-046 stage-check `seal` at `layout` and later, and keep building and checking `none`;
  - FR-047 and FR-048 record the frozen marker on a sealed version, which B7 supplies.
- Spec 004:
  - FR-010 gives this spec the file, the override, WAL, schema versioning and the reset rule;
  - FR-019 names `idempotency_key`, and FR-020 uses spec 011's JCS digest;
  - FR-033 spares a folder marked complete;
  - FR-048 refuses seal kinds in `jobs.start`, so `version.seal` starts its own job;
  - A-2 is superseded: ADR-0026 removes the `leases` table (FR-043).
- Spec 006: FR-019 and FR-033 keep every sealed snapshot of the fixtures readable, which the in-memory read of
  sealed history keeps.
- Spec 008: the envelope, `refused` with a next action, the finding and its order.
- Spec 011:
  - FR-017 and FR-059 give `version.seal` access `write`, class `seal`, mode `sync-or-job` and phase 3;
  - FR-045 puts the audit under `.benchhand/logs/`;
  - FR-046 forbids reading it.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | 001 | FR-047 refuses a freeze only when the evidence assessment refuses. It doesn't refuse on absent cited bytes (this spec's FR-037) or an unresolved label collision (FR-024). Spec 001 lists no dependency on this spec, and names no reader of the frozen marker for FR-021's comparison. | A freeze could record a marker on a version that a clone can't check, or on a collided label. | Spec 001 adds a dependency on spec 003. Its freeze refuses on B7's presence check and collision check, and it names the reader that returns the frozen label. |
| M2 | 001 and 003 | Spec 001, FR-044 says a tool that writes a sealed check bundle is class `none`. This spec's FR-055 sends a check of a staged build to staging, and doesn't say that a check of an already sealed version may publish its own bundle. | Two readings of where a check after a seal writes. | This spec states at analyze that a check of a sealed version publishes its own version-bound bundle, class `none`, and spec 001's FR-044 reads "a check of a sealed version". |
| M3 | 003 | The dependency on spec 005 for a part's `rev` is stale: `rev` exists (`contracts/record/part.tsp:19`). | None. | This spec drops it at analyze. |
| M4 | 005 | The profile asks the boolean `flow.profile.storage_results_in_git`, and `Product.storage.results_in_git` stores it (`contracts/record/product.tsp:121`, `:244`). This spec's FR-028 gives the choice three values. | Two records of one choice. | Spec 005 replaces the project-start question with `storage.sealed_binaries` and retires both booleans, with a migrate rule that maps `true` to `git`. That is a major change to `product.tsp`. |
| M5 | 004 | FR-033 names a stale folder `.partial-<PID>` "in the prototype's shape", while FR-038 names it by job id and asks spec 004 to state the rule. US7 scenario 3 of this spec runs garbage collection at job-service start, which spec 004 doesn't say. | Two naming rules, and no caller of the collection. | Spec 004 adopts research R5: `.benchhand/staging/<job-id>/`, `build.json` as the complete mark, and only names that match `JobId` judged. Its start calls B5's collection after the removal. |
| M6 | 004 | FR-026 makes the job contract define the key's form, but no named scalar exists for another contract to reference. | `VersionSealInput` would copy the rule. | Spec 004 publishes the key's form as a named scalar in `contracts/jobs/job.tsp`. |
| M7 | 007 | This spec leaves three things to spec 007: how the ledger cites a carried check (FR-057), whether a gate before the seal reads staged results, and whether a changed checker makes a carried check stale. Spec 007 says none of them. Its validation doesn't report `version.label_collision` either. | The ledger can't cite a carried check. | Spec 007 adds FRs for all four. A staged result stays `evidence.scratch_path` until it is carried. |
| M8 | 007 | B9 changes `record/evidence/reader.py`, `paths.py`, `path_judge.py` and `digest.py`, which spec 007's work also changes. | Merge conflicts, not a contradiction. | B9 owns the path rules only. Spec 007's tasks rebase on it. |
| M9 | 009 | FR-023 reads the main line as "the branch recorded at setup", but spec 009's FR-039 has setup restore the managed files only. | No one records the main line, so every seal in git refuses. | Spec 009's `setup` records the current branch through B7's service when none is recorded (Q2). |
| M10 | 011 | The build digest needs `benchhand_core.middleware.digest`, which spec 011 puts in its B3, and B3 blocks on spec 008's M1. | B6 waits on an unrelated finding change. | Spec 011 lands `digest.py` as its own task, first in B3, not gated on M1. |
| M11 | 011 and 003 | Spec 011, FR-045 writes a no-project audit to `logs/audit/` under `BENCHHAND_STATE_DIR`. This spec's FR-042 says that directory holds one subfolder per project, and names no platform default. | The two uses of one directory aren't stated together. | This spec states at analyze that the directory also holds spec 011's `logs/audit/`, and that project subfolders are hex. Spec 009, which owns the user directories, names the platform default. |
| M12 | 010 | A-14 lists "spec 003, for `artifact-placement`". This spec puts `artifact-placement` out of scope. | Neither spec decides it. | Spec 010 names the owner instead (the catalogue's open question stays blocking), tied to Q3. |
| M13 | design plan and catalogue | The Phase 2 bullet and the `version-snapshots` purpose say the snapshots honour "the project ignore rules (bead `benchhand-3fc`)". The spec's assumption is one fixed rule set (FR-017). | The docs disagree with the signed-off spec. | B5's doc task changes `docs/design-plan.md` Phase 2 and `docs/architecture/capabilities.yaml` to the fixed rule set, and removes the TODO in `record/ignore.py`. |
| M14 | record migration contract | Apply edits `hw/` in place (`docs/contract/record-migration.md`, "Dry run and apply"). FR-002 forbids every write under `hw/`. | B1 can't meet FR-002 for migrate. | Q4. B1 updates the contract page with the answer. |

**Status at analyze** (the ledger's line for each item names the commit that applied it):

- M1: spec 001 applies it (ledger 003-M1). The reader of the frozen marker is this spec's, in B7's baseline.
- M2: this spec's FR-067 (ledger 003-M2).
- M3: done here; the Assumptions name `rev` as existing.
- M4: spec 005 retires the booleans (ledger 005-M4 and 003-M4).
- M5: spec 004 adopted research R5 (its `bhn-mol-zg6.1`). Its start doesn't run collection; this spec runs it
  (FR-068).
- M6: spec 004's `IdempotencyKey` scalar, bead `bhn-vtvb`.
- M7 and M8: spec 007, done at `b3fd5e6a` and `24ec4469`.
- M9: spec 009, done at `1c5a9e04`, over FR-066's Phase 2 entry point.
- M10: spec 011, done at `95509e6b`.
- M11: FR-042 here, and spec 011 at `95509e6b`.
- M12: spec 010, done at `e064cf9e`.
- M13: B5's hashing task changes both docs.
- M14: owner answer 003-Q4, FR-002.

## Constitution Check (after design)

| Principle | Result | What the design added |
| --- | --- | --- |
| I | Pass | No new CLI path. Setup reaches the managed files through spec 009. |
| II | Pass | Two changed and four new contracts, generated everywhere else. The changes to spec 004's and spec 005's contracts go through those specs. |
| III | Justified | The `ObjectStore` protocol is the swap point for a Phase 4 `store` provider (research R14). |
| IV | Pass | The seal's step 1 checks the tool rules only. The stage check stays in the chain. |
| V | Pass | `version.bytes_absent` is not assessed. Carried and uncarried results are both listed. Every refusal has a next action. |
| VI | Pass | Publish by rename keeps bundles immutable and labels unique without the database (research R2). The link-count guard and the manifest roots keep every cited object (research R4). |
| VII | Not applicable | |
| VIII | Pass | The oracle cases of research R15. |
| IX | Pass | Real folders, links, SQLite, git and processes. No mock of the file system. |
| X | Pass | Project-relative paths in every manifest and claim. SPDX headers on every new file. |
| Constraints | Pass | One-argument context values keep `PLR0913`. Each seal step is its own function for `C901` and `PLR0915`. |

## Questions for the owner, answered

The plan asked four questions. The answers came on 2026-11-28, and spec.md's Clarifications record them.

1. **Q1, label collisions after a merge (FR-024).** Owner: the user deletes the losing claim in git, and the
   other seal stands (the plan's option a). Each seal writes a label claim beside its version folder, named by
   the label and its version digest's prefix, so that a merge keeps both claims (research R9).
2. **Q2, where the main line is recorded (FR-023).** Lead decision 003-Q2: `design/product.yaml`,
   `storage.main_line`, written at setup (option a). It is tracked, so every clone agrees.
3. **Q3, the object store under constitution III.** Owner: a core service behind the `ObjectStore` protocol,
   recorded as a justified exception in Complexity Tracking (option a).
4. **Q4, migrate's apply under FR-002.** Owner: migrate is deprecated, and nothing is built for it now. A
   future apply copies `hw/` to `design/` and leaves `hw/` untouched. B1 keeps the dry run and the rules,
   makes apply, `--resume` and `--undo` refuse, and records the future rule in the contract page. No lease and
   no moved lock are built for migrate.

## Extension hooks

`.specify/extensions.yml` registers no `before_plan` hook. It registers four `after_plan` hooks, all optional:
`speckit.agent-context.update`, `speckit.critique.run`, `speckit.refine.status` and
`speckit.security-review.plan`. None was run. To run one: `/speckit.agent-context.update`,
`/speckit.critique.run`, `/speckit.refine.status` or `/speckit.security-review.plan`.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| The object store is a core service behind the `ObjectStore` protocol (constitution III) | Phase 2's freeze needs sealed versions with their binaries, and the provider runtime is Phase 4. ADR-0023 makes the store per project and hard-linked into the sealed bundles. The `ObjectStore` protocol is the swap point. | A provider in Phase 2 would pull the Phase 4 provider runtime forward. Leaving the store out would leave versions without binaries. |
| A label claim file beside each version folder (owner answer 003-Q1) | FR-024 must name both seals after a merge, and git keeps only one `manifest.json` at a path. | Reading git's conflict stages works only until the conflict is resolved. |
| The seal's own assembly folder, `.seal-<pid>-<identity>` | A sync seal has no job id, so spec 004's start-up removal can't judge its folder. | Giving every sync seal a job would journal work that isn't a job. |
