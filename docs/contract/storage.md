<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Project storage

Decisions: [ADR-0017](../adr/0017-contracts.md), [ADR-0023](../adr/0023-storage-layout.md), [ADR-0026](../adr/0026-threat-model.md). Schemas: [`bundle-manifest.tsp`](../../contracts/record/bundle-manifest.tsp), [`staged-build.tsp`](../../contracts/record/staged-build.tsp), [`label-claim.tsp`](../../contracts/record/label-claim.tsp), [`seal-intent.tsp`](../../contracts/record/seal-intent.tsp) and the `storage` block of [`product.tsp`](../../contracts/record/product.tsp). Sources: [spec 003](../../specs/003-project-storage/spec.md), its [data model](../../specs/003-project-storage/data-model.md) and [research](../../specs/003-project-storage/research.md), and the code in `benchhand_core.storage`.

This page is for maintainers. It says where benchhand keeps each file of a project, how a staged build becomes a sealed version, and which files git sees. The schemas are the source of truth for every shape. This page states the rules that a schema can't hold. Source paths below `storage/`, `jobs/` or `middleware/` are under `packages/benchhand-core/src/benchhand_core/`. Where the code differs from a spec, the page says what the code does and names the difference.

## The three zones

`ProjectLayout` (`storage/layout.py`) is the one source of every zone path. It names paths and touches nothing on disk. A caller contains each path it reads with `storage.inside` (FR-063).

| Zone | What it holds | Who writes it |
| --- | --- | --- |
| `design/` | The authored record: the product, requirements, interfaces, assembly, policy, the ledgers, `parts/<PN>/`, manufacturing, decisions, the document templates and the human notes (FR-001). `design/product.yaml` holds the storage settings. | People, through the record service. Benchhand writes no generated output there. Storage setup writes only `design/product.yaml` (FR-066). |
| `releases/<REV>/` | One release, sealed by its `manifest.json`, which names its source version `vN` (FR-004). | Release packaging, spec 36, in Phase 4. The managed files never cover it (FR-031). |
| `.benchhand/` | All machine data (FR-003). | Benchhand only. |

The prototype record root `hw/` is not a zone. With the `record-migration` flag on, the edge passes `legacy_record=True`, and `ProjectLayout.legacy_root` names `hw/`. `storage/legacy.py` reads prototype history where it lies, and no code path writes under `hw/` (FR-002, FR-005). With the flag off, nothing reads `hw/`, and `legacy_root` is None.

## Every path under `.benchhand/`

The first table lists every `.benchhand/` path that `ProjectLayout` names. `packages/benchhand-core/tests/storage/test_layout.py` fails when the layout gains a path that this table doesn't list. Placeholders: `<V>` is a version label such as `v3`, `<sha12>` the first 12 hex digits of a version digest, `<sha256>` an object digest, `<job-id>` a `JobId`, `<kind>` a bundle kind and `<S>` a subject.

| Path | What it holds | In git |
| --- | --- | --- |
| `.benchhand/` | The machine zone. | Only through the managed `.gitignore` |
| `.benchhand/.gitignore` | The managed ignore file ([The managed files](#the-managed-files)). | Yes |
| `.benchhand/.gitattributes` | The managed attributes file. | Yes |
| `.benchhand/lock` | The project lock file: an exclusive `fcntl.flock` (FR-069, `storage/lock.py`). | No |
| `.benchhand/state.sqlite` | The state database, unless a state directory moves it ([The state folder](#the-state-database-and-the-state-folder)). | No |
| `.benchhand/sealed/` | Every sealed bundle. | Text yes; binaries by the storage choice |
| `.benchhand/sealed/<kind>/` | One folder per bundle kind: `versions`, `checks`, `analysis`, `motion`, `drawings`, `renders`, `captures`, `concept` or `docsets` (FR-006). | As above |
| `.benchhand/sealed/versions/<V>/` | A sealed version: `record/`, `build/`, `build.json` and `manifest.json` (FR-015). | As above; all of `record/` is tracked |
| `.benchhand/sealed/versions/<V>.<sha12>.claim.json` | The label claim of one seal of `<V>` ([Labels and claims](#labels-and-their-claims)). | Yes |
| `.benchhand/objects/` | The object store. | No |
| `.benchhand/objects/sha256/` | The objects, in one flat folder. | No |
| `.benchhand/objects/sha256/<sha256>` | One binary, named by its sha256, mode 0444 (FR-032). | No |
| `.benchhand/objects/pins/` | Named by the layout only. No code writes or reads it: pins are history (ADR-0026; FR-035). | No |
| `.benchhand/objects/pins/<holder>/<sha256>` | Named by the layout only, as above. | No |
| `.benchhand/staging/` | The staging area, outside `sealed/`. | No |
| `.benchhand/staging/<job-id>/` | One staged build ([The staging rule](#the-staging-rule)). | No |
| `.benchhand/staging/<job-id>/build.json` | The staged build manifest, and the build's complete mark. | No |
| `.benchhand/staging/<job-id>/results/` | The staged check results of this build, each at `results/<kind>/<S>/`. | No |
| `.benchhand/staging/<job-id>/results.taken/` | The results that a seal took (FR-061). | No |
| `.benchhand/staging/<job-id>/seal.json` | The seal intent, written before the commit point (FR-060). | No |
| `.benchhand/staging/.removing-<job-id>/` | A build folder that a removal renamed before it deletes the files, so a removal cut short never leaves a folder that reads as complete. | No |
| `.benchhand/staging/.seal-<pid>-<identity>/` | Named by the layout's `seal_assembly` only. No code uses it: the seal assembles in `.seal-assembly-<16 hex>/` (below). | No |
| `.benchhand/exports/` | The meshes that `model.export` writes (spec 016, FR-065). Not sealed. | No |
| `.benchhand/exports/<V>/` | The STL and 3MF meshes exported from version `<V>`. | No |
| `.benchhand/exports/<job-id>/` | The STL and 3MF meshes exported from the staged build of job `<job-id>`, whose id doesn't read as a version label. | No |
| `.benchhand/work/<unit>/` | A scratch workspace (FR-025). Phase 4, spec 48; nothing writes it yet. | No |
| `.benchhand/logs/` | Log files that `tail` can read while they grow (FR-044). | No |
| `.benchhand/logs/audit/` | Spec 011's audit: `<YYYY-MM-DD>.jsonl`, then `<YYYY-MM-DD>.<n>.jsonl`, by UTC day (`middleware/audit.py`). | No |
| `.benchhand/logs/jobs/` | Spec 004's job logs, `<job-id>.log`, each job's worker output, `<job-id>.output.json` by default, and its kept result, `<job-id>.result.json` (`jobs/service.py`). A job kind that its own tool starts may choose another worker-output path. The journal holds the path of each result file (FR-043). | No |
| `.benchhand/rules/` | The host's compiled project rule bundles, `<stem>.celbundle.json` (spec 002, `cel/bundle.py`). | No |
| `.benchhand/flow/` | Flow state of an older release. rc/v0.3.0-rc.3 was the last release that settled it, and no code reads or writes it now (security cut S26, FR-070). | No |
| `.benchhand/jobs/` | Spec 004's fence folder. | No |
| `.benchhand/jobs/<job-id>.fence` | Named by the layout only. No code takes a job fence any more ([the job contract](jobs.md)). Garbage collection never reads or removes anything there. | No |

Paths that the layout doesn't name, because the module that writes them owns the name:

| Path | What it holds | Owner |
| --- | --- | --- |
| `.benchhand/sealed/<kind>/<V>/<S>/` | A check bundle bound to version `<V>`: carried by the seal, or published by a check of a sealed version (FR-056, FR-067). | `storage/carry.py`, `storage/bundles.py` |
| `.benchhand/sealed/docsets/<V>/<S>/` | A docset (FR-014). Phase 4, spec 37. | Spec 37 |
| `.benchhand/staging/<job-id>/build/` | The staged build's outputs. Binaries are hard links to the object store, or verified copies. | `storage/staging.py` |
| `.benchhand/staging/.bundle-<16 hex>/` | A bundle's assembly folder, such as a check writer's. It may be live, so seal recovery leaves it. | `storage/bundles.py` |
| `.benchhand/staging/.seal-assembly-<16 hex>/` | The seal's own assembly folder. Only the seal makes one, under the project lock, so the next seal removes one it finds. | `storage/seal.py`, `storage/recovery.py` |
| `.benchhand/logs/chain.log` | The chain's own failures, beside the audit folder. | `middleware/chain_log.py` |
| `.benchhand/cache/handles.sqlite` | The result-handle rows, a disposable cache: a damaged file or a table that differs is made again (M5.7 slice (f)). Two writers that find the same damaged file reset it one at a time, under `.benchhand/cache/handles.sqlite.lock` (a wait of at most 10 s), and a writer that finds a healthy replacement keeps it. | `envelope/handle_store.py` |
| `.benchhand/state.sqlite-wal`, `.benchhand/state.sqlite-shm` | SQLite's sidecars. | SQLite |
| `.benchhand/state.sqlite.corrupt-<UTC stamp>` | A corrupt database a reset moved aside, with its sidecars. Nothing deletes it. | `storage/state.py` |
| `.benchhand/migrate-backups/` | Left by the prototype or an earlier migrate apply. It stays as it is, and nothing writes it. | none |

Temporary files: `storage/atomic.py` writes `.<name>.<16 hex>.tmp` beside its target, and the object store writes `.<16 hex>.tmp` in `objects/sha256/` and beside a link target. A failure removes its temporary file. Seal recovery removes a leftover `staging/<job-id>/.seal.json.<16 hex>.tmp`.

## Staged builds

### The staging rule

This is the one statement of the staging layout and its complete mark. Spec 004 and [the job contract](jobs.md) cite it, and keep only the job service's own removal policy (spec 003, FR-022; ledger 004-M6).

- A build that runs as job `<job-id>` assembles its outputs in `.benchhand/staging/<job-id>/`. The job id is the caller's argument, and the writer makes none.
- Only a folder whose name matches `JobId` (`contracts/jobs/job.tsp`) is a staged build. A `JobId` can't start with a dot, so a `.removing-*`, `.bundle-*` or `.seal-*` folder is never a build.
- The complete mark is `.benchhand/staging/<job-id>/build.json`. The writer creates `results/` and then writes `build.json` last, by an atomic rename. A folder without `build.json` is incomplete. A failure on either side of that rename, a full disk included, leaves neither `build.json` nor a `results/` that the call made.
- The writer creates the folder once, in `BuildWriter.start`, and never recreates it. A step that finds the folder gone fails with `staging.build_gone` and writes no `build.json`. After `build.json` exists, a later write, link or second `complete` is refused with `staging.build_complete`.
- The publication of `results/` and `build.json` holds the project lock (FR-045, FR-069). A CAD run takes no lock.
- Spec 004's job-service start removes an incomplete folder once its job has ended. It takes the project lock, checks that `build.json` is still missing and removes the folder (`jobs/staging.py`; spec 004, FR-033 to FR-038 and FR-052). It never runs garbage collection.
- A completed staged build stays until a seal removes it (FR-058). A leftover staging folder never blocks garbage collection.
- The build hashes the record when it starts and again before it publishes. A changed, added or removed path fails the build with `version.record_changed`, and no `build.json` is written (FR-019).

`build.json` holds `job_id`, `completed_at`, `inputs` (the sha256 of each record file read, by path below `design/`), `outputs` (by path below `build/`), `binaries`, `parts` and `output_bytes`. Staged builds are ordered by `(completed_at, job_id)`. That one order serves the seal's choice of its build and its cleanup (FR-061).

### Staged check results

A check of a staged build writes its result to `staging/<job-id>/results/<kind>/<S>/` of the build it ran against (`storage/staged_results.py`, FR-055). The result is a bundle. Its manifest holds the build digest it ran against and the sha256 of each other input it read, and it names artifacts by sha256, never by a staging path. Until a seal carries it, the evidence reader treats it as scratch (FR-012).

The writer assembles the result first, then admits it under the project lock (FR-061):

1. It finds the build's folder by name, and `results/` by name below it. It creates `results/<kind>/`, never `results/`. A build whose folder is gone and that no intent or claim names is `staging.build_gone`. A build that a seal intent or a label claim names, or whose `results/` a seal took, is `staging.build_taken`, even after the seal has removed the folder.
2. It inserts a `staged_results` row: the build digest, kind, subject and the sha256 of the manifest (FR-062).
3. It renames the result in with the no-replace rename.

A writer killed between steps 2 and 3 leaves a row with no result, which credits nothing. With the state database unavailable, the result is still published, and the answer says that the seal won't carry it. A wait for the lock over 10 s is `storage.busy`, and nothing is admitted.

## The two digests

A version and a staged build each have their own digest. The two are different values, and a field holds one or the other, never either (FR-054, FR-059).

- **The build digest** is the sha256 of a staged build's `build.json` in RFC 8785 canonical JSON. `middleware/digest.py`'s `canonical_sha256`, the one canonical JSON function of the repository, computes it. A staged build has no version label, so this digest is its identity. These fields hold it: `build_digest` in a version manifest, in a staged or carried result's manifest, in a label claim and in a seal intent.
- **The version digest**, or version manifest digest, is the sha256 of the raw bytes of `sealed/versions/<V>/manifest.json` as they stand on disk. Nothing parses or serialises the manifest again to compute it. These fields hold it:
  - `manifest_sha256` in a label claim, whose first 12 hex digits are in the claim's file name;
  - `version_manifest_sha256` in a carried result's manifest;
  - `manifest_sha256` in a seal intent and in both tool payloads;
  - the frozen marker, and `approval.manifest_sha256`.

The version folder holds a byte-for-byte copy of `build.json`. The seal copies it only while its canonical sha256 is still the build digest. That copy keeps the build digest checkable after the staging folder is gone. `BuildWriter.complete` writes `build.json` as RFC 8785 canonical bytes, so the raw sha256 of the copy normally equals the build digest. Canonicalization defines the build digest, though: a copy whose bytes aren't canonical has the same build digest and another raw hash. The raw hash is never the version digest.

## The seal

`storage.seal.seal(layout)` seals the latest eligible staged build and the record as a new version `vN` (`storage/seal.py`; research R6; FR-015, FR-060). It holds the project lock once, from its policy check to the end of its cleanup, and never releases and takes it again in between. A wait for the lock over 10 s is `storage.busy`. A caller that holds the lock passes it down, and the seal takes none of its own.

### The steps

0. **Policy**, before any write. The product record reads, the project is on its main line (FR-023) and no label collides (FR-024). A refusal here changes nothing: not `sealed/`, not staging, not the managed files, and not an interrupted earlier seal. The stage check isn't here: spec 011's chain applies spec 001's stage rules to class `seal` (FR-053).
1. **Recovery** completes or undoes every interrupted seal ([Recovery](#recovery)).
2. **The build and the label.** The build is the latest completed staged build in the order `(completed_at, job_id)` whose build digest no label claim names. With none, a seal that completed a recovery answers with that version and `version.recovered`, so a retry needs no new build. Any other seal answers `version.no_staged_build`. The label is one more than the highest label taken ([Labels and claims](#labels-and-their-claims)). Before the seal writes the version or takes the results, git is asked about every file the version will hold (recovery in step 1 may already have written): one that git ignores is `ignores.shadowed`, and one that git would convert at checkout is `ignores.converted` (FR-071).
3. **The take.** The build's `results/` is renamed to `results.taken/`. That rename is the cutoff of FR-061: a result writer that comes after it gets `staging.build_taken`.
4. **The record.** The seal reads `design/`, skipping OS and tool junk by the fixed rule set of `record.ignore` (FR-017), and hashes the bytes it read. A difference from `build.json`'s `inputs` is `version.record_changed`, which names each path and `design/`, with a rebuild as the next action.
5. **The outputs.** Each text output is read and hashed, and each staged binary is hashed as a stream. An output whose sha256 differs from `build.json`, or that isn't a regular file below `build/`, is `version.build_changed` (FR-062). Binaries then come from the object store by the sha256 that `build.json` records.
6. **Carry-forward.** Each result in `results.taken/` that has a subject folder with a readable `manifest.json` is judged: carried, or listed as not carried with its reason, `manifest_unverified`, `other_build`, `writer_unverified` or `changed_input` (FR-056, FR-057; `storage/carry.py`). A folder with no readable manifest gets no verdict, and the list holds one entry per kind and subject. No check is rerun. The results of every other staged build are `other_build`. After the take, git is asked about the carried files, and a refusal hands the results back ([The tracking check](#the-managed-files)).
7. **Assembly.** The version is assembled in `staging/.seal-assembly-<16 hex>/`, each file hashed as written and `manifest.json` last. The manifest lists the check bundles step 6 carried, in `carried` (FR-072). Then the record is hashed again, and any change since step 4 refuses the seal (FR-019).
8. **The intent.** The seal writes `staging/<job-id>/seal.json` (`Records.SealIntent`): the label, the version digest, the build digest and each carried check by kind, subject and staged manifest sha256. It writes a temporary file, syncs it, links it into place and syncs the folder, so the intent is on disk before the commit point.
9. **The commit point.** `publish_bundle` renames the assembly to `sealed/versions/<V>/` by a no-replace rename. Once that rename succeeds, the version is published and stands. A failed sync of the folders after it is the warning `storage.durability_unconfirmed`, and the seal goes on.
10. **The claim.** `write_label_claim` writes `sealed/versions/<V>.<sha12>.claim.json`.
11. **The carried checks.** Each carried result is published as `sealed/<kind>/<V>/<S>/`, one bundle at a time. Each text file is read under `RESULT_FILE_CAP`, hashed against the staged manifest and written. Each binary comes from the object store by the sha256 that the manifest names, and isn't read from the staged folder. Its manifest keeps the staged one's other fields. The bundle writer sets `files`, `binaries`, `path` and `kind` again for the sealed place, and the seal adds `version` and `version_manifest_sha256`.
12. **The managed files** are restored for the record's storage choice, and each restore is reported (FR-030).
13. **The cleanup**, then garbage collection (FR-058, FR-068; `storage/cleanup.py`). See [The publish order](#the-publish-order-fr-060).

Before the commit point, every failure of this attempt removes its intent and its assembly folder and renames its `results.taken/` back to `results/` (FR-058, FR-064). That undoes the attempt only: what step 1 completed or undid for an earlier seal stays done. A refusal keeps its finding. A full disk is `storage.disk_full`, a cancellation is `storage.cancelled`, and any other `OSError` is `storage.write_failed`, which names only its errno. A hand-back that fails adds `version.hand_back_failed`. From the commit point on, the seal doesn't check for a cancellation. A failure of steps 10 to 12 answers `version.seal_incomplete`, which names the version, which stands, and the steps left. A failure in step 13 is a warning, and so is a failed sync after the commit point, a full disk included.

Two seals that race over one eligible build give one version. The first to get the lock publishes. The other gets `storage.busy` when its wait runs out, or `version.no_staged_build` when it gets the lock after the first one's cleanup. `version.label_taken` is only for a label that a folder or claim already holds.

### The publish order (FR-060)

The seal publishes in this order. Each unit is published atomically on its own, and the sequence as a whole is not one transaction:

1. its seal intent, `staging/<job-id>/seal.json`, synced with its folder before the commit point;
2. the version folder, `sealed/versions/<V>/`: the commit point. Before it, no reader sees the version. After it, the version stands and is immutable;
3. its label claim, which is derived from the version folder;
4. each carried check that the intent lists, one bundle at a time;
5. the managed files;
6. the cleanup of staging, then garbage collection.

The cleanup removes the sealed build and every completed staged build before it in the order, with their results, and every completed build that a label claim names. It keeps a later build and every folder without `build.json`, which is a running job's. It also keeps another build that holds a `seal.json` or a `results.taken/`, because that is an interrupted seal's, and names it in the info finding `storage.build_kept`. The sealed build goes last. Its intent is removed first, once the claim and each carried bundle are on disk with their folders, and then its folder. Each folder is renamed to `.removing-<job-id>/` before its files go.

A fresh seal's cleanup reads its removal candidates again: it lists the completed builds in staging, reads each `build.json`, the label claims, and whether each build holds a `seal.json` or a `results.taken/`. The cleanup uses ordinary reads for them, where recovery's plan uses the strict reads of `storage/strict_read.py`. These reads have no fault path of their own: the cleanup treats a file that it can't read as absent. A failure to list the removal candidates is `storage.cleanup_failed`; a failure in the later scan of retained bytes gives no warning. A cleanup that recovery planned reads nothing of staging before it removes.

The managed files are replaced one at a time, and the cleanup removes builds one at a time, so a kill or failure part way leaves some done and some not. A kill after a build's rename to `.removing-<job-id>/` can leave that folder. It is never a build. The next seal's recovery removes it as debris, and it is safe to delete by hand when no seal runs.

A staging cleanup failure is the warning `storage.cleanup_failed`, and a collection failure is the warning `objects.collection_failed`. Neither fails the seal. While a running job's folder has no `build.json` yet, the seal doesn't collect at all and reports the info finding `objects.collection_deferred`, because that job may hold an object no manifest names. The seal asks spec 004's journal whether each such job has ended, never the folder's age.

The seal's result reports `staging_retained_bytes`, the sum of `output_bytes` of the builds left in staging. It is None when anything else is left there, because FR-064 forbids walking staging to count bytes.

A reader may use a version once its folder is published. A missing claim or carried check is not assessed until it lands, never a pass.

| Killed after | A reader sees | The next seal |
| --- | --- | --- |
| any step before 8 | nothing new | removes the assembly folder and hands the results back |
| step 8 | nothing new | removes the intent and hands the results back |
| step 9 | the version, with no claim yet | writes the claim and carries the listed checks |
| step 10, or during step 11 | the version and its claim, and some carried checks | carries the rest that the intent lists |
| step 11 or 12 | the version, its claim and its carried checks | restores the managed files and cleans up |
| during step 13, after the intent's removal | the same | finishes the cleanup, removing the build as one that a claim names |

### Recovery

`storage.recovery.recover` is step 1. It runs inside the seal's hold of the project lock. A live seal holds that lock from its policy check to its cleanup, so any intent that recovery finds is a dead seal's, and recovery reads no state database. It doesn't judge carry-forward again: the intent records what the dead seal chose to carry.

Recovery plans first and acts after. Every read of the plan goes through `storage/strict_read.py`: a read is the file's bytes, absent, or indeterminate (any other `OSError`, such as `EACCES` or `EIO`). An indeterminate read anywhere refuses the seal with `version.seal_incomplete`, naming the path and the errno, before anything is written. A file over its read cap is indeterminate too, so an oversized `seal.json` stops recovery and isn't taken as absent. Only a confirmed absence lets recovery treat a build as having no intent, and so reach the orphan paths, which hand `results.taken/` back or, when a claim names the build and its version stands, finish the cleanup and delete `results.taken/` before the carried checks are published.

The plan judges:

- **A committed intent**, whose `sealed/versions/<V>/manifest.json` stands. The sha256 of that manifest must be the version digest the intent records, else `version.check_conflict` names the version and nothing changes. The version's files must hash to the manifest, else its verification findings refuse the seal. Each listed check is carried when every file of its result in `results.taken/` hashes to its staged manifest and that manifest has the listed sha256. Any other listed check whose target is absent is `version.carry_lost`, a warning: that check is not assessed. A listed check whose target already stands is accepted when the target holds the bytes the seal would write. It refuses the seal with `version.check_conflict`, naming the path, when the target holds other bytes, and also when the staged source can no longer establish the bytes the target should hold, because the comparison can't be made. Only an absent target gives `version.carry_lost`.
- **An intent that isn't committed**: by its build, which is complete or confirmed gone.
- **A `results.taken/` that no intent stands beside**: a dead seal's take, unless a claim names its build and that version stands and verifies. Then the seal was killed in its cleanup, after the intent's removal.
- **A version folder that no claim and no intent name**: claimed once its files hash to its manifest.
- **Debris**: each `.seal-assembly-<16 hex>/` folder, each `.removing-<job-id>/` folder and each `<job-id>/.seal.json.<16 hex>.tmp` file. A `.bundle-<16 hex>/` assembly may be a live check writer's, made outside the lock, so it stays.

Then it acts, in this order:

1. It removes the debris. Nothing reads debris, so a removal that fails is the warning `storage.cleanup_failed`, naming the path, and the folder or file stays for the next seal. The seal reports that warning with the version it seals or recovers, and after `version.no_staged_build` when no build is left to seal.
2. An intent that isn't committed is removed, and its results are handed back when its build is complete. When its build is gone, what is left of the folder is removed, and the seal answers `version.seal_incomplete` with a new build as the next action, once the rest of the recovery is done.
3. A dead seal's take is handed back.
4. A cleanup that was killed after the intent's removal is finished, with `version.recovered`.
5. Each committed intent, in label order, gets its missing claim, exactly its carried checks, the managed files and the cleanup of step 13. Each completion reports `version.recovered` with the steps it performed. A failure there answers `version.seal_incomplete`, naming the version and the steps left.
6. Each unclaimed version gets its claim, with `version.recovered`.

A version whose staging was deleted keeps its missing checks not assessed until a check of the sealed version adds them (FR-067).

## Labels and their claims

`storage/labels.py` (FR-016, FR-024; research R8 and R9; owner answer 003-Q1).

- **The next label** is `v<N+1>`, where `N` is the highest label among the entries of `sealed/versions/`: its version folders and its label claims. With `legacy_record`, the entries of `hw/versions/` count too. It is `v1` when no label is taken. A label is never reused, so an empty folder, an unsealed one and a claim whose folder is gone each hold their label.
- **A label claim** is `sealed/versions/<V>.<sha12>.claim.json` (`Records.LabelClaim`): the label, the version digest and the build digest. `<sha12>` is the first 12 hex digits of the version digest. Two seals of one label have claims with different names, so a git merge keeps both without a conflict on them. A claim is sealed text, so git tracks it.
- **The claimed builds**: the seal never seals a staged build whose build digest a claim names. It removes such a build in its cleanup.
- **A collision** is two different seals of one label. `check_label_collisions` reports `version.label_collision` for each, naming each seal's version digest, build digest and claim path. A version folder without a claim still counts as a seal, with the claim computed from its manifest. The seal and the freeze are refused while a collision stands.
- **The resolution**: the user deletes the losing claim in git, and the other seal stands. The collision is resolved once the sha256 of the raw bytes of `<V>/manifest.json` is the `manifest_sha256` of the one claim left. That check compares the manifest digest only: it doesn't hash the other files the manifest names (`storage/labels.py`). Keep the winning bundle and verify it, every file its manifest names, not just the manifest, before you delete the other claim. With one claim left and a manifest that is missing, unreadable, mid-merge or of another digest, the check still reports the collision. A claim that is malformed, or whose name doesn't match its content, is no seal, but its name still holds its label.

**The main line** (FR-023; `storage/git.py`): a seal happens only on the branch recorded in `design/product.yaml` as `storage.main_line`. Storage setup records the current branch when none is recorded, and never overwrites one (FR-066; `storage/project_setup.py`). A confirmed non-repository is on the main line: no `.git` entry in the project folder or any ancestor, and neither `GIT_DIR` nor `GIT_WORK_TREE` set. Otherwise the seal runs `git symbolic-ref -q HEAD` with a 5 s timeout and strips `refs/heads/`. Another branch or a detached `HEAD` refuses the seal, naming the recorded branch. A git that is missing, fails or times out is `version.git_unavailable`, and the project is never treated as outside git then.

## The managed files

Benchhand writes and keeps `.benchhand/.gitignore` and `.benchhand/.gitattributes`, and no other git ignore or attributes file (FR-026; `storage/ignores.py`). A `.gitignore` in `.benchhand/` governs only the paths below it, so the user's top-level `.gitignore` stays byte for byte as it was, and the managed files don't apply to `design/` or `releases/`. The user's own git rules still can (FR-031).

The storage choice is `storage.sealed_binaries` in `design/product.yaml`: `ignored`, `lfs` or `git`. An absent value means `ignored` (FR-028). The generated binaries are the extensions `step`, `stl`, `3mf`, `glb`, `png`, `pdf`, `svg` and `FCStd` (FR-032). A record snapshot file is never one of them: every file of `sealed/versions/*/record/` is tracked under every choice (FR-027).

| Storage choice | `.gitignore` | `.gitattributes` | A clone without the bytes |
| --- | --- | --- | --- |
| `ignored` | The common rules only: generated binaries under `sealed/` stay ignored. | The common line only. | A listed binary with no file is `version.bytes_absent`, info, not assessed, never a pass. The text still verifies (FR-011). |
| `lfs` | The common rules, plus `!/sealed/**/*.<ext>` for each binary extension, before the record line. | The common line, then `sealed/**/*.<ext> filter=lfs merge=lfs -text` for each extension, then `sealed/versions/*/record/** -filter !merge -diff -text`, which takes the record snapshot back out of LFS (FR-029). | A binary is absent only when its file is a well-formed LFS pointer of at most 1 KiB whose `oid sha256:` is the manifest's sha256. A malformed pointer, or one with another oid, is `version.file_changed`. |
| `git` | As `lfs`. | The common line only. | A missing binary is a missing file, `version.file_missing`. |

The common `.gitignore` rules, relative to `.benchhand/`, in order (the last match wins): a comment line, `/*`, `!/.gitignore`, `!/.gitattributes`, `!/sealed/`, `/sealed/**`, `!/sealed/**/`, then `!/sealed/**/*.json`, `*.yaml`, `*.csv` and `*.md`, and last `!/sealed/versions/*/record/**`. The record line comes last, so that a top-level `*.step` rule can't drop a supplier STEP from a record snapshot. The object store, staging, the database, `rules/`, `work/`, `logs/`, `flow/`, `jobs/` and `migrate-backups/` stay ignored under every choice.

The common `.gitattributes` line is `sealed/** linguist-generated -diff -text -eol -working-tree-encoding -ident -filter`. It switches off every checkout conversion of gitattributes(5), so that no parent rule changes a hashed byte (FR-029). The LFS lines leave out `diff=lfs`, which research R10 lists, so that `sealed/**` keeps `-diff`.

**Restore** (FR-030): storage setup and every seal render both files from the storage choice, compare them byte for byte with the files on disk, and rewrite each one that differs atomically. Each restore is an `ignores.restored` finding. A managed file that resolves outside the project folder, as when `.benchhand` is a link to another folder, is `storage.path_refused`, and neither file is written (FR-063).

**The tracking check** (FR-071): before the seal writes the version, it asks git (`git check-ignore` and `git check-attr`, 10 s, at most 8 MiB of output) about the files it plans to write, under the managed files it will restore. It asks about the text files, and about the binaries only when the storage choice tracks them, `lfs` or `git`. Recovery in step 1 may already have written, and the files of carried results are asked after the take of step 3, which a refusal rolls back. A parent rule that ignores `.benchhand/` itself, or `$GIT_DIR/info/attributes`, outranks the managed files, and the check reports what they hide. Setup doesn't run this check yet.

## The object store and garbage collection

`storage/objects.py` and `storage/collection.py` (FR-032 to FR-036, FR-068).

- `put` copies the bytes to a temporary name in `objects/sha256/`, syncs and hashes the copy, and links it to its sha256 name, so the name never appears before its bytes are whole (FR-034). A name that is already there is hashed again: equal bytes are a hit that renews the object's age, and other bytes are `objects.changed`, naming every bundle that names the object.
- `link_into` hard-links an object into a bundle. Where the file system refuses a link (`EXDEV`, `EPERM`, `EMLINK`, `ENOTSUP`), it copies the bytes and hashes the copy, so the bundle verifies the same either way (FR-033).
- Collection holds the project lock and works from the manifests on disk, never from the state database alone (FR-035). Its roots are the sha256 values that these name:
  - each bundle's `manifest.json` under `sealed/`;
  - each staged `build.json`, and each staged result manifest below `results/` and `results.taken/`;
  - each assembly folder whose `manifest.json` is a bundle manifest;
  - the borrowed parts, an empty set until Phase 4 part sourcing.

  An object goes only when no root names it, its link count is 1 and it is at least 24 hours old. A manifest or folder that can't be read stops the collection with `objects.manifest_unreadable`, and nothing is removed.
- The seal is the one automatic caller. The library entry point `collect(layout)` runs it on request and never defers. Spec 004's start and a project open don't run it (FR-068).

## The state database and the state folder

`storage/state.py` (FR-039 to FR-043; research R11, partly history).

**Location.** The database is `.benchhand/state.sqlite` in WAL mode. The registry's `open` takes an optional state directory, which the edge reads from `BENCHHAND_STATE_DIR` and passes as a value. An open with one writes no state database inside the project (FR-042). No caller passes one today. In 0.3.0 `BENCHHAND_STATE_DIR` relocates no-project logs only: it doesn't move the envelope's handle cache, `.benchhand/cache/handles.sqlite` in the project (`envelope/handle_store.py`), so with the variable set that file is still a database inside the project. Handles saved before the upgrade read as `handle_unknown`: the new cache doesn't read the old `state.sqlite` handle rows, wherever they are. The staged-result writer, the seal's carry-forward and the garbage collection open `.benchhand/state.sqlite` and pass none.

**The state folder** is the user state folder. `user_folders` names it: the folder the edge passes, else `platformdirs.user_state_path("benchhand")`. The same helper names the user cache folder, `platformdirs.user_cache_path("benchhand")`, which holds spec 010's provider environments. The state folder holds one subfolder per project, and spec 011's audit of calls with no project (ledger 003-M11; spec 011, FR-045):

```text
<state folder>/
├── <32 hex>/                            one project: the first 32 hex digits of the sha256 of its resolved absolute path
│   ├── project                          that path, read at most 4,097 bytes
│   ├── state.sqlite                     the project's database, with its -wal and -shm sidecars
│   └── state.sqlite.corrupt-<UTC stamp> a corrupt database that a reset moved aside
└── logs/
    ├── audit/                           spec 011's audit of calls with no project
    └── chain.log                        the chain log of calls with no project
```

A subfolder name is 32 hex digits, so it can't clash with `logs/`. The layout names a project's subfolder (`state_subfolder`), its `project` file (`state_project_file`) and its database (`moved_state_database`). A subfolder whose `project` file names another path is never opened, and the open reports `foreign_project`, so two projects that share the folder never read each other's state. A state subfolder inside the project is refused as `inside_project`. The MCP edge doesn't pass `BENCHHAND_STATE_DIR` to a call's context yet, so a no-project MCP call writes its logs under the platform folder (`STUB(bhn-mol-fvtx.5)` in `middleware/logs_zone.py`).

**Tables.** Each owner registers its table through one `TableRegistry`, as disposable or kept, and learns from it whether the database is open, with the reason when it isn't (FR-043). Phase 2 has `jobs` (spec 004, kept), `objects_index`, `object_uses` and `staged_results`. The registry has no `leases` table, and `TableSchema` refuses an audit table. A table's version is the statements that create it. A disposable table whose statements differ is dropped and created again on its own. A kept one is never dropped: the open refuses with `state.kept_table_changed`, and the work runs without the database (FR-041).

**Damage and unavailability.** Only confirmed corruption moves the file aside, to `state.sqlite.corrupt-<UTC stamp>` with its sidecars: `SQLITE_CORRUPT` or `SQLITE_NOTADB`, or a `quick_check` that fails twice. The move runs under the project lock, and only when no other connection holds the file. A reset deletes nothing. A file that is locked, read-only, can't be opened or checks too slowly stays in place, and the work runs without it. Either way the open returns a state and findings, never an exception. Deleting the file loses no sealed bundle, record file, decision or log (FR-040). It costs the jobs it held. It also costs the `staged_results` rows of staged checks that no seal has carried yet. Without a row the seal marks a staged result `writer_unverified` and doesn't carry it, and the seal's cleanup then removes the staging folder with it (`storage/carry.py`, `storage/cleanup.py`). A reset gives the same loss: the new database has none of the rows, and nothing reads the file it moved aside. Before you delete or reset the database, seal the staged builds, or be ready to rerun their checks. Evidence already carried into `sealed/` is not affected.

## Budgets, a full disk and cancellation

### Research R17's budgets

Research R17 set these budgets for `storage/bounds.py` (bead `bhn-fn9s`, analyze check S4). Each value is an estimate:

| Budget | Value | What a breach gave |
| --- | --- | --- |
| A manifest's size | 16 MiB | `storage.budget_exceeded` |
| A manifest's entries | 100,000 | `storage.budget_exceeded` |
| A tree walk's depth | 64 levels | `storage.budget_exceeded` |
| A tree walk's entries | 200,000 | `storage.budget_exceeded` |
| A path's length | 4,096 bytes | `storage.budget_exceeded` |

R17 read at most the budget plus one byte, and stopped a walk at its limit. `ENOSPC` and `EDQUOT` during an assembly, a `put` or a publish gave `storage.disk_full`, and a cancellation token gave `storage.cancelled`. Research R18 made each budget a tunable limit of spec 009's registry.

ADR-0026 supersedes R17 and R18. `storage/bounds.py` and `storage/limits.py` are gone, and so is `storage.max_path_bytes`. No entry, depth or path-length budget is built: the walks of `storage/hashing.py` and `storage/collection.py` have no such limit, and nothing bounds the total that a seal holds in memory. FR-064 keeps the caps on reads as fixed constants, not settings (ADR-0026 cut 8).

### The fixed bounds in the code

This table lists the bounds that this page relies on. It isn't every constant of the storage modules. `tests/storage/test_storage_doc.py` pins each row's value.

| Bound | Value | Where | What it bounds |
| --- | --- | --- | --- |
| `MANIFEST_CAP` | 16 MiB | `storage/bundles.py` | A bundle manifest or `build.json` that a reader takes. A larger one written by `assemble_bundle` is `storage.budget_exceeded`. |
| `FILE_CAP` | 256 MiB | `storage/seal.py` | A record file or text output the seal reads into a version. |
| `RESULT_FILE_CAP` | 256 MiB | `storage/carry.py` | A text file of a staged result read into its sealed copy. A binary comes from the object store and has no cap here. |
| `INTENT_CAP` | 4 MiB | `storage/recovery.py` | A seal intent. A larger `seal.json` is unreadable, not absent: the read is indeterminate, recovery stops with `version.seal_incomplete` and changes nothing. Only a confirmed absence lets recovery treat a build as having no intent. |
| `LFS_POINTER_CAP` | 1 KiB | `storage/verify.py` | An LFS pointer. A larger file is no pointer. Git LFS fixes this size. |
| `_MARKER_MAX_BYTES` | 4,097 bytes | `storage/state.py` | A state subfolder's `project` file: one byte past Linux's `PATH_MAX`. |
| `LOCK_WAIT_SECONDS` | 10 s | `storage/lock.py` | The wait for the project lock, after which a step is `storage.busy`. |
| `MIN_AGE_SECONDS` | 24 hours | `storage/collection.py` | The age under which collection keeps an unreferenced object. |
| `GIT_TIMEOUT_SECONDS` | 5 s | `storage/git.py` | The main-line check's `git symbolic-ref`. |
| `_MAX_OUTPUT_BYTES` | 4 KiB | `storage/git.py` | The output of that `git symbolic-ref`, stdout and stderr together. |
| `_TRACKING_TIMEOUT_SECONDS` | 10 s | `storage/ignores.py` | Each git call of the tracking check. |
| `_TRACKING_OUTPUT_BYTES` | 8 MiB | `storage/ignores.py` | The output of one tracking-check call. |
| `StateLimits.busy_timeout_s` | 5 s | `storage/state.py` | SQLite's `busy_timeout`. |
| `StateLimits.quick_check_s` | 10 s | `storage/state.py` | The integrity check's deadline. A check past it leaves the database unavailable, never reset. |
| `StateLimits.quick_check_max_pages` | 65,536 pages | `storage/state.py` | The integrity check's size limit, 256 MiB at SQLite's default page size. A larger file skips the check, with a note. |
| `_CONFIRM_READ_MAX_BYTES` | 64 MiB | `storage/state.py` | The most that a damage confirmation reads. A longer file stays in place and unavailable. |

Text bundles are read whole, so a record file over its cap is `storage.write_failed` and a text output over its cap is `version.build_changed`, both before the commit point. A cited binary is hashed as a stream and has no cap.

### A full disk and cancellation

A full disk (`ENOSPC` or `EDQUOT`) during a publish, a `put` or a seal before its commit point leaves the target unpublished, removes its temporary files and gives `storage.disk_full` (FR-064). A cancellation does the same with `storage.cancelled`, for the bundle assembly and publish and for the seal. `FilesystemObjectStore.put` has no cancellation callback, so a `put` alone can't be cancelled. The seal asks for a cancellation before the commit point only, and `publish_bundle` asks once more just before its rename. After the commit point, FR-060 applies: the version stands and the seal ignores a cancellation. A full disk in steps 10 to 12 answers `version.seal_incomplete`. A full disk in a post-commit folder sync or in step 13 is a warning (`storage.durability_unconfirmed`, `storage.cleanup_failed` or `objects.collection_failed`), and the seal still answers with the version.

## Migrate is deprecated

Migrate is deprecated (FR-002, owner answer 003-Q4). Its dry run and its rules stay, because the evidence reader's in-memory upgrade of sealed history uses the same rules. Its apply, `--resume` and `--undo` refuse with `migrate.deprecated` and write nothing, so no code path writes under `hw/` or puts a migrate file in `design/`.

The future copy rule: a migrate apply copies the authored files from `hw/` to `design/`, with the rules' changes, and leaves `hw/` untouched. Sealed history stays where it lies, read through the in-memory upgrade. Nothing is built for it now. Spec 46, record migration, builds it. [The record migration contract](record-migration.md#dry-run-and-apply) holds the details.

## Not built yet

- No MCP tool seals a version: `version.seal` went with the old tools (design-v8.7 §14, M5.7b). The seal service stays until the old storage goes (M5.7f).
- `releases/<REV>/` and the presence check's call from release packaging are Phase 4, spec 36. Docsets are Phase 4, spec 37. Scratch workspaces in `work/<unit>/` are Phase 4, spec 48. Borrowed parts are Phase 4 part sourcing.
- The layout still names `objects/pins/`, `staging/.seal-<pid>-<identity>/` and `jobs/<job-id>.fence`, but no code uses them.
- Publishing uses a no-replace rename, and refuses with `storage.publish_unsupported` on a file system that has none. ADR-0026 and FR-008 describe a check that the target is absent followed by a plain `os.rename`. The code keeps the stricter call.
