<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Kernel contract

Decisions: [ADR-0006](../adr/0006-providers-everywhere.md), [ADR-0013](../adr/0013-provider-protocol.md), [ADR-0017](../adr/0017-contracts.md), [ADR-0026](../adr/0026-threat-model.md). Sources: [spec 016](../../specs/016-build-kernel-interface/spec.md), its [plan](../../specs/016-build-kernel-interface/plan.md), its [research](../../specs/016-build-kernel-interface/research.md) and its [data model](../../specs/016-build-kernel-interface/data-model.md). The protocol side of the hooks is in [the provider protocol](provider-protocol.md#4-hooks).

This page states the rules of the build kernel interface that a schema can't hold. The shapes are in the generated references, and this page copies none of their fields:

| Contract | Reference | What it holds |
|---|---|---|
| `provider/protocol` | [protocol](generated/provider/protocol.md) | The params and results of `kernel/build`, `kernel/export` and `kernel/inspect` |
| `record/part-build` | [part-build](generated/record/part-build.md) | `PartBuildRecord`, one part's build record |
| `store/features` | [features](generated/store/features.md) | `FeaturesDocument`, a part's `features.json` from its `drawing_features` hook, and the hook's result |
| `kernel/settings` | [settings](generated/kernel/settings.md) | `KernelSettings`, the `kernel` table of `benchhand.toml` |
| `model/build` | [build](generated/model/build.md) | The `model.build` tool |
| `model/export` | [export](generated/model/export.md) | The `model.export` tool |
| `model/inspect` | [inspect](generated/model/inspect.md) | The five inspect tools |
| `model/diff` | [diff](generated/model/diff.md) | The `model.diff` tool and `VersionDiffResult` |
| `sdk/describe` | [describe](generated/sdk/describe.md) | The `sdk.describe` tool |
| `kernel/build-jobs` | [build-jobs](generated/kernel/build-jobs.md) | A build's child job inputs, their result and the two private descriptors |
| `jobs/job` | [job](generated/jobs/job.md) | The three build kinds in `OwnToolJobKind` |

Code paths below are under `packages/benchhand-core/src/benchhand_core/`. The build coordinator, which runs the parent build and its children, isn't built yet. Until it lands, the rules for the parent build and the slots describe the contract, not the running code.

## The hooks and their coverage

benchhand ships two providers of kind `kernel`, `kernel-cadquery` and `kernel-build123d`. Each runs in its own environment, and the two never share a process (FR-006). Each declares three hooks:

- `kernel/build` runs part scripts and writes their geometry, at one of the two stages below.
- `kernel/export` writes STL and 3MF files from a version's verified geometry.
- `kernel/inspect` measures that geometry: a distance, a section, mass properties, interference, a static inspection and a diff.

The host sends `kernel/export` and `kernel/inspect` the version's geometry, which it resolved once: a sealed version through spec 003's reader and its record snapshot, or a staged build by its job id (FR-065). The five inspect tools (`model.measure`, `model.section`, `model.mass_props`, `model.interference` and `model.inspect`) give the provider's measured values as their payload and write nothing to the record. `model.export` keeps the provider's verified STL and 3MF under `.benchhand/exports/<version>/` for each file whose mesh check passes, and never writes into the record, staging or `.benchhand/sealed/`. The host asks `kernel-build123d` first and `kernel-cadquery` when that isn't listed: both read every part as STEP.

A staged build's declarations and placements come from the working record only while the record files they read hash as the build read them; `model.interference` of a staged build whose `assembly.yaml` or a `part.yaml` changed since, or that read none, is refused with `kernel.placements_moved`. `model.inspect` gives a part whose declared process has no process checks a `process_checks` entry, `not_applicable` with its reason, from the version's record (FR-038). Each of those record files is read once, and the document used is parsed from the bytes hashed. An export file that is empty is never kept (`kernel.export_empty`): 0 bytes, a binary STL whose triangle count is 0 or whose length isn't 84 + 50 bytes a triangle, or a 3MF whose related model, parsed as XML, holds no mesh triangle. Before it sends anything, each kernel tool estimates its work from metadata, the files' sizes and the request's counts (spec 011 FR-011), before the bulk reads it weighs: a sealed version before the host hashes its files, a STEP query before the file is read. Over 30 s the call is refused with `kernel.job_required`, because no job service runs yet (bhn-3ca0.1); an interference's explicit pairs are checked first, so a malformed one gets `kernel.query_invalid`. A call under the estimate still ends at 30 s: the host cancels a provider still working then, and the call ends with `infra.provider.timeout`.

Every hook result states its coverage. A missing hook, or a missing provider, gives UNKNOWN and never PASS (FR-004). A provider measures and never judges the record.

## The build stages

A `kernel/build` request is at one stage, `parts` or `assemble`.

- **`parts`** builds the parts one provider owns, each in its own worker. The result holds one part result per requested part, in request order. A failed part names its model file and line (FR-002, FR-003). A build sends one `parts` request to each kernel provider that has parts to build, and none to a provider with nothing to build (FR-057).
- **`assemble`** writes each exported model's product and scene files from the trees and from the verified geometry of every part a leaf names (FR-021, FR-058). That geometry is each part's STEP and GLB with their sha256: the host's verified copies for a built part, or the stored outputs for a reused one. A tree may mix parts that either kernel built and parts reused from storage. The provider hashes the bytes it reads, uses only those bytes, and fails the request on a mismatch with `kernel.geometry_mismatch`. One `assemble` request runs after every part is built or reused.

The provider that assembles is a fixed function of the kernels the record uses, so the same inputs give the same bytes: the only kernel when there is one, and `kernel-build123d` when there are both.

## The environment lock

Every build writes `env/lock.txt`, and a part-cache hit never stands in for it. It holds one section for each provider that ran for the build, sorted by provider name. A section gives the provider's environment key, its interpreter and platform, and its resolved set with every wheel hash, sorted by name and marker. Each requirement is in the requirement form of `uv export`, with its source (an index, a find-links location or a direct URL) left out. So a distribution from a direct URL is its bare name and its hashes, and the file is a redacted inventory of what ran, not a lock to install from. The text holds nothing of the build or the host, so two builds of one version in one environment give the same bytes, and a changed lock or key gives other bytes.

Each environment comes from what produced the outputs, never from a lookup at the end of the build:

- A provider that a request was dispatched to has the environment the host built and launched its process in. That is its key and the resolved set the builder installed, after any placeholder pin took a workspace or release wheel. It counts whatever its reply, a timeout included. A request that started no process doesn't count.
- A provider of a reused part has the key bound to that part, its receipt row's `key_document.runtime_key`, with the environment that key was computed from before any stage was sent. The print exporter of a reused part's print files has the key `key_document.exporter` holds, with the environment of the preflight answer it was computed from. A provider both dispatched and reused must have been launched in that key's environment.

A provider whose environment can't be established that way leaves the role `output.missing` and gives `build.environment_unlocked`, naming the provider and why. Examples are a `system` provider, one launched in two environments, one launched in another environment than its reused parts are bound to, and one the build credited with no record. A lock without that environment would record less than the build ran in. A build with no launch record, as one run without a provider host, has no lock and no such error. Code: `kernel/build_lock.py`.

A section's interpreter line is the exact Python version of a `uv` environment. For a `freecad` environment built from a lock, it is FreeCAD's version with its Python's ABI tag, such as `FreeCAD 1.1.4 (cp311)`, and the platform is the wheel platform its key holds.

A part is bound and stored only under the key of the environment it was built in. A preflight answer that still holds a placeholder pin (the unpublished sha256 or version a host fills with a workspace or release wheel before it builds) gives no runtime key. So nothing is keyed, stored or reused under that answer, and the build reports `kernel.reuse_unkeyed`. The part's inline header and its staged source are still checked, as for a keyed part: source checks never depend on cache eligibility. A part whose provider the host launched in another environment than its key's runtime key names is bound and stored under no key, with `cache.store_failed`. Code: `kernel/keys.py`, `kernel/reuse.py`.

Known gaps (M4.3a):

- A build whose lock is withheld fails `outputs_present`, and its receipt doesn't list `env/lock.txt`. `jobs.status`, `jobs.result` and a same-key replay still report the job as completed: their evidence reader checks the files the receipt lists, not that it lists the lock. Under design §2, attach classifies a failed build. Attach must not take a valid receipt alone as proof that a build is complete.
- A files-only `freecad` environment, one with pinned files and no lock, has no interpreter, so its section has no interpreter or platform line.

## The per-face GLB

Each part's GLB holds one glTF primitive per B-rep face, plus an edge layer: a second node with one `LINES` primitive per B-rep edge. Every node's mesh exists and has at least one primitive (FR-023; research R7). The part's `PartBuildRecord` names the face count and the edge layer's node index for the viewer. The build checks that each GLB depicts the STEP shape it is placed for (FR-024). A disagreement fails the part with `kernel.glb_disagrees`. An agreement that abstains passes the part with `kernel.agreement_unknown`, and no later step may credit it as agreement.

## The reuse rule

A build builds again only the parts whose inputs changed (FR-020). `kernel/keys.py` holds the two keys:

- A part's key covers the request it is built from, without its output paths, and the sha256 of each file of its part folder. It also covers the pinned font's sha256 when the part has text, and its runtime.
- An FDM part whose entry holds print files also keys their exporter: `kernel-build123d`, which exports every part's print pair whatever kernel built it, and that provider's environment key (`store/part-key` `exporter`). A change to the build123d environment alone gives such a part a miss and a fresh export. With no exporter key, or one from an answer that still pins a placeholder, no such part is keyed, stored or reused. A part's entry stores its print files only when the host reports that it launched their export in the environment the key names; otherwise the part isn't stored and its row names no key. A part with no exporter key still has its inline header and its staged source checked. Code: `kernel/part_key.py`, `kernel/reuse.py`, `kernel/build_job.py`.
- An assembly's key covers the trees, the STEP and GLB sha256 of every leaf's geometry, and the runtime of the provider that assembles (FR-058).

The runtime input of both keys is spec 010's environment key of the provider that builds or assembles (010 FR-030), which the host gives before it starts that provider. Spec 016 computes no copy of it (FR-059). A stored part or assembly stands in for a build only when all three of these hold:

- that environment key names the provider's code as a distribution with its wheel sha256, and the manifest's launch command is that distribution's own entry point, `python -m <module>` with nothing after it. The key holds no launch command, so a script launcher, `-c`, another module or an extra argument over the same pin keys nothing. The pin's marker must apply to the target, the host must run the launch with the project root kept off the import path (`PYTHONSAFEPATH=1`, Python 3.11 or later), and the distribution's installed files (its `RECORD`, else `top_level.txt`) must list the module. A preflight reads those files only from an environment that is already built. On a cold build the launch checks them, and a launch that fails reports no environment, so nothing it builds is stored. Out of scope under ADR-0026 (supply chain and environment tampering): a `.pth` hook in the environment, and another distribution that deliberately installs the same module;
- the key matches;
- the stored outputs still hash to their names.

The code digest a running provider reports in its `initialize` reply is provenance and never part of a key. An absent digest, or one that only the provider reports, never counts as a match.

When no environment key covers a provider's code, every part and assembly of that provider is built again, and the build reports `kernel.reuse_unkeyed` once with the provider's name. A part whose staged `part.toml` selects another model than the request the build pinned has no key either: the build reports `kernel.reuse_unkeyed` with its part number, sends the pinned request and stores nothing under a key. The key comes from spec 010's preflight accessor, `ProviderHost.preflight`; a provider it refuses has no key. No build reuses a part yet: M3.9 puts the part cache (design-v8.7 §9) into the build job.

## The child jobs and their admission

Every `model.build` runs as one spec 004 job, the parent build, of kind `model/build`. Its coordinator starts one `kernel/build_parts` child per kernel provider with parts to build, then one `kernel/build_assemble` child (FR-057). Each child is one request on one provider connection (010 FR-047). The parent aggregates the children's progress, cancels every active child when it is cancelled, and writes staging only after every child has finished and succeeded.

Admission follows spec 004's own-tool rule, not a separate admission context (FR-061; research R16):

- The three kinds are members of `OwnToolJobKind`, as `version/seal` is. `jobs.start` refuses each with `jobs.kind_requires_own_tool`, and journals nothing.
- Only the `model.build` body starts a parent, and only a running parent's coordinator starts its children. `kernel/jobs.py` builds each start. A parent's journaled arguments are the `model.build` call's own, and a child's are its generated input, so the journal holds no admission field.
- Before a child starts, `kernel/jobs.py` checks that its input is its kind's stage, that its input names the coordinator's own parent, that this parent is a running `model/build` job of this server, and that its work's provider is the one its input names. A mismatch is `kernel.build_job_mismatch`. Work for a provider other than the two kernel providers is `jobs.provider_not_approved`. Both are refused before anything is journaled.
- Each kind's tool is the kind with `/` read as `.`. The child kinds name the private descriptors `kernel.build_parts` and `kernel.build_assemble`. These are generated into the internal tool registry, `benchhand_contracts/internal_tools/`, which only the coordinator's chain loads. No surface's view holds them, and a surface call that names one gets `chain.dispatch.unknown_tool` (FR-060).
- A child's payload names each verified artifact by its part or model, its role, its sha256 and its size, never by a path. The host keeps the verified copies for the coordinator, so `jobs.result` on a child is diagnostics only.
- The server that starts a parent owns it and its children. After a restart, each one answers `interrupted`, spec 004 removes the staging folder that has no `build.json`, and the next action of each is the parent's `model.build` call with its original arguments. A child records that call as its recovery action at start, read from the parent's own row, and answers it once interrupted instead of its private tool.

## The job slots a build needs

A build that can't get a job slot fails at once (FR-062). The parts children run at the same time, and the assembly child starts after they end. So a build holds at most one slot for the parent and one for each kernel with parts to build:

| Build | Slots at once |
|---|---|
| Every part and the assembly reused | 1, the parent alone |
| One kernel | 2: the parent and its one parts child, then the parent and the assembly child |
| Two kernels | 3: the parent and both parts children, then the parent and the assembly child |

Spec 004 bounds the running jobs of one service with `jobs.max_running_jobs`, default 8 (004 FR-055). When it refuses a child with `jobs.too_many_running`, the parent cancels its other children, fails at once with that refusal, and writes nothing to staging. So a two-kernel build needs `jobs.max_running_jobs` of at least 3 with no other job running, and a one-kernel build at least 2.

## The fixed caps

ADR-0026 makes these caps fixed constants, so no setting changes them:

- **Diagnostics (FR-066).** Each part runs with its own scratch folder, `outDir/scratch/<pn>/`, as its worker's working directory, and the provider removes it before it replies. A worker's stdout and stderr never reach the protocol stream. The provider keeps at most 64 KiB of them per part, with each line cut at 4 KiB, and forwards them to the job log under the part number.
- **Workers (FR-067).** One server runs at most as many kernel workers at once as it has CPUs, and never more than 16, across every kernel request of every job. The limit `kernel.build_workers` and a request's `workers` value are preferences inside that bound. Each request gets at least one worker and at most its value, and a request that gets none waits in arrival order within its own deadline. The diff's voxel fallback runs on at most 2^24 cells per part. A part whose fallback doesn't fit is `unknown`, with the reason `budget`.
- **Outputs (FR-069).** The host makes every output destination of a kernel request under a fresh request output root before dispatch, and refuses a destination outside that root, or one that two outputs share. At the reply it matches each expected output to exactly one verified artifact. It refuses a reply that advertises a file over 1 GiB, or over 4 GiB for the request, before it copies any of them.
- **Inputs (FR-070).** A provider reads each input file that comes with a digest once, as a copy of at most 1 GiB, and uses only the bytes it hashed. These inputs are stored geometry, an external STEP and the pinned font. A missing, unreadable, non-regular, oversized or mismatched input gives `kernel.input_missing`, `kernel.input_unreadable`, `kernel.input_too_large` or `kernel.geometry_mismatch`. A part request's `sources` are read the same way: the model and each file below its folder and `lib/`, which the provider checks and copies below the part's scratch folder, and the model runs from its copy. A source file that is missing or mismatched fails the part with `kernel.source_changed` (bead bhn-zr467). A worker builds one part after another in one interpreter, so after each part it restores `sys.path` and drops every module the part loaded from below the project, the staged source folder or the part's scratch folder. Two parts that import a same-named sibling helper each get their own. The part's key lists exactly the `sources` the request sends, the saved version's files, so a file that was only staged never enters a key. A model that imports the live project through an explicit absolute path reads bytes no one checked. ADR-0026 puts that deliberate escape out of scope.

## The publication point

A staged build becomes complete at one point: spec 003's writer writes `build.json`, last, under the project lock (FR-071). The coordinator checks for an accepted cancel under that lock just before it writes `build.json`. A cancel accepted before then leaves no `build.json`, and the parent ends `cancelled`. Once `build.json` is written the parent ends `succeeded`, and a later cancel doesn't claim it stopped the build. A server that dies after that point and before the job's final write leaves a complete staged build that stays sealable, and the job answers `interrupted`. A disk error in the staging write fails the parent and leaves no `build.json`.

## Where `model.export` writes

`model.export` resolves the named version once, a sealed version from spec 003's snapshot or a staged build by its job id, and sends the provider that version's verified geometry (FR-065). The server writes the verified STL and 3MF files under `.benchhand/exports/<version>/`. These files are machine data that no evidence credits. `model.export` writes nothing into the record, into staging or into `.benchhand/sealed/`.
