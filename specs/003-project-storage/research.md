<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Research: Project storage

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

Each item resolves one open point of the Technical Context. The plan's four owner questions are answered
([plan.md, Questions for the owner, answered](plan.md#questions-for-the-owner-answered)), and the items that
carried them name the answer. R16 and R17 were added at analyze, for plan-review S1 and S4. ADR-0026
supersedes parts of R2 to R6, R8, R11, R12 and R16 to R18. Each carries a note under its heading, and its text
stays as history.

## R1. Where the code lives

- **Decision**: one new subpackage, `benchhand_core.storage`, in `packages/benchhand-core`. Its modules are
  listed in [plan.md, Project Structure](plan.md#source-code-repository-root). The junk rule set stays where it
  is, in `benchhand_core.record.ignore`, and every storage module imports it from there. The `jobs` table's
  schema stays with spec 004 in `benchhand_core.jobs`. The database module only creates the tables that their
  owners register with it.
- **Rationale**: the catalogue gives `version-snapshots`, `state-database`, `object-store`, `managed-ignores`
  and `run-leases` the owner `packages/benchhand-core` (`docs/architecture/capabilities.yaml:931` to `:1100`).
  One subpackage keeps the seams between them in-process. The record service and the evidence reader already
  live in `benchhand_core.record`, and keep reading and writing the authored record.
- **Alternatives**: a new workspace package `benchhand-storage`. Rejected: it would add a package boundary with
  one consumer. A module per capability directly under `benchhand_core`: rejected, because the five
  capabilities share the layout and the hashing.

## R2. Publishing a bundle whole, and never over another

_Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-008 and FR-069. A bundle is assembled in staging, then published under the project lock: the publish refuses if the target exists, calls `os.rename` and syncs the folder. The no-replace calls, the folder handles and `storage.publish_unsupported` below are history._

- **Decision**: a bundle is assembled in a folder under `.benchhand/staging/`, on the same file system as
  `sealed/`. Every file and the folder are synced, and the manifest is written last. The folder is then
  renamed onto its target with a no-replace rename, and the parent is synced: `renameat2(RENAME_NOREPLACE)` on
  Linux and `renameatx_np(RENAME_EXCL)` on macOS, through `ctypes`, both relative to folder handles from R16's
  walk, never by path. Any entry at the target, an empty folder
  included, makes the rename fail with `EEXIST`, and the publish is refused as `version.label_taken` or
  `bundle.exists`. The entry stays as it is. Where the file system doesn't support the call (`EINVAL` or
  `ENOTSUP`), the publish is refused with `storage.publish_unsupported`, naming the file system. There is no
  fallback (analyze check S9).
- **Recovery**: a folder at a target that holds no `manifest.json`, for example an empty one that a git checkout
  left behind, is reported by verification as `version.file_missing` for `manifest.json`. The user removes
  it; benchhand never does, because it can't tell it from another writer's work. The next label counts that
  folder, so a label is still never reused.
- **Rationale**: a reader sees either no bundle or the whole bundle (FR-008), and two writers that race for one
  target leave exactly one bundle (FR-048, SC-008). This holds without the lease, so a deleted database can't
  corrupt history. Plain POSIX `rename(2)` replaces an empty target folder, which plan-review S9 showed the
  earlier reasoning ("a published bundle is never empty") didn't cover: the target may be an empty folder
  that no publisher made. The platforms are macOS and Linux, and Windows runs the core in the Linux container
  (spec 010, FR-069).
- **Alternatives**:
  - Plain `os.rename`: it replaces an empty target (S9).
  - A `<target>.publishing` marker made with `O_EXCL`, then a check and a plain rename, where the no-replace
    call is missing: it coordinates only the publishers that take part. An empty folder that git or the user
    creates after the check is still replaced (analyze check S9).
  - Writing in place and publishing by the manifest alone: a reader would see a partial folder (FR-008).
  - A copy under the lease alone: a lost lease would let two writers mix one folder (FR-048).

## R3. Hashing

_Partly superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-009. Sealing hashes the bytes it writes, and elsewhere a memo of path, size and `mtime_ns` MAY skip rehashing an unchanged file. The "no memo" statements below are history._

- **Decision**: seal, verify, freeze and the presence check stream every file through `hashlib.file_digest`
  with sha256. There is no fingerprint memo in this spec. It arrives with the `facts` table in Phase 4, and
  seal-class work never reads it (FR-009).
- **Rationale**: FR-009 and IR-191. The lamp-arm record is about 184 KB of authored text and 28 MB of unique
  bytes (ADR-0023 Context), so hashing everything takes well under a second on the measured machine
  (estimate).
- **Alternatives**: a size and mtime short cut. Rejected by FR-009.

## R4. The object store and its garbage collection

_Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-034 and FR-035. An object is written under a temp name and renamed to its sha256 name. GC holds the project lock (FR-069) and skips an unreferenced object younger than 24 hours. The pins, the object-store fence and `storage.collect_deferred` below are history. The link-count rule stays as a safety net (lead decision, 2026-12-21, reversible): ADR-0026 removed the pins, not the guard's safe direction, and collection keeps an object whose link count isn't 1._

- **Decision**:
  - **Layout**: an object is `.benchhand/objects/sha256/<sha256>`, in one flat folder, read-only (mode
    0444).
  - **Put**: the bytes go to a temporary file in `objects/sha256/`, which is synced and hashed. The temporary
    file is linked to the pin `objects/pins/<holder>/<sha256>`, where the holder is the process identity and
    the operation, and then to the object's name with `os.link`. The temporary file is then removed. When the
    name exists, the existing object's bytes are hashed. If they match, the put is a hit, and the existing
    object is linked to the pin; a link that fails because a collection removed the object in between restarts
    the put. If they don't match, the put is refused and the object named as changed. An object is complete
    and matches its name before any manifest names it (FR-034).
  - **Pins** (plan-review S3): a pin is an extra hard link inside `objects/`, so it always works, even when the
    bundle side falls back to a copy. It holds the object's link count above 1 from the put until the
    manifest that names the object is durable; then the writer removes its pins. The pin needs no database.
  - **Link into a bundle**: `os.link(object, target)`. On `EXDEV`, `EPERM`, `EMLINK` or `ENOTSUP` the bytes
    are copied, and the copy is hashed against the object's name (FR-033).
  - **The roots of garbage collection**: the sha256 values that are named by any of these:
    - a sealed manifest under `sealed/**`;
    - a staged build's `build.json` or a staged result's manifest under `staging/`;
    - a borrowed part, an empty set until Phase 4 part sourcing.

    A manifest that can't be read, or that breaks FR-064's budget, stops the collection with a named finding,
    and nothing is removed.
  - **What may go**: first, the pin folders whose holder's process is gone are removed. Then an object that no
    root names and whose link count is 1 may go, which means no bundle, staging folder or live pin holds a
    hard link to it. The link-count rule keeps the objects of a running build, whose manifest isn't written
    yet, and the pin keeps an object whose writer had to copy (FR-035).
  - **Who runs it** (FR-068): the seal, after its cleanup, and a library entry point. Spec 004's job-service
    start doesn't run it, and nor does a project open. A collection failure is a warning in the seal's result
    and doesn't fail the seal. Bead `bhn-98o`'s kill test calls the entry point itself.
  - **The fence** (FR-035, FR-069; analyze check S3): a writer takes the object store's fence, `flock(LOCK_SH)`
    on its handle of `objects/`, before its first `put`, and holds it until it has removed its pins. A
    collection takes `flock(LOCK_EX | LOCK_NB)` on the same folder before it removes dead pins and scans the
    roots, and holds it to its last removal. It skips its removals with `storage.collect_deferred` when a
    writer holds the fence. A writer's process exit drops its share, so a dead writer never defers a
    collection. The seal drops its own share before step 13 collects.
  - **The race the fence closes**: without it, a collector could scan the roots before a copied bundle's
    manifest landed, and then read the link count after the writer had removed its last pin, so a durable
    reference by copy would be missed. With the fence, the scan and the removals can't overlap a writer's span
    from `put` to pin removal, and the pins keep a live writer's objects that no manifest names yet. The test
    forces each interleaving of put, link or copy, publish, pin removal and collect, the scan before a copied
    manifest lands with the pin removed before the link-count read included, with a live staged reference and
    with the database unavailable.
  - **`objects_index`**: a derivable table of each object's sha256, size, media type and last use, and of the
    bundles that name it. Publishing and collection refresh it, and nothing trusts it alone. Collection works
    from the manifests even when the table is empty or the database is gone (SC-010).
- **Rationale**: FR-032 to FR-036 and SC-005. The oracle cases are `reference/skills/cad-model/tests/test_store.py:55`,
  `:68`, `:81`, `:104` and `:136`, and `reference/skills/cad-record/tests/test_store.py:103`, `:185`, `:949`,
  `:977` and `:984`.
- **Alternatives**:
  - Two-level fan-out, `sha256/ab/<sha256>`. Not needed for thousands of objects. It can be added without
    touching a seal, because a manifest names an object by its sha256, never by its store path.
  - Collection from `objects_index` alone: rejected by FR-035.
  - Refusing to collect while any staging folder exists: that is the prototype's IR-202 failure.

## R5. Staged builds and staged results

_Partly superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-045, FR-061 and FR-069, and spec 004 FR-052. Publication, admission and cleanup hold the project lock. The `build:<job-id>` lease, the per-build fence, the `.removing-<job-id>` rename and the folder-handle admission below are history._

- **Decision**:
  - **Layout**: a build that runs as job `<job-id>` assembles `.benchhand/staging/<job-id>/`:
    - `build/`, its outputs, with the binaries linked from the object store;
    - `build.json`, its staged build manifest;
    - `results/<kind>/<S>/`, the staged check results that bind to it.
  - **The complete mark** is `build.json`. It is written last, by an atomic rename. A folder without it is
    incomplete, which is the mark spec 004 reads (its FR-033 and FR-038). The build writer creates `results/`
    just before it writes `build.json`.
  - **The removal protocol** is spec 004's FR-052 (commit `2bb68fa8`): its start takes the staged build's
    fence without waiting, checks the folder and the absence of `build.json` again, and renames the folder
    to `staging/.removing-<job-id>/` before it deletes it. The writer creates `staging/<job-id>/` once, at
    the build's start, and never recreates it; under the fence it finds the folder by name, so a build whose
    folder was removed fails with `staging.build_gone`. The dot keeps `.removing-*` out of the job-id
    pattern, so the seal never lists it, and collection treats it as stale and is never blocked by it.
  - **The job id** is an argument from the build's caller, which runs the build as a job (spec 004). The
    writer doesn't make job ids, so nothing changes here when spec 004's journal lands.
  - **The lease**: the build holds `build:<job-id>` (R12) from its start. Under the build's fence,
    `flock(LOCK_EX)`, it renews the lease and writes `build.json`, and it stops without writing it on
    `lease.lost` (FR-047).
  - **The record inputs** are hashed when the build starts and again when it ends. A difference fails the build
    with each changed path and the record root (FR-019, bead `bhn-dap`, oracle
    `reference/skills/cad-model/tests/test_cad_model.py:3504`).
  - **The build digest** is the sha256 of `build.json` in RFC 8785 canonical JSON. It is computed by spec
    011's `benchhand_core.middleware.digest`, the one JCS function of the repo (spec 004, FR-020; spec 011,
    research R5). A copy of `build.json` is sealed into the version, so the digest stays checkable after the
    staging folder is gone.
  - **A staged result** is written by the check tool through this spec's writer. It is assembled beside the
    build and renamed into `results/<kind>/<S>/` of the build it ran against, by the same no-replace rename as
    a bundle. Its manifest is the bundle manifest, with the build digest and the sha256 of each other input it
    read. It names artifacts by sha256 (FR-055).
  - **Admission** (FR-061, FR-069; analyze check C4): the writer takes the build's fence, `flock(LOCK_SH)` on
    a fresh handle of `staging/<job-id>/`. Under it, it opens `results/` by name from that handle, creates
    `results/<kind>/` without creating `results/` itself, inserts its trust row and renames the result in. It
    never admits through a folder handle it opened before taking the fence, because a rename of `results/`
    doesn't stop a writer that already holds its handle. If the build's folder is gone, the write fails with
    `staging.build_gone`. If a seal has taken the results (R6), `results/` is gone under the fence, and the
    writer answers `staging.build_taken`, whose next action is a check of the sealed version (FR-061).
  - **The writer's trust row** (FR-062; analyze check S2): inside the admission, the writer first inserts a
    `staged_results` row with the build digest, kind, subject and manifest sha256, and then renames the
    result in. A writer killed between the two leaves a row with no result, which credits nothing, and the
    seal's exclusive take can't run between them. When the database is unavailable, the result is still
    published, and the writer says that the seal won't carry it. A result with no matching row is
    `writer_unverified` at the seal, so a result that was only dropped into `results/` is never credited, and
    a restart keeps every row. The rule trusts benchhand's writer and guards against a result that didn't come
    through it. Another process of the same user could write the table too, and is outside the rule.
- **Rationale**: FR-022 and FR-054 to FR-058, and spec 004 FR-033 and FR-038. Putting a result beside its
  build lets the seal remove a build with its results in one step (FR-058). It also keeps a result of an
  older build from being mistaken for one of the latest.
- **Alternatives**:
  - `.partial-<PID>` names, the prototype's shape: rejected by the owner's clarify answer (named by job id).
  - Results in their own staging tree, keyed by build digest: two trees to keep in step, for no gain.
  - A separate `COMPLETE` marker file beside `build.json`: two files for one fact.

## R6. The seal, step by step

_Partly superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-060, FR-061 and FR-069. The seal holds the project lock from its policy check to the end of its cleanup, and chooses its build and label after recovery, under that hold. A second seal over the same one build gets `storage.busy` or `version.no_staged_build`; `version.label_taken` is only for a label already taken. The `seal:<label>` lease, the per-build and version fences, `version.seal_busy`, the `SafeRoot` walk and the pins below are history._

- **Decision**: `version.seal`'s service runs these steps. A failure before step 9 leaves staging and
  `sealed/` unchanged (FR-058), and a cancellation or a full disk is a failure (FR-064). Step 9 is the commit
  point (FR-060):
  0. Check the tool rules: the main line (R8) and no unresolved label collision (R9). A refusal here writes
     nothing, so an interrupted earlier seal also stays as it was (analyze check C1). The stage check isn't
     here: spec 011's chain applies spec 001's stage check to class `seal`.
  1. Recover, from the seal intents alone, with no database (FR-060). For each `staging/<job-id>/seal.json`,
     take the build's fence with `flock(LOCK_EX | LOCK_NB)`. A held fence means a live seal wrote the intent,
     and the call refuses with `version.seal_busy`, naming the label. A free fence means that seal's process
     is gone, because the lock ends with its process. For an abandoned intent:
     - **committed**, its version folder and that folder's `manifest.json` published: first compare the
       sha256 of that `manifest.json` with the version digest in the intent; a difference answers
       `version.check_conflict`, naming the version, and changes nothing. Then take the lease
       `seal:<V>`, hash the version's files against its manifest, and write the missing claim. For each
       listed check, hash every file of its staged result in `results.taken/` against the staged manifest,
       and that manifest against the listed sha256. A match is carried and anything else is
       `version.carry_lost`. A check already at its target with the same bytes is accepted; with other bytes
       the call refuses with `version.check_conflict`, naming the path. Then restore the managed files and
       clean up as step 13 does;
     - **not committed, build still complete**: remove the intent and hand the results back;
     - **not committed, build gone**: remove what is left of the folder and answer `version.seal_incomplete`,
       whose next action is a new build.

     A version folder with neither a claim nor an intent gets its claim once its files hash to its manifest.
     Each completion reports `version.recovered`. Carry-forward isn't judged again.
  2. Take the latest completed staged build in the order `(completed_at, job_id)` whose build digest no label
     claim names, and compute the next label (R8). A build that a claim names was sealed already and is
     cleaned up, never sealed twice. With no such build, a call that completed a recovery answers with that
     version and `version.recovered`, so a retry needs no new build; otherwise it answers
     `version.no_staged_build`.
  3. Take the lease `seal:<label>` (R12). A second seal of the same label is refused, naming the holder. Then
     take the build's results under its fence, `flock(LOCK_EX)` on `staging/<job-id>/` (FR-069): rename
     `results/` to `results.taken/` and list what it holds. That rename is the cutoff of FR-061. The list is
     what step 6 judges. A result writer that comes after finds no `results/` under the fence and is refused
     with `staging.build_taken`; an entry that appears in `results.taken/` later isn't on the list.
  4. Snapshot the record. Walk `design/` through `SafeRoot` (R16), skipping junk, and copy each file into the
     seal's assembly folder while hashing the bytes written. Compare the hashes with the build's recorded
     inputs, and refuse on any difference, naming each path and the record root. The next action is a rebuild.
  5. Lay down the build's outputs: text is copied and hashed as written, binaries are linked from the object
     store under a pin, or copied and hashed. An output whose hash differs from `build.json` refuses the seal
     with `version.build_changed` (FR-062).
  6. Judge each listed staged result for carry-forward (R7).
  7. Hash the record again. Any change since step 4 refuses the seal the same way (FR-019).
  8. Write the manifest from the hashes of steps 4 and 5 into the assembly folder. Take the build's fence,
     `flock(LOCK_EX)` on `staging/<job-id>/`, and hold it until step 13's staging cleanup ends. Write the seal
     intent to a temporary file, `fsync` it, rename it to `staging/<job-id>/seal.json`, and `fsync` the
     folder: the label, the version digest, the build digest and each carried check by kind, subject and
     staged manifest sha256 (data-model.md, Seal intent). The intent is durable before the commit point.
  9. Under the fence of `sealed/versions/`, `flock(LOCK_EX)`, renew the lease, stop on `lease.lost`
     (FR-047), and publish `sealed/versions/<V>/` by the no-replace rename (R2). This is the commit point
     (FR-060): once the rename succeeds the version counts as published. Then `fsync` `sealed/versions/`; a
     failed `fsync` doesn't undo the commit, and the seal goes on and answers success with the warning
     `storage.durability_unconfirmed`. Then remove the seal's pins and drop its share of the object store's
     fence.
  10. Write its label claim (R9), by an atomic rename.
  11. Publish each carried result the intent lists as `sealed/<kind>/<V>/<S>/`, one bundle at a time.
  12. Restore the managed files and report any restore (FR-030). Then `fsync` the claim, its folder, each
      carried bundle and its folder, so they are durable before step 13 discards the intent.
  13. Remove every staged build before the sealed one in the order, with its results, and every staged build
      that a label claim names, always excluding the build that holds this seal's intent. Then remove the
      sealed build's intent, and only then its results, outputs and
      folder. Release the build's fence. Then run garbage collection (FR-068), refresh `objects_index`, report
      the bytes staging still holds, and release the lease.

  On a refusal before step 9, the seal removes its intent if it wrote one and renames `results.taken/` back to
  `results/` before it answers, so staging is as it was. From step 9 on, a cancellation is honoured only
  after step 12, and a failure answers `version.seal_incomplete` with the version and the steps left. In step
  13, a staging cleanup failure is the warning `storage.cleanup_failed` and a collection failure is a
  collection warning (FR-068); neither fails the seal.
- **The seal's assembly folder** is `.benchhand/staging/.bundle-<hex>/`, the folder `assemble_bundle` makes
  for every bundle. The dot keeps it outside the job-id pattern, so spec 004's start-up removal never judges
  it. Only the seal assembles a bundle whose manifest names a sealed path, and it holds the project lock while
  it does, so the next seal, under that lock, removes each such folder as a dead seal's. A folder with no
  manifest yet may be a live check writer's assembly, made outside the lock, so it stays. If that dead seal
  had taken a build's results and wrote no intent, the next seal also renames its `results.taken/` back.
- **Publish boundaries and what a reader sees** (FR-060):

  | Killed after | A reader sees | The next seal |
  | --- | --- | --- |
  | any step before 8 | nothing new | removes the assembly folder and hands the results back |
  | step 8 | nothing new | removes the intent and hands the results back |
  | step 9 | the version; no claim yet | writes the claim and carries the listed checks (step 1) |
  | step 10, or during step 11 | the version and its claim; some carried checks | carries the rest the intent lists |
  | step 11 or 12 | the version, claim and carried checks | restores the managed files and cleans up |
  | during step 13, after the intent's removal | the same | removes the build as one that a claim names (step 2) |

  While the seal that wrote an intent still runs, at any of these points, its fence is held and a second seal
  refuses with `version.seal_busy` instead of recovering it.

  A carried check that hasn't landed is not assessed by the evidence assessment, never pass (RULE-34). If the
  staged build is gone, for example because someone deleted staging, the missing checks stay missing, and a
  check of the sealed version can add them (FR-067).
- **Rationale**: FR-015 to FR-019, FR-023, FR-024, FR-054 to FR-062, and the edge cases "A build completes while
  a seal runs" and "A seal is killed between writing the bundle and publishing it". Plan-review C1 found that
  the earlier order published the version, its claim and its carried checks without saying when a reader may
  use the version or how a kill is completed. The analyze check (C1, T2, S4) then found that recovery wrote
  before the policy check, that a failure after the commit point had no defined outcome, and that recovery
  judged carry-forward again from staging and the database. The intent records what the seal committed to
  carry, so recovery doesn't depend on either. The re-check of `214c601c` then found that recovery could take
  over a live seal's intent, that a retry needed a new build, and that recovery trusted a manifest digest
  without hashing the files. The fence held from the intent to the cleanup tells a live seal from an abandoned
  one without the database, and recovery hashes every listed file.
- **Alternatives**:
  - Telling a live seal from a dead one by the `seal:<V>` lease or the process identity in the intent.
    Rejected: the lease is gone with the database, and a pid can be reused.
  - Recording the carried checks in the version's own manifest. Rejected: the version digest would then
    depend on the carry-forward judgement, and the claim and approvals cite that digest (FR-059).
  - Re-judging carry-forward at recovery. Rejected: the `staged_results` rows may be gone, which would turn a
    committed carry into a rerun or, with a forged row, a different set (analyze check C1).
  - Publishing the carried results first. Rejected: a kill would then leave `sealed/checks/<V>/` for a label
    that has no version, and the next seal of `<V>` would find its result path taken.
  - Making the claim the commit point. Rejected: every reader would have to look for the claim before it used a
    version, and the claim holds nothing the version folder doesn't.
  - A `sealing` marker file instead of renaming `results/`: a result writer could check the marker, lose the
    race, and publish after the seal listed the results.

## R7. Carry-forward

- **Decision**: a staged result in `results.taken/` is carried when its build digest is the sealed build's, its
  staged manifest verifies, its `staged_results` row matches its manifest sha256 (FR-062), and each input it
  recorded matches the snapshot's bytes. Its files are copied byte for byte and hashed as written. Its sealed
  manifest keeps `files`, `inputs` and `build_digest`, and adds `path`, `kind`, `version` and
  `version_manifest_sha256`, the version digest (FR-059). Otherwise it is listed as not carried, with one of
  the reasons `other_build`, `changed_input`, `manifest_unverified` or `writer_unverified`, and with the changed
  inputs for `changed_input`. The results of every other staged build are listed as `other_build`. No check is
  rerun (FR-056).
- **Rationale**: FR-055 to FR-057 and the spec's assumption "Carry forward, not rerun".
  `version_manifest_sha256` is the binding that the evidence reader checks today
  (`contracts/record/bundle-manifest.tsp:22`), so a carried result reads like any version-bound bundle.
- **Alternatives**: a sealed manifest that only points at the staged one. Rejected: the staged one is removed
  (FR-058).

## R8. Labels and the main line

_Partly superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-023. The branch comes from `git symbolic-ref -q HEAD` with a timeout, and a confirmed non-repository is on the main line. The direct `.git` parsing, the 64 KiB read limit, `version.git_unsupported`, `version.git_unreadable` and the "fail closed" rule below are history._

- **Decision**:
  - **The next label** is one more than the highest label among the folders and label claims under
    `sealed/versions/`. With the `record-migration` flag on, `hw/versions/` counts too, so a new seal never
    reuses a prototype label (FR-016).
  - **The current branch** is read from the git metadata directly, with no subprocess. The service finds the
    nearest `.git` above the project and reads only these, each through `SafeRoot` (R16) as a regular file of
    at most 64 KiB (an estimate): the `.git` file's `gitdir:` line for a worktree, the `HEAD` of the folder it
    names, and that folder's `commondir` when present. The `gitdir:` target must be one of the two supported
    layouts (FR-023; analyze check S7): a linked worktree's admin folder, `<common>/worktrees/<name>/`, whose
    `gitdir` file names this project's `.git` file back and whose `commondir` leads to `<common>`; or a
    submodule's folder, `<super>/modules/<path>/`, where `<super>` is the git folder of a repository that
    contains the project. The back-reference is one more regular file under the same limit. Any other target,
    even one that holds a valid `HEAD`, gives `version.git_unsupported`, naming the target; nothing else under
    it is read. A symbolic ref names the branch. A
    detached `HEAD` is not on any branch, so the seal is refused. A project with no `.git` above it is outside
    git and always on the main line (FR-023).
  - **Fail closed** (plan-review S7): a `.git` that is malformed, larger than the limit, unreadable, a link, or
    whose `gitdir:` names no readable folder gives `version.git_unreadable` and refuses the seal. It never
    counts as outside git, because that would let a broken repository seal off the main line.
  - **Where the main line is recorded**: `design/product.yaml`, as `storage.main_line`, written by the storage
    setup operation (FR-066), which spec 009's `benchhand setup` calls from phase 3 (lead decision 003-Q2).
    Without it, a seal in git is refused with `version.main_line_unset`.
- **Rationale**: reading `HEAD` costs one file read and needs no git binary in the container. Recording the
  branch in `design/` puts it in git, so every clone agrees on it. A clone that is checked out on a feature
  branch is then refused, which is what FR-023 is for.
- **Alternatives**:
  - Running `git symbolic-ref`: it needs git on `PATH` in every runtime, and a subprocess per seal.
  - Recording the branch under `.benchhand/`: each clone's own setup would record its own branch, and a
    feature-branch clone would count as the main line.
  - Using the remote's default branch: not every project has a remote.

## R9. Label collisions after a merge

- **Decision** (owner answer 003-Q1): next to each version folder, the seal writes a label claim,
  `sealed/versions/<V>.<version-digest-prefix>.claim.json`. It holds the label, the version digest and the build
  digest. Two seals of one label then have two claim files with different names, so a git merge keeps both
  without a conflict on them. Validation reports a collision when two claims name one label, and names both
  seals: their version digest, build digest and claim path. The next seal and the next freeze are refused
  until it is resolved (FR-024).

  The owner's resolution: the user deletes the losing claim in git, and the other seal stands. The collision is
  resolved once `<V>/` verifies against the one claim left. The removed seal stays in git history. A version
  folder without any claim, which an interrupted seal leaves (R6), gets its claim from the next seal; until
  then, validation computes the claim from the folder's manifest.
- **Rationale**: without a file per seal, git turns two seals into an add/add conflict on `manifest.json`. Once
  the user picks one side, the other seal leaves no trace, and FR-024 can't name both. The claim is sealed
  text, so the managed ignores track it (FR-027).
- **Alternatives**:
  - Reading git's conflict stages (`git ls-files -u`): it works only until the conflict is resolved.
  - A version folder name that carries the digest: it breaks the `sealed/versions/<V>/` path that FR-015 and
    every digest use.
  - Resolving through a decision record: it adds a dependency on the approvals spec's decision writer (item
    16). Offered as option (b) of Q1.

## R10. The managed files and the storage choice

- **Decision**:
  - **The storage choice** is `storage.sealed_binaries` in `design/product.yaml`: `ignored`, `lfs` or `git`.
    An absent value means `ignored` (FR-028).
  - **`.benchhand/.gitignore`** ignores every entry of `.benchhand/` (`/*`). It then un-ignores itself,
    `.gitattributes`, the `sealed/` tree's folders, `*.json`, `*.yaml`, `*.csv` and `*.md` under `sealed/`, and
    every file under `sealed/versions/*/record/`, whatever its extension (plan-review C2). Under `lfs` and `git`
    it also un-ignores the binary extensions of FR-032 under `sealed/`. The object store, staging, the
    database, `rules/`, `work/` and `logs/` stay ignored whatever the choice.
  - **`.benchhand/.gitattributes`** marks `sealed/**` with `linguist-generated -diff -text`, so a checkout with
    `core.autocrlf` or an `eol` rule changes no hashed byte. Under `lfs`, it routes the binary extensions under
    `sealed/` through `filter=lfs diff=lfs merge=lfs -text`, and a later line takes `sealed/versions/*/record/**`
    back out of LFS (FR-029).
  - **Restore**: setup and every seal compare each file's bytes with the content rendered from the storage
    choice. When they differ, the file is rewritten atomically, and the result lists it (FR-030).
  - **Absent bytes in a clone**: a listed generated binary that is missing under `ignored` is reported as not
    assessed, and the bundle's text still verifies (FR-011). Under `lfs`, a binary counts as absent only when its
    file parses as an LFS pointer, a `version https://git-lfs.github.com/spec/v1` line, an
    `oid sha256:<64 hex>` line and a `size` line, at most 1 KiB, whose object ID equals the manifest's sha256. A
    malformed pointer, or one with another object ID, is `version.file_changed` (plan-review S6). Under `git`,
    a missing binary is a missing file. A record snapshot file is never absent: it is tracked under every
    choice.
- **Rationale**: a `.gitignore` in `.benchhand/` governs only paths below it, so the top-level `.gitignore`
  stays untouched (FR-026) and nothing in `design/` or `releases/` can be ignored by it (FR-031). A rule in
  `.benchhand/.gitignore` takes precedence over the top-level one for paths below it, so a top-level `*.step`
  rule doesn't drop a supplier STEP from a version's record snapshot. A pointer is told apart from real bytes
  without running git, and its object ID binds it to the manifest, so wrong bytes can't pass as merely absent.
- **Alternatives**: a managed block in the top-level `.gitignore`: rejected by ADR-0023 Decision 3.

## R11. The state database

_Partly superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-040, FR-041 and FR-043. A corrupt file is moved aside with its `-wal` and `-shm`, never deleted, `jobs` is a kept table, `leases` is gone, and storage sets no private modes. The whole-file `user_version` and its rationale, the per-table version rule, the private-modes and reset bullets, the `leases` registration and the "deleting costs time only" rationale below are history. Each disposable table carries its own version, and a version mismatch drops and recreates that table alone (FR-040 to FR-043)._

- **Decision**:
  - **Location**: `.benchhand/state.sqlite` by default. When the edge passes a state directory, read from
    `BENCHHAND_STATE_DIR`, the database goes to
    `<dir>/<first 32 hex of sha256(resolved absolute project path)>/state.sqlite`. Beside it, a `project`
    text file holds that path. A subfolder whose `project` file names another path is never opened, and the
    service reports it (FR-042). The subfolder names are hex, so they can't clash with spec 011's
    `logs/audit/` in the same directory.
  - **The user folders** (ledger 003-M11, 010-M5): one helper returns the user state folder, the value the edge
    passes from `BENCHHAND_STATE_DIR` or else `platformdirs.user_state_path("benchhand")`, and the user cache
    folder, `platformdirs.user_cache_path("benchhand")`. Spec 011's no-project audit and spec 010's provider
    environments take their folders from it. Only the edge reads the environment.
  - **Private modes** (FR-065): the state subfolder is created mode 0700, and its `project` file, the database
    and its `-wal` and `-shm` files 0600. `.benchhand/logs/` is created 0700 when this spec creates it.
  - **Open**: `journal_mode=WAL`, `busy_timeout` of a few seconds, and `PRAGMA quick_check`. The schema version
    is `PRAGMA user_version`, a single integer for the whole file (history; FR-041 versions each disposable table).
  - **Reset**: a file that won't open, fails `quick_check`, or has a `user_version` other than this
    benchhand's is deleted with its `-wal` and `-shm` files. A fresh one is created, and an `info` finding,
    `state.database_reset`, names the reason (FR-041). There are no migrations, because every table is
    derivable or disposable (FR-040).
  - **Unavailable**: a database that is locked past the timeout, or read-only, yields an unavailable state
    with its reason instead of an exception. Spec 004 runs jobs from memory then (its FR-007), and the storage
    services work without leases, the index and new trust rows (R12, R4, R5).
  - **Tables**: each table's owner registers its schema with the database module, and learns from the registry
    whether the database is available, with the reason (ledger 004-M7). The schema version is raised whenever
    any registered table changes (history: FR-041 versions each disposable table). Phase 2 registers `jobs` (spec 004), `objects_index`, `object_uses`, `leases`
    and `staged_results`, and no audit table (FR-043).
- **Rationale**: FR-039 to FR-043 and SC-006. The edge reads the environment, just as it evaluates flags
  (constitution, feature flags), so the core stays testable with a temporary directory.
- **Alternatives**:
  - History, superseded by FR-040 to FR-043:
    - Migrations per table: unnecessary for disposable data, and a second code path.
    - Moving a bad file aside instead of deleting it: it keeps a torn file nobody reads. Deleting costs time
      only. FR-041 now moves a corrupt file aside, because `jobs` is kept.
    - A per-table schema version, rejected for a single `user_version`. FR-041 now versions each disposable
      table, so one can be rebuilt while `jobs` stays.

## R12. Leases

_Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-046 to FR-048 (removed) and FR-069. The project lock replaces the leases, the publish fences and the heartbeat. The whole section below is history._

- **Decision**:
  - **The row**: a `leases` row holds the subject, the acquisition token, the holder's process identity (pid
    and start identity, `benchhand_core.jobs.identity`), the host, the start time and the last heartbeat. The
    subjects are `build:<job-id>` and `seal:<label>`.
  - **Acquire**: a `BEGIN IMMEDIATE` transaction reads the row. A free subject is taken with a fresh random
    token. A live holder refuses the request with its pid, host and start time, and a next action (FR-046). A
    holder is live when its process runs with that identity and its heartbeat is recent. A holder on another
    host is judged by its heartbeat alone. A stale row is taken over with a new token, and the result reports
    the takeover (FR-047).
  - **Heartbeat**: a daemon thread renews the row every 5 s, by an update that matches the subject and the
    token. A row whose heartbeat is older than 30 s is stale (estimates, per the spec's "Lease timing"
    assumption). Release deletes the row only when the token matches.
  - **A stale holder** (plan-review S8): a renew that matches no row means the lease was taken over. The lease
    object records `lease.lost`, and the holder checks it at its publish point: the build before it writes
    `build.json`, the seal before it publishes its version (R5, R6). Correctness still rests on the rename of R2,
    not on the lease (FR-048).
  - **The publish fence** (FR-047, FR-069; analyze check S8): a takeover could land after the holder's last
    renew and before its publish. So the holder's final renew and its publish run under one fence, the
    build's `staging/<job-id>/` or the seal's `sealed/versions/`, and a takeover takes the same fence before
    its `BEGIN IMMEDIATE`. Then a takeover can land only before the renew, which fails with `lease.lost`.
    Otherwise it lands after the publish, and the taker finds the result: a build's `build.json`, or a seal's
    version folder, which refuses it with `version.label_taken`. The fence is held for one renew and one
    rename, never across the work.
  - **No database**: the work runs without a lease, and an `info` finding says so. The rename of R2 still keeps
    one writer per label (FR-048).
  - **Migrate**: none. Migrate is deprecated, and its apply refuses (owner answer 003-Q4, R13).
- **Rationale**: FR-045 to FR-049. The oracle case is `reference/skills/cad-flow/tests/test_process_lifecycle.py:333`:
  a guard refuses only while its holder runs.
- **Alternatives**: `fcntl` locks on a file as the run guard. Rejected by FR-049, and they don't name a
  holder. The fences of FR-069 aren't a run guard: they lock a folder that already exists, for one short
  step, and leave the holder's name to the lease.

## R13. The `hw/` to `design/` rename, and reading prototype history

- **Decision**:
  - **Paths**: one `ProjectLayout` value gives every path of the three zones. The record service, the evidence
    reader, migrate, validation and the tests take their paths from it (bead `bhn-aef`).
  - **The flag**: the edge evaluates `record-migration` once and passes the result to the layout as
    `legacy_record`. With it off, nothing reads `hw/`. With it on, the evidence reader verifies
    `hw/versions/`, `hw/checks/` and the other prototype bundle folders where they lie, and a prototype digest
    with `hw/` keys verifies (FR-002, FR-005, FR-013).
  - **Migrate** (owner answer 003-Q4): migrate is deprecated, and nothing is built for it. Its dry run and its
    rules stay, because the in-memory upgrade of sealed version 2 snapshots uses the rules. Its apply,
    `--resume` and `--undo` refuse with `migrate.deprecated` and write nothing, so no code path writes under
    `hw/` or puts a migrate file in `design/`. `docs/contract/record-migration.md` records the future rule: an
    apply copies the authored files from `hw/` to `design/` and leaves `hw/` untouched. Spec 46, record
    migration, builds it.
- **Rationale**: the constitution lets only the edge evaluate a flag. One layout value is the single source of
  the zone paths.
- **Alternatives**: a module-level constant per zone. That is how `record/documents.py:28` holds `hw/` today,
  and why the rename touches many files.

## R14. Where the object store sits under constitution III

- **Decision** (owner answer 003-Q3): the object store is part of the version service in the core, as
  the catalogue places it (`object-store`, layer `core`, phase 2). Its interface is the `ObjectStore` protocol
  in `benchhand_core.storage.objects`, and the filesystem store is the one implementation. The `store`
  provider kind (`store/put`, `store/get`, `store/list`, Phase 4, `store-fs`) and the open question
  `artifact-placement` decide later whether providers place artifacts through it.
- **Rationale**: constitution III puts "artifact storage" behind a provider interface. ADR-0023 makes the store
  per project and hard-linked into the sealed bundles, and Phase 2's freeze needs it before the provider
  runtime exists (design plan, Steps, Phase 4). The protocol is the swap point, so a Phase 4 provider can take
  over without changing a seal. The plan records this as a justified exception in Complexity Tracking.
- **Alternatives**: waiting for the Phase 4 provider runtime. That leaves the Phase 2 freeze without sealed
  versions.

## R15. Tests and oracle cases

- **Decision**: each kind of test follows `docs/testing.md`, and every test uses a temporary project with
  synthetic files or a copy of the public lamp-arm fixture (`reference/examples/lamp-arm/`).
  - Real git, through the git CLI, appears only in tests: the managed-ignore, clone, branch and merge cases.
  - Real processes appear in the kill and race tests, against the one project lock (FR-069). SC-013 runs once
    per boundary, database state and kill variant (since 2026-12-20). SC-007 runs once, SC-008 once for each
    named outcome and SC-014 once for each of its two lock orderings; the counts of 20, 20 and 5 this decision
    first gave are superseded by the amendments of 2026-12-20 in the spec (bead `bhn-4ryy0`).
  - One API test drives the whole path through the services: stage, check, seal, verify, clone, collect.

  The oracle cases ported, by file:
  - `reference/skills/cad-record/tests/test_layout.py`:
    - `:211`, the latest and the next version;
    - `:281`, publish seals a bundle;
    - `:339`, a missing member is stale;
    - `:444`, publish refuses foreign names and missing files;
    - `:466`, publish never clobbers;
    - `:519`, sealed folders neither gain nor lose files;
    - `:544`, junk and strays.
  - `reference/skills/cad-record/tests/test_store.py`: `:103`, `:185`, `:949`, `:977` and `:984` (R4).
  - `reference/skills/cad-model/tests/test_store.py`:
    - `:55`, `:68`, `:81`, `:104` and `:136` (R4);
    - `:277`, junk is never a build input.
  - `reference/skills/cad-model/tests/test_cad_model.py`:
    - `:545`, a version snapshots the record it was built from;
    - `:2213`, a version snapshots requirements, decision records and source bytes. Its "no ledger" part isn't
      ported, because FR-015 seals the whole record;
    - `:3504`, an edit during the build leaves nothing reusable (FR-019).
  - `reference/skills/cad-flow/tests/test_process_lifecycle.py:333`: a guard refuses only while its holder
    runs (FR-049, an `flock` that ends with its process). The lease cases aren't ported (R12 is history).
  - Not written under ADR-0026: tests for links, private modes, folder handles, object pins, leases, folder
    fences and `version.seal_busy`. These tests stand in their place. A lock wait that times out gives
    `storage.busy`. Two seals over one eligible build give one publication, and the other seal gets
    `storage.busy` or `version.no_staged_build`, never `version.label_taken`, which is for a label already
    taken. An admission after a take gives `staging.build_taken`. A corrupt database is
    moved aside with its `jobs` rows kept in the copy (FR-041).
  - The prototype digest case already on `main`, `packages/benchhand-core/tests/record/evidence/test_digest.py`
    with `lamp_arm_acceptance.412b5d9.json`, keeps verifying with `hw/` keys (FR-013).
- **Rationale**: these cases guard behaviour that benchhand still has. Prototype tests of `hw/.cad/`, the
  part store's record claims and release packaging aren't ported: the first two are gone in this layout, and
  release packaging is Phase 4.
- **Alternatives**: a fake file system. Rejected: hard links, renames and sync are the behaviour under test.

## R16. Path safety

_Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-063. The text below stays as history._

_Superseded by security cut S18 (bead bhn-5wqf.18): `benchhand_core.storage.paths`, with `ProjectAnchor` and `SafeRoot`, is deleted. A caller contains a path with `storage.inside`'s `inside` and reads a regular file with `read_regular`. History: the decision below._

- **Decision**: `benchhand_core.storage.paths` holds one `ProjectAnchor`, the project folder opened once by
  its path with `O_DIRECTORY`, and one `SafeRoot` per allowed root of FR-063, each reached from the anchor one
  part at a time with `dir_fd` and `O_NOFOLLOW`, so `.benchhand` or `design` replaced by a link is refused
  like any deeper part. The roots and their access are FR-063's list: `design/` (read, and the setup's write
  of `design/product.yaml`, and spec 001's swap of its effect targets), `sealed/`, `staging/` and `objects/`
  under `.benchhand/` (read and write), `.benchhand/flow/` for spec 001 (FR-070), `.benchhand/jobs/` for
  spec 004, `.benchhand/logs/`, the two managed files, `.benchhand/` itself (create the folders only), and
  `hw/` only with `legacy_record`. Spec 004's `jobs/<job-id>.fence` files are FR-069 fences, kept out of git
  and collection. Two roots have their own anchor: the git read (R8) opens the `.git` entry from the
  project anchor and the supported `gitdir:` target from its own path, then walks the same way; and the state
  subfolder (R11) is walked from the state folder. The database is the one exception, because stdlib
  `sqlite3` takes a path, not a handle. Before the open, the walk checks the database's folder a real folder
  and `state.sqlite` a regular file by `fstatat(AT_SYMLINK_NOFOLLOW)`, creating the file with `O_EXCL`
  through the folder handle when absent, and records both devices and inodes. The service opens the anchored
  absolute path, `os.stat`s it again and refuses on a changed device or inode, and checks that `PRAGMA
  database_list` names the same path. Before the open, each sidecar that exists, `state.sqlite-wal`, `-shm`
  or `-journal`, must pass `fstatat(AT_SYMLINK_NOFOLLOW)` relative to the anchored folder handle; a link or
  anything but a regular file refuses with `storage.state_unsafe`. SQLite then opens its sidecars by path inside
  that checked folder (FR-063). Every open,
  create, link, rename and removal is relative to a folder handle, one path part at a time, with `dir_fd` and
  `O_NOFOLLOW`. A path is a relative POSIX path with no `..`, no empty part, no absolute part and no NUL.
  Only regular files and folders
  are accepted; a link, a FIFO, a socket or a device at any part gives `storage.path_refused`. A manifest key is
  checked by the same rule before it is used as a path (FR-063). Each consumer's own test shows that it uses
  its root: setup, the managed files, logs, the git read and the state folder each refuse a link at an
  ancestor part.
- **Rationale**: plan-review S1 found that the no-link rule covered only the way to a bundle. A path that is
  checked and then opened by name can be swapped for a link between the two steps (CWE-367). Walking from an
  open folder handle without following links means a swapped part fails the open instead of leaving the root.
  The analyze check (S1) then found that the list left out the git metadata, the managed files, the logs and
  the state folder, and that opening a root with `O_NOFOLLOW` on its last part alone left its ancestors
  open. The anchor closes both. The database's boundary is narrower: a swap by another process of the same
  user between the second check and SQLite's own later opens isn't caught. That is outside the
  constitution's single-user threat model, and the second check catches any swap made before the open
  returns (re-check of `e1dfc952`, lead ruling 1).
  Spec 011's FR-065 applies the same walk to the files a tool reports; whether one module serves both is a
  `needs-011` item in analyze.md.
- **Alternatives**: `os.path.realpath` followed by a prefix check. Rejected: it is the check-then-use race.

## R17. Budgets, a full disk and cancellation

_Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-064. The text below stays as history._

- **Decision**: `benchhand_core.storage.bounds` holds the budgets (estimates, recorded in
  `docs/contract/storage.md` and checked in the phase doc): a manifest of at most 16 MiB and 100 000 entries, a
  tree walk of at most 64 levels and 200 000 entries, and a path of at most 4 096 bytes. A parse reads at most
  the budget plus one byte, and a walk stops at the limit, with `storage.budget_exceeded` naming it.
  `ENOSPC` and `EDQUOT` during an assembly, a `put` or a publish give `storage.disk_full`. A cancellation token,
  checked between files and before each publish step, gives `storage.cancelled`. Either way the assembly folder
  is removed, no target is published, and nothing that a manifest, a pin or a live staging folder holds is
  removed (FR-064). After a seal's commit point the version stands: a cancellation waits for step 12 of R6,
  and a full disk answers `version.seal_incomplete` (FR-060). The seal reports the bytes staging still holds, so a user can see what retained staged
  builds cost.
- **Rationale**: plan-review S4. A torn or hostile manifest, or a record with a deep tree, must not make
  a verify or a collection read without end, and a full disk must not leave a half-published bundle or
  delete live work.
- **Alternatives**: no budgets, relying on the machine's limits. Rejected: the failure would be a crash or a
  hang, not a named finding (constitution V).

## R18. Tunable limits (ADR-0024)

_Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-064. The text below stays as history._

_Superseded by security cut S18 (bead bhn-5wqf.18): `storage.max_path_bytes` is retired, and `storage/limits.py` with it. The read of a state subfolder's `project` marker has a fixed bound of 4,097 bytes, one past Linux's `PATH_MAX`. History: the table's `storage.max_path_bytes` row below._

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): each limit below is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `storage` table in `benchhand.toml`. Its
  default is unchanged. Its ceiling follows ADR-0024's starting rule, 16 times the default and 256 for a nesting
  depth, unless the table gives another value and its reason. A project's file may lower each one, and may raise
  only the ones the table marks (009 FR-074).

  | Name | Default | Ceiling | Project may raise | Source |
  | --- | --- | --- | --- | --- |
  | `storage.max_manifest_bytes` | 16 MiB | 256 MiB | no | FR-064, R17 |
  | `storage.max_manifest_entries` | 100,000 | 1,600,000 | no | FR-064, R17 |
  | `storage.max_walk_depth` | 64 | 256 | no | FR-064, R17 |
  | `storage.max_walk_entries` | 200,000 | 3,200,000 | no | FR-064, R17 |
  | `storage.max_path_bytes` | 4,096 | 4,096: Linux's `PATH_MAX`, the longest path that opens | no | R17 |
  | `storage.lease_heartbeat_s` | 5, minimum 1 | 10, so that the expiry stays at least 3 heartbeats | no | R12 |
  | `storage.lease_stale_s` | 30, minimum 30 | 480 | no | R12 |

- **Not tunable**: an LFS pointer's 1 KiB, which the Git LFS pointer format fixes (R10). The fence hold times
  and SQLite's `busy_timeout` have no number yet. Each becomes an entry when the task that sets it lands.
- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values.
