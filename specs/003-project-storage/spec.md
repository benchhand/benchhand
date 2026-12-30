<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: Project storage

**Feature Branch**: `specs/003-project-storage`

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "Platform spec 18 of the owner's list, Project storage. It builds the layout of
ADR-0023: the authored record in `design/`, the machine data in `.benchhand/`, and the deliverables in
`releases/<REV>/`. It covers the `version-snapshots`, `state-database`, `managed-ignores` and `object-store`
capabilities, the project lock that replaces the `run-leases` capability (ADR-0026), the storage side of
`scratch-workspaces`, and the storage boundary of
`shared-parts`."

The prototype keeps the authored record and everything the machine writes in one `hw/` tree. A listing of
the whole tree is about 28 times the size of a listing of the authored files, so agents pay for the mix on
every search. The prototype also ignores its sealed versions in git, so a fresh clone can't verify a freeze.
The owner decided the layout on 2026-11-27. This spec turns that decision into testable requirements.

Actors:

- **The user** reviews the authored record, commits the project to git, and hands over the deliverables.
- **The agent** writes the authored record, builds, checks and seals through benchhand's tools.
- **A reviewer** reads a project's history in git, including the sealed text of every version.
- **A maintainer** of benchhand writes the services that build and read the layout.

## Clarifications

### Session 2026-11-28

- Q: Where is a finished job's result kept once the per-job files go? → A: It stays the file the job wrote,
  and the journal holds its path. If the file is gone, the answer names the re-run call (spec 004). The
  version store names staging folders by job id, and the job service removes stale ones when it starts.
- Q: Do leases replace the migrate lock files? → A: _Superseded: ADR-0026 removes the leases, and migrate builds no lock (Plan Q4 below)._ A lease replaces the migrate owner file. The recovery
  lock stays a file, moved to `.benchhand/migrate-backups/`.
- Q: Are sealed binaries ignored by git by default, and where is the choice recorded? → A: Ignored by
  default, recorded as a project setting in `design/`.
- Q: How does one `BENCHHAND_STATE_DIR` hold several projects? → A: One subfolder per project, named by a
  hash of the project's path, with a file that records the path.
- Q: How is the main line detected? → A: It is the branch recorded at setup. A project outside git is always
  on the main line. Sealing on any other branch is refused.
- Q: Which tool seals a version? → A: A separate `version.seal`, a write tool that is stage-checked as a seal.
  It snapshots the record and the latest build outputs into `.benchhand/sealed/versions/<V>/`. A build writes
  only to staging, and checks before a seal cite the staged build. This spec adds the staged build's identity,
  carry-forward of its checks, and the cleanup of staging after a seal (FR-054 to FR-058).

### Owner and lead answers after the plan, 2026-11-28

- Label collisions (plan Q1), owner: the user deletes the losing claim in git, and the other seal stands.
  benchhand is built for one person for now, not for several users.
- Where the main line is recorded (plan Q2), lead: `design/product.yaml` `storage.main_line`, written at setup,
  so every clone agrees.
- The object store (plan Q3), owner: a core service, recorded as a justified exception to constitution III.
- Migrate (plan Q4), owner: migrate is deprecated, and nothing is built for it now. A future migrate apply copies
  `hw/` to `design/` and leaves `hw/` untouched. This replaces the second clarify answer above: no lease and no
  moved lock are built for migrate (FR-002, FR-045, FR-049).

### Session 2026-12-06 (ADR-0026)

- Q: Which defences does storage keep? → A: [ADR-0026](../../docs/adr/0026-threat-model.md) sets the threat model: honest mistakes, crashes, bugs and ordinary concurrent edits. Storage keeps atomic writes, one project lock, containment of named paths and reads of regular files up to fixed caps. It drops the held-folder walks, identity and mode checks, the run leases, the object pins, the folder fences and the settings-driven budgets. The requirements below carry the change. FR-046 to FR-048 and FR-070 are removed, and their numbers stay.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The authored record holds only what people write (Priority: P1)

The user and the agent find the authored record in `design/`, with nothing generated in it. Everything
benchhand writes goes under `.benchhand/`, and the deliverables go under `releases/<REV>/`. A prototype
record under `hw/` still reads, and its sealed history stays where it is.

**Why this priority**: Every other part of the layout depends on these three zones. The rename has to land
before any version is sealed in the new layout. Once versions are sealed, every sealed path would have to
stay readable in two places.

**Independent Test**: Build, check and seal a copy of the public lamp-arm fixture several times. List
`design/` before and after. Then open a prototype record under `hw/` with the `record-migration` flag on.

**Acceptance Scenarios**:

1. **Given** a project with an authored record, **When** the agent builds, checks and seals it three times,
   **Then** `design/` holds the same files as before, and every new file is under `.benchhand/`.
2. **Given** any benchhand tool or service, **When** it writes, **Then** it writes nothing under `hw/`.
3. **Given** a prototype record under `hw/` with sealed versions and the `record-migration` flag on,
   **When** benchhand reads it, **Then** the sealed history verifies where it lies and no byte under
   `hw/versions/`, `hw/checks/` or `hw/releases/` changes.

---

### User Story 2 - Seal a version and verify it later (Priority: P1)

A build writes only to staging, as a staged build with its own identity, and checks run against it. The agent
then seals a version `vN` with `version.seal`: a snapshot of the whole authored record and the latest staged
build, which takes the build's check results with it. Later, any session verifies that version against its
seal, even after the record and the rules have moved on. The freeze and the `--since-version` baselines
compare against sealed versions only.

**Why this priority**: The design freeze (spec 001) and every drift comparison need a version that can't
change. Without one, a freeze means nothing.

**Independent Test**: Build, check the staged build, and seal. Then change the record and verify the version.
Plant OS junk in the record and in the sealed folder. Change a sealed byte. Edit the record between the build
and the seal.

**Acceptance Scenarios**:

1. **Given** a staged build, **When** the agent seals, **Then** `.benchhand/sealed/versions/<V>/` holds the
   record snapshot, the build's text outputs and links to its binaries. Its manifest lists the sha256 of
   every file and the staged build's digest.
2. **Given** two checks of the latest staged build and one of an older build, **When** the agent seals,
   **Then** the two are sealed byte for byte under the new version. The result lists the third as not
   carried.
3. **Given** a sealed version, **When** the record and the rules change and the version is verified,
   **Then** it verifies against its own sealed bytes, and the successor change validates under the
   current rules.
4. **Given** a `.DS_Store` file in the record, **When** the record is sealed, **Then** the snapshot leaves it
   out. **Given** a `.DS_Store` file written into a sealed folder afterwards, **When** the version is
   verified, **Then** it still verifies.
5. **Given** a sealed file whose bytes changed, **When** the version is verified, **Then** verification
   names the file as changed.
6. **Given** a record file edited after the build or while the seal runs, **When** the seal would publish,
   **Then** it is refused. The refusal names each changed path and the record root, and its next action is a
   rebuild.
7. **Given** a successful seal, **When** it ends, **Then** the sealed staged build and every older one are
   gone. Every object that the version cites is still in the object store.
8. **Given** a project with no freeze, **When** the agent compares the record with the freeze, **Then** the
   result says that no freeze exists, and reports no drift against the latest build.
9. **Given** a seal killed after its version folder is published and before its carried checks and cleanup
   finish, **When** the next seal starts, **Then** it completes the carried checks and the cleanup first, and
   no reader ever saw a partial version folder.

---

### User Story 3 - Sealed text goes into git without touching the user's git rules (Priority: P1)

The user commits the project. The sealed text of every version goes into git, so a fresh clone can verify a
freeze. Machine-local data stays out. The sealed binaries follow the project's storage choice. The user's own
ignore rules stay as the user wrote them.

**Why this priority**: The prototype ignored its sealed versions, so a clone couldn't verify a freeze. The
sealed text is small: in the storage study, tracking it grew the git pack by 56 KiB or less per version.

**Independent Test**: Run setup and several seals in a git repository with a hand-written top-level
`.gitignore`. Check what `git status` offers to commit. Clone the repository and verify every version.

**Acceptance Scenarios**:

1. **Given** a project in git with the default storage choice, **When** setup runs and two versions are
   sealed, **Then** git offers only the sealed text, every file of each version's record snapshot and the two
   managed files under `.benchhand/`.
2. **Given** a hand-written top-level `.gitignore`, **When** setup and every seal run, **Then** it stays
   byte-identical.
3. **Given** the default storage choice, **When** the project is cloned, **Then** every version's text and
   record snapshot verify, including a supplier STEP in the record, and each generated binary whose bytes are
   absent is reported as not assessed.
4. **Given** a managed file that someone edited by hand, **When** the next seal runs, **Then** the file is
   restored to its managed content and the restore is reported.

---

### User Story 4 - Evidence and the acceptance digest find sealed paths (Priority: P2)

The evidence service reads the sealed bundles under `.benchhand/sealed/`: versions, checks, analysis,
motion, drawings, renders, captures, concept and docsets. A path elsewhere under `.benchhand/` is scratch and
never counts as sealed evidence. The acceptance digest names artifacts by their project-relative paths.

**Why this priority**: On `main` the evidence reader accepts a bundle only under `hw/`. Every check result and
freeze in the new layout depends on this change.

**Independent Test**: Cite a sealed check bundle under `.benchhand/sealed/checks/`, then a file under
`.benchhand/work/`, in the evidence ledger, and run the evidence assessment.

**Acceptance Scenarios**:

1. **Given** a ledger entry citing a sealed bundle under `.benchhand/sealed/checks/<V>/<S>/`, **When** the
   evidence is assessed, **Then** the bundle is verified and credited.
2. **Given** a ledger entry citing a file under `.benchhand/work/` or `.benchhand/logs/`, **When** the
   evidence is assessed, **Then** it is reported as scratch and not credited.
3. **Given** a prototype digest with `hw/` paths and the `record-migration` flag on, **When** it is
   verified, **Then** it verifies.

---

### User Story 5 - Each binary is stored once and kept while anything cites it (Priority: P2)

Every binary output is stored once, named by its sha256, and linked into each sealed bundle that holds it.
Garbage collection frees what nothing cites and never frees what something does. Copying the project folder
copies everything.

**Why this priority**: Plain git packs the binaries well, but a per-version copy on disk and in LFS costs
megabytes for each one-part edit, by the storage study's estimate. Collecting a cited object would break a
seal.

**Independent Test**: Seal three versions that share byte-identical binaries. Count the objects. Remove one
version's references, run garbage collection, and verify every remaining version.

**Acceptance Scenarios**:

1. **Given** three versions with the same STL bytes, **When** they are sealed, **Then** the object store holds
   that STL once and each version verifies.
2. **Given** an object that no sealed manifest, staging folder or borrowed part cites, and that is older
   than 24 hours, **When** garbage collection runs, **Then** the object is removed.
3. **Given** an object that a sealed manifest cites, **When** garbage collection runs with the object index
   deleted, **Then** the object is kept.
4. **Given** a freeze on a version whose cited binary is absent, **When** the freeze is attempted, **Then**
   it is refused and the refusal names the absent artifact.

---

### User Story 6 - Deleting the state database costs time, never correctness (Priority: P2)

benchhand keeps derivable and disposable state, and the job journal, in one database file. The user can delete
it, or move it off a sync folder, and lose no sealed version, decision or log.

**Why this priority**: A database on a sync folder or a container bind mount can be torn. The design is safe
only if no table holds the only copy of a sealed version, a record file, a decision or a log.

**Independent Test**: Seal versions, delete the database file, and run validate, verify and a build. Then
corrupt the file and start again. Then set `BENCHHAND_STATE_DIR` for two projects.

**Acceptance Scenarios**:

1. **Given** a project with sealed versions, decisions and logs, **When** the database file is deleted and the
   next tool that doesn't need the job journal runs, **Then** every version verifies, every decision reads
   back, and the tool succeeds. A keyed job start needs the journal and is refused until it is available
   again (spec 004), and the jobs the file held are lost.
2. **Given** a corrupt database file, **When** benchhand opens it, **Then** it moves the file aside with its
   `-wal` and `-shm`, starts a fresh database and reports `state.reset`, naming the kept copy, with no crash.
   **Given** a disposable table whose version differs, **When** benchhand opens the file, **Then** it drops and
   recreates only that table.
3. **Given** `BENCHHAND_STATE_DIR` set for two projects, **When** both run, **Then** the directory holds one
   subfolder for each project, each recording its project's path. Neither project writes a state database
   inside its own folder, and neither reads the other's state. Each still has its own result-handle cache,
   `.benchhand/cache/handles.sqlite`, which the variable doesn't move.

---

### User Story 7 - One project lock, and recovery after a kill (Priority: P2)

Only one process publishes at a time, under one project lock. When a process dies, the lock ends with it, the
next start finds its leftover work and collects it, and nothing blocks on a dead process.

**Why this priority**: In the prototype a killed build left its staging folder behind for good, and the
store's garbage collection refused to run until someone deleted it by hand (IR-202).

**Independent Test**: Start two seals of one project at once. Kill a build mid-run and start the service
again.

**Acceptance Scenarios**:

1. **Given** a seal that holds the project lock, **When** a second process asks to seal, **Then** it waits up
   to 10 seconds and is then refused with `storage.busy`.
2. **Given** a process that held the project lock and was killed, **When** another process asks for it,
   **Then** it gets the lock at once, because the lock ended with the process.
3. **Given** a build killed while staging its version, **When** garbage collection next runs, through the next
   seal or the library entry point (FR-068), **Then** the latest version is unchanged and the collection runs
   without being blocked by the leftover folder. The job service's start removes that folder on its own
   (spec 004).
4. **Given** a staging folder of a job that is still running, **When** a collection runs, **Then** that folder
   and every object it links are kept.

---

### User Story 8 - Versions are sealed on the main line, and merges can't hide a collision (Priority: P3)

Versions are sealed only on the project's main line. A parallel work unit builds in its own scratch copy and
delivers its parts back. When a merge brings two different seals of the same label, benchhand reports it.

**Why this priority**: Two branches that each seal `v4` would give two different histories for one label.
It matters once several sessions or work units run in parallel, which comes after the first freeze.

**Independent Test**: Seal on the main line, then try to seal on another branch. Make two clones that each
seal the same label, merge them, and validate.

**Acceptance Scenarios**:

1. **Given** a project in git on a branch other than the one recorded at setup, **When** the agent seals,
   **Then** the seal is refused and the refusal names the recorded branch. **Given** a project outside git,
   **When** the agent seals, **Then** the seal is allowed.
2. **Given** two clones that each sealed `v4` with different content, **When** they are merged and
   validation runs, **Then** validation reports the collision and names both seals. The next seal or freeze
   is refused until the collision is resolved.
3. **Given** a work unit, **When** it builds, **Then** it builds in `.benchhand/work/<unit>/`, seals nothing,
   and its folder records its reserved record-ID block.

---

### Edge Cases

- The record is not in git. Sealing and verifying give the same snapshot as in git, and the managed files
  are written but have no effect.
- The user's global git excludes ignore a record file. The snapshot is the same as without the excludes.
- The file system can't make a hard link, or the object store is on another device. The store copies the
  bytes, and the bundle verifies the same.
- Someone edits a sealed binary in place, which edits the object through its hard link too. Verification
  hashes the bytes and reports the object and every bundle that names it as changed.
- A seal is killed between writing the bundle and publishing it. No reader sees a partial version, and the
  next seal removes the dead seal's assembly folder and hands its taken results back (FR-060).
- The database is deleted while a build runs. A second seal may start, but publishing never overwrites an
  existing label, so the history stays correct.
- Two seals race over one eligible build. One publishes. The other either waits out the lock bound and is
  refused with `storage.busy`, or gets the lock after the first one's cleanup and is refused with
  `version.no_staged_build`. Neither is `version.label_taken`, which is only for a label already taken
  (FR-060).
- A sealed folder of the prototype under `hw/` holds record version 2 forms. It verifies on its bytes and is
  read through the in-memory upgrade (record migration contract).
- A supplier STEP that the user added is authored. It stays in `design/`, in git, unless the user's own rules
  exclude it.
- A clone has the sealed text but not the binaries. Validation checks the record's internal consistency.
  Geometry checks, the freeze and the release wait until the bytes are fetched or rebuilt.
- A rebuilt STEP differs from its seal only in its header timestamp, until Phase 4 fixes the timestamp in
  kernel export. Verification compares the sealed bytes, not a rebuild.
- A build completes while a seal runs. The seal seals the build that was latest when it chose its build, under the lock, and
  the newer staged build stays.
- A check read a record file that changed after the check ran. The seal doesn't carry it, and its result
  names the changed input.
- The agent calls `version.seal` with no completed staged build. The seal is refused, and its next action is
  a build.
- A check result would land after the seal took its staged build. It is refused with `staging.build_taken`,
  and the next action is seal recovery, then a check of the published version if one exists, and a retry of
  staging only if the build is still eligible (FR-061, FR-067).
- The state database is deleted between a check and the seal. The seal can't confirm that the staged result
  came from benchhand's writer, so it doesn't carry it and names the reason. The check runs again (FR-062).
- An empty folder sits where a bundle would publish, for example one that a git checkout left behind. The
  publish is refused, and the folder is left for the user to remove (FR-008).
- A build's output changes in staging after the build completed. The seal is refused rather than sealing the
  new bytes under the old build digest (FR-062).
- A Git project's `git` is missing, fails or times out. The seal is refused with `version.git_unavailable` and
  a fix, and the project is not treated as outside git. A detached `HEAD` is refused, naming the recorded
  branch (FR-023).
- The disk fills, or the seal is cancelled, while a bundle is assembled. Nothing is published, and no cited
  object or live staging folder is removed (FR-064).
- The disk fills after the seal has published its version folder. The version stands, the seal answers
  `version.seal_incomplete` with the steps left, and the next seal completes them from the seal's intent, even
  with the database deleted (FR-060).
- A check result is admitted while a seal takes its staged build. The project lock keeps the two apart: a
  result admitted before the take is judged, and one that would land after it is refused with
  `staging.build_taken`, even when the seal has since removed staging. An admission that can't get the lock
  within the bound is refused with `storage.busy` and admits nothing (FR-061).
- A manifest key or a record path resolves outside the project folder. The read is refused with a named
  finding, and nothing outside the allowed roots is read or written (FR-063).
- A named path is a FIFO. It is refused, and the read doesn't hang (FR-063).
- A finding names a path, or a file name holds a newline. The path is relative to the project when it is
  inside it, else absolute, and the newline is escaped (FR-065).
- A project has never had its main line recorded. Its first seal in git is refused, and the next action is
  the storage setup, which records the current branch (FR-066).

## Requirements *(mandatory)*

### Functional Requirements

**The three zones**

- **FR-001**: The authored record MUST live in `design/`: the product, requirements, interfaces, assembly,
  policy, the ledgers, `parts/<PN>/` with each part's `rev`, manufacturing, decisions, the document templates
  and the human notes. benchhand MUST NOT write generated output into `design/`. (Source: ADR-0023 Decision 1;
  constitution VI.)
- **FR-002**: No benchhand code path MAY write under `hw/`. With the `record-migration` flag on, a prototype
  record under `hw/` MUST still be read. Migrate is deprecated: its dry run and its rules stay, and its apply,
  `--resume` and `--undo` MUST refuse with a finding and write nothing. A future migrate apply copies `hw/` to
  `design/` and leaves `hw/` untouched; nothing is built for it now. (Source: ADR-0023 Consequences; bead
  `bhn-aef`; owner answer 003-Q4.)
  *Amended 2026-12-21 (owner, bead `bhn-g4zs0`).* The `record-migration` flag and `benchhand record migrate` are removed: the command is gone from the CLI and the shipped flags, and nothing reads the prototype's `hw/` for a user any more, so the flag-on read of a prototype record above is no longer offered. The migrate code (`benchhand_core.record.migrate`) is kept importable and unexposed, for a later use. The owner: "delete the command, but keep its code without exposing it to users as we may want to use it in the future"; "we don't have any prototypes".
- **FR-003**: benchhand MUST write machine data only under `.benchhand/`, to these places: `sealed/<kind>/`,
  `objects/sha256/` (FR-035), the state database, the staging area `staging/` outside `sealed/`,
  `work/<unit>/`, `logs/` with `logs/jobs/` for job result files (spec 004) and `logs/audit/` (spec 011),
  `rules/` for the host's compiled project rule bundles (spec 002),
  `exports/<version>/` for the STL and 3MF output of `model.export` (spec 016, FR-065; generated output, so not
  sealed and ignored by git), `lock`, the project lock file (FR-069),
  `jobs/` for spec 004's per-job fence files (FR-063), and the two managed files. A project of the previous
  release may still hold `flow/`. Superseded by security cut S26 (bead bhn-5wqf.26): the settler is deleted. History: spec 001 settles it once and renames it (spec 001, FR-061). (Source: ADR-0023
  Decision 1; owner decision, 2026-11-28, the separate seal; lead decision 002-Q1; ledger 004-M5.)
- **FR-004**: A release MUST go to `releases/<REV>/` at the project root, sealed by its `manifest.json`, which
  names its source version `vN`. Release packaging itself is built in Phase 4, by spec 36 (`bhn-b4an`).
  (Source: ADR-0023 Decisions 1 and 2; design plan, Steps, Phase 4.)
- **FR-005**: The prototype's sealed history under `hw/` MUST be read where it lies and never moved or
  rewritten. This applies only with the `record-migration` flag on. (Source: ADR-0023 Decision 10;
  `docs/contract/record-migration.md:89`.)
  *Amended 2026-12-21 (owner, bead `bhn-g4zs0`).* With the `record-migration` flag removed, `version.parts` reads nothing under `hw/`, and the evidence reader no longer upgrades a version the prototype sealed at record_version 1 or 2 in memory: it refuses one with `evidence.prototype_sealed`, and a carried packet of that form with `packet.unupgradable`. The sealed-folder edge case of the prototype above is historical. `version.parts` refuses a version under `.benchhand/sealed/` whose sealed `record/product.yaml` is at record_version 1 or 2 with `evidence.prototype_sealed`, and no digest forms over one in `evidence.assess`, `evidence.digest` or the evidence anchor of `record.validate`. A manifest that lists no snapshot still reads. The upgrade code (`migrate.sealed`) is kept and unreferenced from the shipped path.

**Sealed bundles**

- **FR-006**: Every sealed bundle MUST live under `.benchhand/sealed/<kind>/`, where the kind is one of
  `versions`, `checks`, `analysis`, `motion`, `drawings`, `renders`, `captures`, `concept` or `docsets`.
  (Source: ADR-0023 Decision 1.)
- **FR-007**: A bundle's manifest MUST map each file of the bundle, apart from the manifest itself, by its
  path within the bundle to its sha256. It MUST name the bundle's own project-relative path. The
  bundle-manifest contract change MUST follow ADR-0017, with a version bump. (Source: ADR-0023 Consequences;
  ADR-0017; `contracts/record/bundle-manifest.tsp:13`.)
- **FR-008**: A bundle MUST be published whole or not at all: assembled in staging, then renamed into place
  under the project lock (FR-069). No reader MAY see a partly written bundle. Publishing MUST NOT replace
  anything at its target: an existing bundle, an empty folder or any other entry there MUST refuse the publish
  and stay as it is. The publish checks that the target is absent, calls `os.rename` and syncs the folder. The
  publish MUST be a public primitive that takes an allowed root and a relative name. (Source: constitution VI,
  "A sealed version MUST be immutable"; plan-review S9; analyze check S9; ADR-0026.)
- **FR-009**: Sealing MUST hash the bytes it writes. Elsewhere, a memo of path, size and `mtime_ns` MAY skip
  rehashing an unchanged file. (Source: ADR-0023 Decision 5, the fingerprint memo, as ADR-0026 amends it;
  IR-191.)
- **FR-010**: Verification MUST report each listed file that is missing or whose sha256 differs, and each
  listed binary whose bytes are absent from the clone. Each one MUST be a named finding. A listed file is
  verified by its bytes even when a later junk rule would match it. (Source: IR-012; current behaviour in
  `packages/benchhand-core/src/benchhand_core/record/evidence/reader.py:147-158`; plan-review S1; ADR-0026.)
- **FR-011**: When the storage choice keeps a listed binary's bytes out of the clone, verification MUST report
  that entry as not assessed, never as pass, and MUST still verify the bundle's text. Under the git LFS choice,
  an entry counts as absent only when its file is a well-formed LFS pointer whose sha256 object ID equals the
  manifest's sha256. A malformed pointer, or one with another object ID, MUST be reported as changed. (Source:
  ADR-0023 Consequences, "A clone without the binaries"; RULE-34; plan-review S6.)

**Evidence paths**

- **FR-012**: The evidence reader MUST accept sealed bundles under `.benchhand/sealed/`. It MUST treat a cited
  path anywhere else under `.benchhand/` as scratch, and MUST NOT credit it as sealed evidence. (Source:
  ADR-0023 Consequences.)
- **FR-013**: The acceptance digest MUST name each cited artifact by its project-relative path. A digest in
  the prototype's sealed history, with `hw/` paths, MUST still verify. (Source: ADR-0023 Context, "A sealed
  path is part of the seal", and Decision 10.)
- **FR-014**: A docset MUST be sealed under `.benchhand/sealed/docsets/<V>/<S>/`. Its manifest, recipe,
  UNKNOWN list and input JSON MUST be sealed text, and its PDFs and PNGs MUST go to the object store. A docset
  MUST stay outside the acceptance digest. The docset producer is built in Phase 4, by spec 37 (`bhn-svnu`),
  and publishes through this spec's bundle publish (FR-008). (Source: ADR-0023 Decision 9; CAD-libraries
  decision D-37.)

**Version snapshots**

- **FR-015**: `version.seal` MUST capture the whole authored record and the latest staged build's outputs
  under `.benchhand/sealed/versions/<V>/`, with its generated binaries in the object store. Every file of the
  record snapshot is a required member, whatever its extension: a supplier STEP or a model source is never an
  optional binary. The version's manifest MUST name the digest of the staged build it sealed. A build MUST NOT
  write under `.benchhand/sealed/`. A file that the record's own ignore rules (a `.gitignore` inside `design/`)
  exclude is not part of the record, and the snapshot leaves it out (FR-071, owner decision of 2026-12-19).
  (Source: owner decision, 2026-11-28, the separate seal; ADR-0023 Decision 2; capability `version-snapshots`;
  plan-review C2.)
- **FR-016**: Each new version label MUST be one more than the highest label on the main line, and a label
  MUST never be reused. (Source: ADR-0023 Decision 11.)
- **FR-017**: Snapshot, seal, verify and every copy of the record MUST skip OS and tool junk by one fixed rule
  set. The rule set MUST depend neither on git nor on the user's global excludes. The same record in and
  outside git MUST give the same snapshot. (Source: IR-012.)
- **FR-018**: Junk written into a sealed folder after sealing MUST NOT stale the version. A version sealed
  before a change to the junk rule set MUST still verify. (Source: IR-012.)
- **FR-019**: The seal MUST be refused when a record file differs from the record inputs that the staged
  build recorded, or changes while the seal runs. The refusal MUST name each changed path and the record
  root, and its next action MUST be a rebuild. A build during which a record file changes MUST fail and name
  the same. The build inputs may list a record-ignored file; the seal leaves it out of every comparison. Each
  input is judged as the file it was at build time, so an input replaced by a record-ignored folder is removed.
  An input key that isn't a normalized relative POSIX path below `design/` is refused with
  `storage.path_refused`, by the build and by the seal. Two paths the seal or setup judges, among the record
  walk's files and folders, its rule files and the build's input keys, that differ in spelling but are equal
  casefolded refuse both with `ignores.case_collision`, naming one of them, in and outside git and whatever the
  file system.
  (Source: bead `bhn-dap`, from prototype bead `benchhand-ovek`; owner decision, 2026-11-28, the separate seal;
  owner decision, 2026-12-19, option A, bhn-nsrm.)
- **FR-020**: A sealed version MUST verify against its own sealed bytes after any later change to the record
  or the rules. The change that follows a release MUST be validated at its reopened stage under the current
  rules. (Source: IR-051.)
- **FR-021**: A comparison with a baseline, the freeze or `--since-version`, MUST compare only with a sealed
  version. When the project has no freeze, a comparison with the freeze MUST say so, and MUST NOT report drift
  against the latest build. (Source: IR-086; design plan, Steps, Phase 2.)
- **FR-022**: A build MUST assemble its outputs in the staging folder `.benchhand/staging/<job-id>/`, named by
  the job id its caller passes. Its complete mark is `build.json`, written last. While the folder has no
  `build.json`, the job service removes it when its job has ended (spec 004, FR-033 to FR-038). A completed
  staged build is not a stale staging folder, and it stays until a seal removes it (FR-058). A leftover staging
  folder MUST NOT block garbage collection. This is the one statement of the staging layout and complete mark
  that spec 004 cites. The coordination between the build writer and the job service's removal is spec 004's
  FR-052, cited here, not restated: the removal runs under the project lock (FR-069). On this side, the build
  writer MUST create its staging folder once, when the build starts, and MUST NOT recreate it: a folder that
  is gone fails the build with `staging.build_gone` and no `build.json`. (Source: owner decision, clarify 2026-11-28; IR-202; edit-loop design note, gain 5.
  Also beads `bhn-l9w` and `bhn-98o`, ledger 004-M6, spec 004, FR-052, commit `2bb68fa8`, and ADR-0026.)

**Staged builds and the seal**

- **FR-054**: A completed staged build MUST have a manifest that maps each record input it read and each
  output it wrote to its sha256, and lists for each part the outputs that belong to it. An output that no part
  lists is assembly-wide. Its identity MUST be its build digest: the sha256 of that manifest in RFC 8785
  canonical JSON. A staged build has no version label. (Source: owner decision, 2026-11-28, "checks before a
  seal cite the staged build"; design plan §5, the JCS rule; plan-review C3.)
- **FR-055**: A check of a staged build MUST record the build digest it ran against and the sha256 of each
  other input it read. It MUST name artifacts by sha256, never by a staging path, and MUST write its result to
  staging beside the build, outside `sealed/`. Until a seal carries it, a staged check result is scratch for
  the evidence reader (FR-012). (Source: owner decision, 2026-11-28; ADR-0023 Context, "A sealed path is part
  of the seal".)
- **FR-056**: The seal MUST carry forward each staged check result that meets four conditions, and MUST NOT
  rerun any check. The conditions: its build digest is the sealed build's, its staged manifest verifies, its
  writer is confirmed (FR-062), and each input it recorded matches the snapshot's bytes. Each carried result
  MUST be sealed byte for byte under `.benchhand/sealed/<kind>/<V>/<S>/`, with a manifest that names its sealed
  path, the build digest and the version digest (FR-059). (Source: owner decision, 2026-11-28; the reasons are
  in the Assumptions; plan-review S2.)
- **FR-057**: The seal's result MUST list each carried check with its staged identity and its sealed path. It
  MUST also list each staged check it didn't carry, with its reason: another build, a changed input, a
  manifest that doesn't verify, or a writer it can't confirm. Spec 007 decides how the ledger cites a carried
  check. (Source: constitution V, RULE-05.)
- **FR-058**: After the version publishes and its carried checks are sealed, the seal MUST remove the staged
  build it sealed and every staged build before it in the order of FR-061, with their staged check results. It
  MUST keep a staged build after it in that order, and the staging folder of a running job. A seal refused or failed
  before its commit point MUST leave staging unchanged; after the commit point, FR-060 applies. Objects that the version cites stay in the object store (FR-035). (Source:
  owner decision, 2026-11-28; plan-review C4.)

**The main line and merges**

- **FR-023**: A version MUST be sealed only on the project's main line: the branch recorded at setup in
  `design/product.yaml` `storage.main_line`. A confirmed non-repository (no `.git` in the project folder or an
  ancestor, and neither `GIT_DIR` nor `GIT_WORK_TREE` set) MUST count as on the main line. Otherwise the service
  runs `git symbolic-ref -q HEAD` with a timeout and strips `refs/heads/`. A seal on another branch or on a
  detached `HEAD` MUST be refused with a reason that names the recorded branch. A Git project whose git is
  missing, fails or times out MUST be refused with `version.git_unavailable` and a fix.
  (Source: owner decision, clarify 2026-11-28; lead decision 003-Q2; ADR-0023 Decision 11; ADR-0026. Also
  constitution VI, plan-review S7 and analyze check S7.)
- **FR-024**: When a merge brings two different seals of one label, validation MUST report the collision and
  name both seals. The next seal and the next freeze MUST be refused until the collision is resolved. It is
  resolved when the user deletes the losing seal's label claim in git, and the version folder verifies against
  the one claim left. (Source: ADR-0023 Decision 11 and Consequences; owner answer 003-Q1.)
- **FR-025**: A work unit MUST build in `.benchhand/work/<unit>/` and MUST NOT seal a version. Its folder MUST
  record its reserved record-ID block. This applies when the scratch workspaces are built, in Phase 4, by spec
  48 (`bhn-n7f1`). (Source: ADR-0023 Decision 11 and Consequences; RULE-37; capability `scratch-workspaces`;
  analyze check, Deferrals.)

**Managed ignores**

- **FR-026**: benchhand MUST write and keep `.benchhand/.gitignore` and `.benchhand/.gitattributes`, and MUST
  write no other git ignore or attributes file. The user's top-level `.gitignore` MUST stay byte-identical.
  (Source: ADR-0023 Decision 3; IR-012.)
- **FR-027**: The managed `.gitignore` MUST ignore everything under `.benchhand/` by default, so a new
  machine-local file needs no new rule. It MUST un-ignore the sealed text, `*.json`, `*.yaml`, `*.csv` and
  `*.md` under `sealed/`, and every file of each version's record snapshot, `sealed/versions/<V>/record/`,
  whatever its extension. Only generated binaries follow the storage choice (FR-028). (Source: ADR-0023
  Decisions 3 and 4; plan-review C2.)
- **FR-028**: The sealed binaries MUST follow the project's storage choice: ignored, git LFS, or plain git.
  Ignored MUST be the default. The choice MUST be recorded as a project setting in `design/`, so that a clone
  knows which bytes to expect absent. The setting's shape MUST have one source in `contracts/`. (Source: owner
  decision, clarify 2026-11-28; ADR-0023 Decision 4; ADR-0017.)
- **FR-029**: The managed `.gitattributes` MUST mark the sealed folders `linguist-generated -diff -text`, so
  that no checkout conversion changes a hashed byte. Under the git LFS choice, it MUST also route the generated
  binaries under `sealed/` to LFS, and MUST NOT route a record snapshot file. (Source: ADR-0023 Decisions 3
  and 4; plan-review C2.)
- **FR-030**: Setup and every seal MUST restore the two managed files to their managed content, and MUST
  report a restore. (Source: capability `managed-ignores`.)
- **FR-031**: The managed files MUST ignore nothing in `design/`, and MUST NOT cover `releases/`. The user's
  own git rules decide whether a release is committed. (Source: ADR-0023 Decision 3 and Consequences.)

**The object store**

- **FR-032**: Each binary output (STEP, STL, 3MF, GLB, PNG, PDF, SVG, FCStd) MUST be stored once under
  `.benchhand/objects/sha256/`, named by its sha256, and hard-linked into each sealed bundle that holds it.
  (Source: ADR-0023 Decision 1; constitution VI.)
- **FR-033**: Where a hard link can't be made, the store MUST copy the bytes. The bundle MUST verify the same
  as with a link. (Source: ADR-0023 Decision 8; the fallback is an assumption below.)
- **FR-034**: An object MUST be complete, and its bytes MUST match its name, before any bundle names it. It is
  written under a temporary name and renamed into place. (Source: constitution VI; plan-review S3; ADR-0026.)
- **FR-035**: Garbage collection MUST hold the project lock (FR-069). It MUST NOT remove an object that a
  sealed manifest, a staged build, a staging folder of a running job or of an unknown owner, or a borrowed
  part names. It MUST NOT remove an unreferenced object younger than 24 hours. It MUST work from the
  manifests, not from the object index alone, so this holds with the state database unavailable. (Source:
  ADR-0023 Decision 5 (`objects_index` is derivable), IR-202, plan-review S3, analyze check S3 and ADR-0026.)
  _Note, 2026-12-21 (lead decision, reversible): ADR-0026 removed the pins, not the link-count guard. Collection
  still keeps an object whose link count isn't 1, as a safety net that errs on the side of keeping: a bundle's
  hard link, a staging folder's link or a copy in progress holds the object even when no manifest names it
  yet. The guard adds no requirement beyond the three above; `storage/collection.py` and
  `docs/contract/storage.md` apply it._
- **FR-036**: The object store MUST belong to one project and sit inside it, so that copying the project
  folder copies every object. (Source: ADR-0023 Decision 8.)
- **FR-037**: A freeze or a release MUST be refused while a cited artifact's bytes are absent, and the refusal
  MUST name each absent artifact. This spec builds the presence check, and a freeze calls it;
  release packaging, spec 36 (`bhn-b4an`), calls it in Phase 4. (Source: ADR-0023 Consequences; IR-012.)
- **FR-038**: The object store MUST hold a borrowed library part's sealed files with their provenance outside
  any version, and garbage collection MUST keep them while the record names the part. Borrowing is built in
  Phase 4 with part sourcing. (Source: owner decision, 2026-11-28, shared parts, IR-228.)

**The state database**

- **FR-039**: The state database MUST be one SQLite file in WAL mode at `.benchhand/state.sqlite`. (Source:
  ADR-0023 Decision 5.)
- **FR-040**: A table is disposable unless it is registered as kept. The `jobs` table (spec 004) is kept: a
  schema change never drops it. Deleting the file at any point MUST lose no sealed bundle, record file,
  decision or log, and the next call of any operation that doesn't need the job journal MUST succeed. A keyed
  job start needs the journal and is refused while it is unavailable (spec 004, FR-025). Deleting the file
  costs the jobs it held. Sidecars left without their file are moved aside before the next open, never applied
  to the fresh file. Only storage resets the file (FR-041); no other service deletes or recreates it.
  (Source: ADR-0023 Decision 5, as ADR-0026 amends it; constitution VI.)
- **FR-041**: A table's version is the statements its owner registers, compared in the form SQLite stores them,
  and a table is named without regard to case, as SQLite names it, so a `Jobs` table is the `jobs` table. A
  disposable table whose statements in the file differ MUST be dropped and recreated on its own, with no reset
  of the file. A kept table whose
  statements differ MUST NOT be dropped: the open refuses with `state.kept_table_changed`, keeps the file
  unchanged and the work runs without it. A file with confirmed corruption (`SQLITE_CORRUPT` or
  `SQLITE_NOTADB` on open, or a `quick_check` that fails twice) MUST be moved aside with its `-wal` and `-shm`,
  under the project lock and only when no other connection holds it (`BEGIN EXCLUSIVE` succeeds, or the file
  isn't a database), held until the move is done. `BEGIN EXCLUSIVE` doesn't detect a WAL-mode reader: the file
  is then moved aside under it, and nothing is lost. The file moves before its sidecars. Sidecars found without
  their file mean a move cut short: the next open, under the open gate held exclusively, moves each one after
  the newest kept copy that lacks it, or to a fresh kept name, before it connects. Completing a kept copy reports
  `state.reset` and `jobs.journal_reset` for it, as below; `connect_project_database` adds them to the
  `findings` list its caller passes. The job journal no longer opens through it: since bhn-3hdo it opens through the registry. *Superseded by bhn-egh9t:* the journal keeps the registry's findings from each open until `JobService.take_findings()` takes them, which clears them; the service's start takes the start's into `StartReport.findings`, and a reset by a later reconnect reaches the next take. *History:* the journal "doesn't report the registry's findings". Two double faults are
  accepted gaps that keep every file: a crash after the last rename reports nothing on the next open, and a
  clock set back between two resets can file the orphaned sidecars under an older kept copy. When the
  fresh open after a finished move-aside fails too, its findings are not reported. The kept copies sit
  in the state folder under names Benchhand chose, so their probe is not re-checked as a regular file.
  A version
  difference never resets the file. A fresh file
  is then started, with `state.reset` naming the kept copy. A probe that stops at the first row of the old
  file's `jobs` table decides `jobs.journal_reset`, with the kept copy's name: a file that held jobs reports
  them once; one whose jobs couldn't be checked, because an error or corruption stopped the probe or the
  schema read, reports that instead; a file with no `jobs` table, or an empty one, reports nothing. Busy,
  locked, read-only, an open failure or a `quick_check`
  timeout MUST leave the file in place, and the work runs without it. There is no crash and no exit 2.
  (Source: ADR-0023 Consequences, as ADR-0026 amends it; RULE-08.)
- **FR-042**: `BENCHHAND_STATE_DIR` MUST move the database out of the project. Unset, the user state folder is
  the platform default, `platformdirs.user_state_path("benchhand")`, and one helper names it together with the
  user cache folder. The state folder MUST hold one subfolder per project, named by 32 hex digits of the
  sha256 of the project's absolute path, with a file in it that records that path. It also holds spec 011's
  `logs/audit/` for calls with no project, which a hex name can't clash with. With the variable set, benchhand
  MUST write no state database inside the project. The variable doesn't move the result-handle cache, which is
  `.benchhand/cache/handles.sqlite` in the project whatever the variable says (0.3.0; amended after M5.7 slice
  (f1)); the variable relocates the logs of calls with no project only. It MUST NOT read a subfolder whose recorded path differs from the
  project's path, so two projects that share the directory never read each other's state. (Source: owner
  decision, clarify 2026-11-28; ADR-0023 Decision 5 and Consequences; ledger 003-M11 and 010-M5; spec 011,
  FR-045.)
- **FR-043**: Phase 2 MUST build the database with the `jobs`, `objects_index`, `object_uses` and
  `staged_results` tables. The list has no `leases` table. A table's owner MUST register its table through
  one registry, as disposable or kept (FR-040), and MUST learn from it
  whether the database is available, with the reason when it isn't. Spec 004 owns the shape and lifecycle of
  `jobs`. Its journal holds the path of each finished job's result file under `logs/jobs/`, and the result
  stays the file the job wrote. The database MUST hold no audit table. Each later table lands with the
  capability that fills it. (Source: owner decision, clarify 2026-11-28; spec 004, FR-010 and FR-032; spec
  011, FR-045. Also ADR-0023 Consequences, and ledger 004-M5 and 004-M7.)
- **FR-044**: Logs MUST stay files under `.benchhand/logs/` that can be read with `tail` while they are
  written. The audit entries of spec 011 MUST be log files there. The managed ignores MUST keep them out of
  git, and deleting them MUST cost only their history. (Source: ADR-0023 Decisions 6 and 7; spec 011, FR-045
  and FR-047.)

**The project lock and run guards**

- **FR-045**: A seal, a staged build's publication, a check result's admission, a GC and a staging cleanup
  MUST hold the project lock (FR-069) while they run. A CAD run MUST NOT hold it. (Source: ADR-0026; owner
  decision, clarify 2026-11-28, as amended.)
- **FR-046**: Removed (ADR-0026).
- **FR-047**: Removed (ADR-0026).
- **FR-048**: Removed (ADR-0026). The run leases are gone: the project lock (FR-069) replaces them.
- **FR-049**: Run guards MUST be `flock` locks, released when their process exits. Never PID files. (Source:
  owner decision, clarify 2026-11-28; ADR-0023 Decision 5; owner answer 003-Q4.)

**Tools**

- **FR-050**: Each tool this spec owns MUST be declared by a spec 011 tool descriptor, with its input and
  payload contracts in TypeSpec under `contracts/`. Its result MUST be the envelope. This spec owns:
  - `version.parts`: read the parts of a sealed version, each with the outputs its staged build listed for it,
    and the assembly-wide outputs apart (FR-054). Access `read`, class `none`, mode `sync`, no
    idempotency key, phase 3, no flag. Its annotations are read-only, idempotent, not destructive and not
    open-world. Its precondition is a sealed version. A prototype version, whose manifest lists no outputs per
    part, gives its parts with no outputs;
  - `version.seal`: seal the latest staged build and the authored record as a new version `vN` (FR-016),
    carrying forward that build's check results. Its preconditions are a completed staged build whose
    recorded record inputs match the record, the main line (FR-023) and no unresolved label collision
    (FR-024). Access `write`, class `seal`, mode `sync-or-job`, idempotency key field `idempotency_key`, typed
    by spec 004's key scalar, with spec 004's replay and conflict rules. The descriptor lands once, with its
    typed key, never before it. Before any work, the seal estimates its hashing from the staged build's
    manifest and the record's size, and by spec 011's FR-011 threshold answers in the call or starts its own
    job, never through `jobs.start`. A seal with an idempotency key always starts its own job, whatever its
    estimate, because only the job journal replays a key (spec 004, FR-021, FR-022); the threshold chooses for
    a seal with no key (lead decision, 2026-12-21, PR #840). The service lands in Phase 2 for the freeze, and the MCP tool in phase 3,
    with no flag. Its annotations set the read-only, destructive, idempotent and open-world hints all to
    false.

  (Source: spec 011, FR-001 to FR-017, FR-023 and FR-057; owner decision, 2026-11-28, the separate seal; the
  catalogue's `version.parts` entry. Also edit-loop design note, gain 5, for the key's field name, and
  plan-review C3 and C6.)
- **FR-051**: A tool that this spec owns MUST report to the chain each input file it read and each provider it
  called. A tool that seals MUST hash the bytes of every input (FR-009). (Source: spec 011, FR-051.)
  Scope note (lead decision, 2026-12-21, extending spec 009 FR-058; GPT delta review of #840): the stamp names
  the files that can change the result, the published bundle and the envelope's summaries alike. Three reads are
  left out of it, each either a consistency recheck that refuses before anything is produced or a read used solely
  to refuse or pass a label:
  - the final `snapshot()` read of `version.seal` (step 7), whose mismatch refuses the seal with
    `version.record_changed`: the record files that decided the refusal were stamped at step 4;
  - `version.parts` refuses a manifest read for the payload that isn't the one its collision check read for the
    label (`version.file_changed`) before it records that second manifest, so the stamp names the first manifest
    only;
  - the label-claim files and version manifests that the seal's collision check reads, and the label-claim files
    that mark a staged build as already sealed. They decide a refusal or the eligibility of a build and nothing
    else, and `version.seal` doesn't stamp them; `version.parts` stamps the claim files and manifests its
    collision check read, as they decide its refusal.

  `version.seal` stamps these inputs by the sha256 of the raw bytes it read, while each file stands. It names each
  file by the path that file resolves to inside the project, where the seal read it:
  - the `build.json` of each completed staged build that a listing reads. The listings select the candidate,
    choose which entry wins when two builds list the same kind and subject, and give the cleanup fields
    `staging_removed` and `staging_retained_bytes`. The order of `not_carried` is by key. The carry-forward
    listing names only the builds other than the sealed one. The seal's choice and its read of the sealed build's
    outputs name that one;
  - the managed files (`.gitignore` and `.gitattributes`) that the seal compares to choose which of them to
    restore. They decide `managed_files_restored`;
  - both kinds of input as recovery's plan read them, reported before recovery acts. So a seal that only
    completes an interrupted one stamps what decided its cleanup and its restore;
  - the `build.json` that the estimate read to choose between an answer in the call and a job. The call's own
    answer stamps it, a `pending` answer included.
  - the `build.json` files a listing read before it refused a later one that resolves outside the project
    (FR-063). The refusal doesn't drop them.

  A managed file that is absent or not a regular file gives no bytes. A read of a managed file that exceeds the
  cap set by the length of the rendered content gives no complete bytes to stamp. The seal stamps neither of these. It still
  tries to restore each, and a replacement can fail.

  One input of `version.seal` is not left out by this note, and is not yet stamped. It is named here so that the
  stamp isn't read as covering it, and a follow-up the lead files closes it:
  - the `staged_results` rows of the state database, which `version.seal` looks up to trust a carried check's
    writer. A row that is missing or differs makes the result `writer_unverified`, so the lookup decides the
    published manifest's `carried` list: it is an input of the published bundle. The stamp doesn't record it: its
    inputs name files by path and the sha256 of their bytes (spec 011, FR-049), and a row is not a file. The state
    database can also lie outside every root (FR-042). Stamping it needs an input kind in spec 011's stamp that
    isn't a file.
- **FR-052**: Every refusal in this spec MUST be an envelope: `refused` with a reason and a next action, or
  `error` with named findings, the first actionable one first. None MAY be a raised error. (Source: spec 011;
  constitution V; RULE-08.)
- **FR-053**: This spec MUST NOT define validation, stage-check, audit, provenance, cache or telemetry steps of
  its own: they belong to spec 011's chain. The stage rules for sealing come from spec 001 through that
  chain's policy step. No requirement here MAY read the audit to decide anything. (Source: spec 011, FR-039,
  FR-046 and FR-057; spec 001, FR-043 and FR-046.)

**Added at analyze** (new numbers, so that FR-001 to FR-058 keep their meaning)

- **FR-059**: A sealed version MUST be identified by its version digest: the sha256 of the raw bytes of its
  `manifest.json`. A carried result's `version_manifest_sha256`, the label claim, the tool payloads, the frozen
  marker and `approval.manifest_sha256` MUST all use it. It is a different value from the build digest
  (FR-054), which hashes the staged build manifest in canonical JSON. (Source: plan-review C7; ledger 005-M4.)
- **FR-060**: A seal MUST hold the project lock (FR-069) from before it checks its policy until its staging
  cleanup ends, and MUST NOT release and retake it in between. A seal that can't get the lock within the bound
  is refused with `storage.busy`. Holding the lock, it MUST check its policy before it writes anything: the
  main line (FR-023) and no unresolved label collision (FR-024). A refusal there MUST leave `sealed/`,
  staging, the managed files and any interrupted earlier seal unchanged. The seal MUST then complete any
  interrupted seal (below), and only then choose its build and its label, under the same hold. Its build is
  the latest eligible completed staged build. A completed staged build whose build digest a label claim names
  is already sealed and isn't eligible. Its label is the next one. If a claim or version folder already stands
  at that label, the seal is refused with `version.label_taken`, naming the label; `version.label_taken` is
  for an occupied label only. Without an eligible build, a call that completed an interrupted seal answers
  with that version and `version.recovered`, so a retry needs no new build, and any other call answers
  `version.no_staged_build`. So when two seals race over one eligible build, the first to get the lock
  publishes, and the other is refused with `storage.busy` when it waits out the bound, or with
  `version.no_staged_build` when it gets the lock after the first one's cleanup. It publishes in this order,
  each step atomic:
  1. its seal intent, `staging/<job-id>/seal.json`: the label, the version digest, the build digest, and the
     carried checks it chose, each by kind, subject and the sha256 of its staged manifest. The intent MUST be
     written to a temporary file, synced, renamed into place, and its folder synced,
     all before the commit point;
  2. the version folder, `sealed/versions/<V>/`, which is the commit point: before it, no reader sees the
     version; after it, the version stands and is immutable. Once the publishing rename succeeds, the
     version counts as published. `sealed/versions/` MUST then be synced; if that `fsync` fails, the seal
     still succeeds, with the warning `storage.durability_unconfirmed`, and recovery treats the visible
     version as committed;
  3. its label claim, which is derived from the version folder;
  4. each carried check that the intent lists, one bundle at a time;
  5. the managed files;
  6. the cleanup of staging (FR-058), then garbage collection (FR-068). Before the cleanup discards the
     intent, the claim and each carried bundle MUST be synced, with their folders. The cleanup removes the
     staged builds before the sealed one and those that a label claim names, always excluding the build that
     holds the current intent, and then removes that intent before its build. A staging cleanup failure MUST be the warning `storage.cleanup_failed`,
     reported apart from a collection failure, and MUST NOT fail the seal.

  A reader MAY use a version once its folder is published. A missing claim or carried check is not assessed
  until it lands, never pass. Before the commit point, a failure, a full disk or a cancellation MUST leave the
  version unpublished and hand the results back (FR-064). After it, the version MUST stay published,
  and the seal MUST NOT stop for a cancellation before step 5 ends. A failure after the commit point, a full disk
  included, MUST answer `version.seal_incomplete`, naming the version, which stands, and the steps left. Three
  failures after the commit point don't give that answer: the `fsync` failure of step 2 is the success warning
  `storage.durability_unconfirmed`, a staging cleanup failure (step 6) is the warning
  `storage.cleanup_failed`, and a garbage collection failure (step 6, FR-068) is a collection warning.

  Recovery MUST run under the project lock (a seal's own recovery runs inside its hold). A live seal holds that lock, so an intent that recovery finds
  belongs to an abandoned seal, since the lock ends with its process, and this holds without the state
  database. A recovery that can't take the lock within the bound is refused with `storage.busy`. An
  abandoned intent is eligible for completion when its version folder and that folder's `manifest.json`
  exist. Before any replay, the sha256 of that published `manifest.json` MUST equal the version digest the
  intent records; otherwise recovery answers `version.check_conflict`, naming the version, and changes
  nothing. Completion MUST hash the version's files against its manifest and write the claim. For each listed
  check it MUST hash every file of the staged result against its staged manifest, and that manifest against
  the listed sha256; a match is carried, and anything else is `version.carry_lost`, not assessed. A check
  already at its target with the same bytes is accepted; with other bytes, recovery refuses with
  `version.check_conflict`, naming the path. Completion then restores the managed files and cleans up, with
  `version.recovered`. It MUST NOT judge carry-forward again and MUST NOT need the state database. An
  abandoned intent with no version published and its staged build still complete comes from a seal stopped
  before its commit point; it is removed with the hand-back. One with no version published and its build gone
  is cleaned up, and the seal answers `version.seal_incomplete`, whose next action is a new build. A version
  with no claim and no intent, because staging was deleted, gets its claim once its files match its manifest,
  and its missing checks stay not assessed until a check of the sealed version adds them (FR-067). (Source:
  plan-review C1; analyze check C1, T2 and S4; re-check of `214c601c`, lead rulings 1 to 3; constitution VI.)
- **FR-061**: Staged builds MUST be ordered by their completion time, then by job id, and that one order MUST
  serve the seal's choice of the latest build and its cleanup (FR-058). The seal MUST take the chosen build's
  staged check results in one atomic step, inside its hold of the project lock (FR-060). A result admitted
  before that step is judged for carry-forward, and every eligible result admitted before it MUST be carried. A
  result that would land after it MUST be refused with `staging.build_taken`. A seal that is refused or fails before its commit point
  MUST hand the results back unchanged; after the commit point, FR-060 applies. The take
  and each result's admission MUST exclude each other through the project lock (FR-069): the writer admits a
  result only while it holds that lock, finds the staged build and its `results/` by name, never through a
  folder handle it opened before, and finds the build still in staging with no seal intent and no label claim
  naming its build digest. When a seal intent or a label claim names that digest, the result MUST be refused
  with `staging.build_taken`, even if the seal has since removed the build's folder. The refusal's next
  action is one sequence: run seal recovery, then check the published version if one exists (FR-067), and
  retry staging only if the build is still eligible. The next seal can recover and consume the build under
  the same lock, and a recovery of a seal abandoned before its commit point hands the results back. A build whose folder is
  gone with no claim naming it is `staging.build_gone`. An admission that can't get the lock within the bound
  MUST be refused with `storage.busy` and admit nothing. The seal holds the lock from its take through its
  cleanup, so no result appears between the two, and it judges exactly the results it listed at the take.
  (Source: plan-review C4; analyze check C4.)
- **FR-062**: The seal MUST hash the bytes it writes into the version as it writes them, and the manifest MUST
  list those hashes. An output whose bytes differ from the staged build manifest MUST refuse the seal with
  `version.build_changed` and a rebuild as next action. A staged check result MUST be carried only when
  benchhand's staged-result writer published it: the writer records each result it publishes in the
  `staged_results` table, and a result with no matching row is not carried, with the reason that its writer
  can't be confirmed. The trust boundary is the writer: the rule guards against a result that didn't come
  through it, such as a copy by hand, another tool's output or a stale folder. It doesn't guard against
  another process of the same user, which could write the table too. Holding the project lock, the
  writer inserts the row first and then renames the result in, so a writer interrupted between the two leaves
  a row with no result, which credits nothing, and the seal's take never sees a result whose row is still to
  come. A lost table costs the checks a rerun, never a false credit. No audit entry is the source of that trust
  (FR-053). (Source: plan-review S2; analyze check S2; constitution V.)
- **FR-063**: Storage MUST refuse, with a named finding, a path that resolves outside the project folder or the
  state folder. It MUST read only regular files, so a FIFO can't hang a read. A manifest key or path MUST be
  relative, with no `..`, no empty part and no absolute part. A path that breaks a rule MUST give a named
  finding, never an exception. Each caller passes its own allowed root. The allowed roots, with their access,
  are:
  - `design/`: read, where the storage setup writes only `design/product.yaml` (FR-066), and spec 001's flow
    write boundary writes its effect targets, `product.yaml`, `policy.yaml` and `decisions/`, in one record
    transaction;
  - `.benchhand/sealed/`, `.benchhand/staging/` and `.benchhand/objects/`: read and write;
  - `.benchhand/flow/`: not read. Superseded by security cut S26 (bead bhn-5wqf.26): the settler is deleted.
    History: read, for spec 001's settler of the previous release's flow state only;
  - `.benchhand/jobs/`: read and write, for spec 004 only: the per-job fence files `<job-id>.fence`, each an
    `fcntl.flock` lock on an existing regular file. It stays out of git, because the managed `.gitignore`
    never un-ignores it, and garbage collection neither reads it as a root nor removes anything under it
    (spec 004, commit `6ff18a37`);
  - `.benchhand/logs/`: the folder and the storage log files (FR-065);
  - `.benchhand/lock`: the project lock file (FR-069);
  - `.benchhand/.gitignore` and `.benchhand/.gitattributes`: the two managed files (FR-026);
  - `.benchhand/` itself: only to create the folders above;
  - `hw/`: read, with the `record-migration` flag on.

  `.benchhand/rules/`, `.benchhand/work/` and `releases/` belong to the specs that produce them. The state
  database is opened by its path with stdlib `sqlite3`, in WAL mode (FR-039). Storage makes no link, owner,
  mode or identity check on it or on any other file. The project folder's own path is the user's choice.
  (Source: plan-review S1; analyze check S1; ADR-0026; CWE-22.)
- **FR-064**: A full disk or a cancellation during a publish, a `put` or a seal before its commit point MUST
  leave the target unpublished, remove its temp files and give a named refusal. After a seal's commit point,
  FR-060 applies. The seal's result MAY report the bytes that staging still holds, from sizes it already knows;
  it MUST NOT walk staging to count them. (Source: plan-review S4;
  analyze check S4; CWE-703; ADR-0026.) The caps on reads are fixed constants, not settings (ADR-0026 cut 8).
- **FR-065**: A storage finding MUST name a path relative to the project when it is inside it, else the
  absolute path. It MUST escape control characters in a path or label. Folders and files use the default
  modes: storage sets no private mode and does no redaction. (Source: plan-review S5; analyze check S5;
  ADR-0026.)
- **FR-066**: A storage setup operation MUST record the current branch as `storage.main_line` in
  `design/product.yaml` when none is recorded, never overwriting one, and MUST restore the two managed files,
  reporting what it did. It is a library entry point in Phase 2, which the Phase 2 review gate uses. Spec
  009's `benchhand setup` calls it in phase 3. (Source: lead decision 003-Q2; plan-review C5; spec 009,
  FR-039.)
- **FR-067**: A check of a version that is already sealed MUST publish its own version-bound bundle under
  `sealed/<kind>/<V>/<S>/`, by the bundle rules of FR-008, and is class `none`. When a bundle already stands
  at that path, the check is refused and the sealed bundle stands. (Source: plan M2; ledger 003-M2; spec 001,
  FR-044.)
- **FR-068**: This spec MUST invoke its own garbage collection: the seal runs it after its cleanup, and a
  library entry point runs it on request. A collection failure MUST be reported in the seal's result and MUST
  NOT fail the seal. Spec 004's job-service start removes stale staging folders and doesn't run collection,
  and no project open runs it either: the seal is its one automatic caller. (Source: plan M5; ledger 003-M5;
  spec 004, FR-033 to FR-038.)
- **FR-069**: One project lock, an exclusive `fcntl.flock` on `.benchhand/lock`, MUST be held across each
  mutating step listed in FR-045, a record transaction and a flow write. A wait over 10 s MUST refuse with
  `storage.busy`. A CAD run and an ordinary reader take no lock. A reader of several record files checks the
  journal and then the transaction generation before and after, and reads again once (005 FR-081). A failure to take the lock that
  isn't contention (for example, a file system with no advisory locks) MUST refuse without changing anything;
  `storage.busy` is reserved for the wait timeout. A seal holds the lock from its policy check through its
  staging cleanup (FR-060). A standalone staged build publication, check result admission, GC or staging
  cleanup holds it for that one operation. The held lock is passed down
  as a value, so a nested step never takes it again. Processes of the previous release don't honour this
  lock: the user stops them before the first run of a build that contains it (ADR-0026, decision 5).
  (Source: analyze check C4, S2, S3 and S8; spec 001, FR-061; ADR-0026.)
- **FR-070**: Removed (ADR-0026). The flow commit folders, `.benchhand/flow/.lock` and the flow swap are gone.
  Superseded by security cut S26 (bead bhn-5wqf.26): the settler is deleted. No build owns or reads `.benchhand/flow/` any more.
  History: Spec 001 owns `.benchhand/flow/` and settles any flow state of the previous release (001 FR-061).
- **FR-071** (from #200): Setup and the seal MUST report `ignores.shadowed` when `git check-ignore` shows a
  sealed text path ignored despite the managed exceptions. A file that the record's own ignore rules exclude
  is not part of the record: the snapshot leaves it out, and FR-071 applies only to rules from outside the
  record. Only a file the record reader never opens may be left out: setup and the seal MUST refuse with
  `ignores.record_document_ignored` when a record rule excludes a record document, its name compared casefolded,
  such as `requirements.yaml` or `Requirements.yaml`, a part's `part.yaml`, a decision or a guideline set. Git
  judges the record's own `.gitignore` files alone, in an isolated scratch repository, in and outside git alike
  (FR-017), and only for a record with no two paths that differ only in case (FR-019). FR-071 still applies to a
  rule outside the record that hides `.benchhand/` or the sealed copy; a record rule file that a record rule
  excludes isn't placed.
  (Source: PR #200; ADR-0026; owner decision, 2026-12-19, option A, bhn-nsrm.)
- **FR-072**: A version's `manifest.json` MUST list the check bundles the seal carried into it, in `carried`, each
  by kind and subject, sorted by kind and then subject, and empty when it carried none. The seal writes the list
  when it assembles the version, so the version digest covers it and a completed seal keeps it after its
  intent is removed (FR-060). Verification MUST check each listed bundle where it should stand, and MUST report
  one whose folder is gone, or is a file, as `version.file_missing` on its `manifest.json`, never as a pass. A
  manifest without `carried`, such as a prototype manifest or one sealed before this requirement, lists none;
  verification still verifies the check folders that stand. (Source: owner decision, 2026-12-14, bhn-grlr9;
  `record/bundle-manifest` 2.1.0.)

### Key Entities

- **Authored record**: everything a person or the agent writes and the user reviews, in `design/`, as text in
  git. It includes each part's `rev` and user-supplied sources such as supplier STEP files.
- **Machine data**: everything under `.benchhand/`, which nobody edits by hand.
- **Version (`vN`)**: a sealed snapshot of the whole authored record and its build outputs, sealed on the main
  line. Its label is unique.
- **Revision (`rev`)**: a part's authored revision, in `design/`.
- **Release (`<REV>`)**: one frozen version packaged under `releases/<REV>/`. Its manifest names the version.
- **Sealed bundle**: an immutable folder under `.benchhand/sealed/<kind>/` with a manifest. Versions, check
  results, analyses, motion runs, drawings, renders, captures, concepts and docsets are bundles.
- **Manifest**: a bundle's map from each file to its sha256, with the bundle's own project-relative path.
- **Object**: one binary file's bytes under `.benchhand/objects/sha256/`, named by its sha256.
- **Storage choice**: the project's setting for the sealed binaries: ignored, git LFS or plain git. It is
  recorded in `design/`, and ignored is the default.
- **Managed files**: `.benchhand/.gitignore` and `.benchhand/.gitattributes`.
- **State database**: `.benchhand/state.sqlite`, or the project's subfolder under `BENCHHAND_STATE_DIR`. It
  holds disposable tables and the kept `jobs` table, and no audit.
- **Staging folder**: the folder where a build assembles its outputs, named by the id of the job that makes
  it. Incomplete while the build runs.
- **Staged build**: a completed staging folder with its manifest. The build digest identifies it, and it has
  no version label. Checks bind to it, and a seal removes it.
- **Build digest**: the sha256 of a staged build's manifest in canonical JSON.
- **Version digest**: the sha256 of the raw bytes of a version's `manifest.json`, which every binding to a
  sealed version uses (FR-059).
- **Label claim**: a file beside a version folder that names the label, the version digest and the build
  digest, so that a merge keeps both claims of one label.
- **Seal intent**: a file in a staged build's folder, written before the seal's commit point, that names the
  label, the version digest, the build digest and the checks the seal will carry, so recovery completes the
  seal without the database (FR-060).
- **Project lock**: one exclusive `flock` on `.benchhand/lock` that keeps two mutating steps apart (FR-069). A
  seal holds it from its policy check until its staging cleanup ends. A staged build's publication, a check
  result's admission, a GC and a staging cleanup each hold it for their own operation. A record transaction and
  a flow write hold it for their own duration.
- **Staged check result**: a check's result on a staged build, kept in staging until a seal carries it into
  the version's sealed bundles.
- **Work unit folder**: `.benchhand/work/<unit>/`, a parallel work unit's scratch copy of the record, with its
  reserved record-ID block.
- **Main line**: the git branch recorded at setup, on which versions are sealed. A project outside git is
  always on it.
- **Audit log**: spec 011's log files of tool calls, under `.benchhand/logs/`. They are disposable and never
  an input to a decision.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On the lamp-arm fixture after 3 builds, 3 check runs and 1 seal, `design/` gains 0 files, and a
  listing of `design/` is the same size as before the runs.
- **SC-002**: On a fresh clone with the default storage choice, 100% of sealed versions verify their text,
  and 100% of absent binaries are reported as not assessed, with 0 reported as pass.
- **SC-003**: Across setup and 10 seals, the user's top-level `.gitignore` changes by 0 bytes. With the
  default storage choice, git offers 0 files under `.benchhand/` other than the sealed text, the files of each
  version's record snapshot and the two managed files, and a fresh clone verifies 100% of record snapshot
  files, a supplier STEP included.
- **SC-004**: For every pattern of the junk rule set, a planted file enters 0 snapshots. A junk file written
  into a sealed folder afterwards stales 0 versions.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: a planted file for each kind of junk rule (name, folder, glob, whatever the set distinguishes), and, written into one sealed fixture afterwards, both post-seal junk paths: a loose junk file the manifest doesn't list (skipped) and an ordinary file under a junk folder (pruned with the folder). Each stales 0 versions. The full listing of the set's patterns is checked once statically against the shipped rule file. Each pattern isn't planted on its own.
- **SC-005**: N sealed versions that share a byte-identical binary hold 1 copy of it in the object store.
- **SC-006**: After the state database is deleted at any point of a session, 0 sealed versions, decisions or
  logs are lost, and the next call of an operation that doesn't need the job journal succeeds.
- **SC-007**: In one run that kills a build while it stages, the killed build leaves no `build.json`, the latest
  version is unchanged, and the next garbage collection, run through spec 003's own entry point, runs with the
  leftover folder present and is never blocked. Spec 004's job-service start removes the folder separately.
  *Amended 2026-12-20 (bead `bhn-4ryy0`, owner decision): one run, not 20. The kill is a real `SIGKILL`, and a
  repeat adds no case.*
- **SC-008**: In two seals started at once on one project with one eligible staged build, exactly
  one publishes, and the other is refused with `storage.busy` (it waited out the bound) or
  `version.no_staged_build` (it got the lock after the first one's cleanup), never `version.label_taken`.
  0 versions are overwritten or corrupt. Each of the two outcomes runs once, with the state database present and
  with it unavailable.
  *Amended 2026-12-20 (bead `bhn-4ryy0`, owner decision): one run of each named outcome, not 5 runs.*
- **SC-009**: After a merge that brings two different seals of one label, validation reports the collision
  every time, and 0 versions are overwritten.
- **SC-010**: A garbage collection run with the object index deleted removes 0 objects that a sealed manifest
  names.
- **SC-011**: When the agent seals after N checks of the latest staged build, all N are sealed byte for byte,
  0 checks are rerun, and 0 checks of another build are carried.
- **SC-012**: After a successful seal, 0 staged builds at or before the sealed one in the order of FR-061
  remain, and every staged build after it remains.
- **SC-013**: For each publish boundary of FR-060, a seal killed there leaves 0 partial version folders, and the
  next seal completes it in every run, with the state database present and with it deleted. Amended 2026-12-20
  (owner decision): one run per boundary, database state and step-11 kill variant (after 1 and after 2 of the 3
  carried checks), replacing 20 runs per boundary; the kill is deterministic, so the repeats added no coverage.
- **SC-014**: In a seal racing a check result's admission, the seal never takes a half-published
  build, and every eligible result admitted before the take is carried. Each admission either is admitted
  before the take or is refused with `staging.build_taken` (or `storage.busy`, when it waited out the bound),
  and no refused result appears in the version. The two lock orderings, the admission before the take and the
  take before the admission, each run once.
  *Amended 2026-12-20 (bead `bhn-4ryy0`, owner decision): the two named lock orderings, not 20 runs.*

## Assumptions

- **The record folder.** Until bead `bhn-aef` lands, the code writes `hw/`. The rename comes first, before the
  first version is sealed in the new layout.
- **Phases.** Phase 2 builds the zones, the rename, version snapshots, the object store, the managed ignores,
  the state database with its Phase 2 tables (FR-043), and the project lock. Phase 3 builds the two MCP tools. Phase
  4 builds the docsets, release packaging, borrowing and the STEP timestamp fix. `work_units` lands with the
  scratch workspaces, whose phase is open.
- **Junk rule set.** benchhand ships one fixed set of junk rules for every project. A project can't
  add its own ignore patterns for the record, because nothing in `design/` is ignored.
- **Hard links.** A hard link needs the object store and the sealed folder on one file system. Both sit inside
  the project, so this holds except on unusual mounts, where FR-033's copy applies.
- **Carry forward, not rerun.** The seal carries a staged check forward and never reruns it (FR-056):
  - the check is bound by digest to the exact bytes the version seals, and the seal verifies its other inputs
    against the snapshot. A rerun on the same bytes and code would give the same result and cost only time;
  - checks take seconds to minutes (FEA, sweeps), and the seal is a stage-checked step that the user waits
    on;
  - running checks belongs to the check tools and check orchestration, which run at any stage. A seal that
    ran checks would duplicate them;
  - a check the seal can't carry is missing from the version, so the evidence assessment reports it as not
    assessed, never as pass (RULE-34).

  A carried check keeps the checker code it ran with, and its provenance stamp names that code. Whether a
  changed checker makes it stale is the evidence assessment's call (spec 007).
- **Staged builds between seals.** Every completed staged build stays until the next seal. A project seals
  often enough that this costs disk only. The objects are shared, so most of that cost is text.
- **A seal is checked against the stage.** `version.seal` has class `seal`. Spec 011's policy step applies
  spec 001's stage check to it (spec 001, FR-043 and FR-046). This spec doesn't decide at which stages sealing
  is allowed.
- **Trust in a staged result.** FR-062's `staged_results` row shows that benchhand's writer published a
  result. It stops a result that was only dropped into staging from being credited. benchhand doesn't
  defend against a person with shell access to the project and the state folder (ADR-0026).
- **The main line.** Setup records the current branch as the main line. Renaming or deleting that branch
  makes every seal refuse until setup records a branch again.
- **The state folder of a moved project.** With `BENCHHAND_STATE_DIR` set, a project that moves gets a new
  subfolder, because its path hash changes. The old subfolder is orphaned, which costs time only.
- **The open gate's reach.** The shared open gate (`flock` with `LOCK_SH` on the state folder) covers an
  open and its confirmation, not the connection's lifetime. A reset by another opener can move the file
  aside under a connection that is already open, and FR-041 says what is lost then: nothing. This is a known
  limit. Holding `LOCK_SH` for the connection's life isn't needed for this spec's resilience goals.
- **The storage choice.** Changing the setting changes the managed files at the next seal. It doesn't rewrite
  git history.
- **STEP headers.** Until Phase 4 fixes the STEP `FILE_NAME` timestamp in kernel export, a rebuilt STEP is a
  new object. Verification compares sealed bytes, so it is unaffected.
- **Measurements.** The storage study measured on one Apple M4 Pro with APFS. STEP byte equality across
  platforms, WAL on container bind mounts and the Linux timings weren't measured, so no success criterion
  depends on them.

Other specs own these, and this spec depends on them:

- **Spec 001, flow engine and gate policy**: the frozen marker, the freeze approval (its FR-047 and FR-048)
  and the stage check of seal and release tools. This spec supplies the sealed version, the comparison with
  the freeze and the presence check of FR-037, and the reader of the frozen marker, `Records.Product`'s
  `frozen` (ledger 003-M1). It also supplies the project lock that spec 001's flow write boundary uses (FR-069).
- **Spec 004, jobs**: the job id that names a staging folder, and the removal of stale staging folders when
  the job service starts (its FR-033 to FR-038). That removal MUST spare a staged build marked complete
  (FR-022), whose job has ended by design, and doesn't run collection (FR-068). Also the shape of the `jobs`
  table, the idempotency key scalar, the `interrupted` answer and the result file that the journal names (its
  FR-032). This spec supplies the database file, its location override, its WAL mode, its schema versioning,
  its kept-or-disposable rule, its table registry, `logs/` and the staging folders (spec 004, FR-010).
- **Spec 011, tool contract and middleware**: the tool descriptors of FR-050, the chain's validation,
  policy, audit, provenance, cache and telemetry steps, the argument budget, and the result finaliser that ends
  a seal run as a job. This spec supplies `logs/`, where the audit lives, and keeps it out of git and out of the
  state database.
- **Spec 005, record model extensions**: the retirement of the boolean `storage_results_in_git` in favour of
  the three-value storage choice (plan M4). A part's `rev` already exists (`contracts/record/part.tsp:19`).
- **Spec 007, record validation and evidence**: the evidence assessment and the validation findings, how the
  ledger cites a carried check (FR-057), and whether a gate before the seal reads staged check results. This
  spec supplies the sealed paths that the reader accepts (FR-012) and the collision finding (FR-024).

Out of scope:

- Release packaging and its refusal checks, the docset producer, borrowing library parts, and the fact,
  render, search and preview tables: Phase 4 and Phase 5, each with its capability.
- Which component moves a provider's verified artifacts into the object store (the catalogue's open question
  `artifact-placement`).
- A per-user object store shared across projects, which the owner didn't adopt.
- The scratch workspace service itself: copying, building, delivering and merging a unit (capability
  `scratch-workspaces`, IR-016, IR-017, IR-026, IR-027, IR-190).
- The record migration from `hw/` to `design/` of a prototype project's authored files. Migrate is deprecated
  (owner answer 003-Q4); a future apply copies `hw/` to `design/` and leaves `hw/` untouched (spec 46).
- The warning before a user commits supplier files whose terms forbid redistribution (bead `bhn-1fn`, Phase 4
  supplier STEP import, RULE-41).

## Current state

On `main` at `bb817137`:

- **Record folder.** The record service reads and writes `hw/`
  (`packages/benchhand-core/src/benchhand_core/record/documents.py:28`).
- **Junk.** A fixed rule set of OS and tool junk that no record service reads, rewrites or counts
  (`packages/benchhand-core/src/benchhand_core/record/ignore.py:16-28`).
- **Sealed bundles.** The evidence reader verifies a sealed bundle against its manifest's sha256 map and
  refuses a symbolic link on the way. It accepts a bundle only under `hw/`
  (`packages/benchhand-core/src/benchhand_core/record/evidence/reader.py:150`).
- **Acceptance digest.** It maps `hw/<path>` to sha256
  (`packages/benchhand-core/src/benchhand_core/record/evidence/digest.py:9`).
- **Bundle manifest contract.** Provisional, with only the keys the evidence service reads. Phase 2 versioning
  owns its extension (`contracts/record/bundle-manifest.tsp:13`).
- **Jobs.** One JSON run record per job under `.benchhand/runs/`, guarded by a lock file
  (`packages/benchhand-core/src/benchhand_core/jobs/store.py:41`). Spec 004 replaces it.
- **Migrate.** Backups go to `.benchhand/migrate-backups/`. An owner file created exclusively keeps a second
  migration out, and a lock file under `hw/` names the backup to resume or undo
  (`packages/benchhand-core/src/benchhand_core/record/migrate/recovery.py:14-18`).
- **Flag.** `record-migration` is off by default (`packages/benchhand/src/benchhand/flags.yaml:11`).
- **Not built.** The `design/` rename, staged builds, `version.seal`, `.benchhand/sealed/`, the object store,
  the managed files, the state database, the project lock, the staging collection, the main-line check and the
  collision finding. The catalogue has no `version.seal` entry yet.
