<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Data model: Project storage

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that
[plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape
may be copied from here into code (ADR-0017). Field names below are the planned TypeSpec names.

## The layout on disk

```text
<project>/
├── design/                      the authored record (FR-001); product.yaml holds the storage settings
├── releases/<REV>/              Phase 4 release packaging (FR-004)
├── hw/                          prototype only: read with the record-migration flag on, never written (FR-002, FR-005)
└── .benchhand/
    ├── .gitignore, .gitattributes       the managed files (FR-026 to FR-031)
    ├── sealed/<kind>/                   versions, checks, analysis, motion, drawings, renders, captures, concept, docsets
    │   ├── versions/<V>/                record/, build/, build.json, manifest.json (FR-015)
    │   └── versions/<V>.<sha12>.claim.json   the label claim (research R9, owner answer 003-Q1)
    ├── objects/sha256/<sha256>          read-only objects (FR-032)
    ├── staging/<job-id>/                build/, build.json (the complete mark), results/<kind>/<S>/ (FR-022, FR-055)
    ├── staging/<job-id>/results.taken/  the results a seal took (FR-061, research R6)
    ├── staging/<job-id>/seal.json       the seal intent, written before the commit point (FR-060, research R6)
    ├── staging/.bundle-<hex>/           a bundle's assembly folder, the seal's included (research R6)
    ├── state.sqlite                     unless BENCHHAND_STATE_DIR moves it (FR-039, FR-042)
    ├── rules/                           the host's compiled project rule bundles (spec 002, lead decision 002-Q1)
    ├── flow/                            a previous release's flow state; settled only by rc/v0.3.0-rc.3, ignored after it (superseded by security cut S26, bead bhn-5wqf.26; history: "which spec 001 settles once (FR-070)")
    ├── jobs/<job-id>.fence              spec 004's per-job fence files (FR-069); not in git, not collected (FR-063)
    ├── exports/<V>/                     model.export STL and 3MF output (spec 016, FR-065); generated, not sealed, ignored by git (FR-003)
    ├── work/<unit>/                     scratch workspaces, Phase 4, spec 48 (FR-025)
    └── logs/                            jobs/ for job result files (spec 004) and audit/ (spec 011) (FR-044)
```

A version folder holds `record/`, the snapshot of `design/` at its own relative paths. Every file of `record/`
is a required member, tracked in git whatever its extension (FR-015, FR-027). A file that the record's own
`.gitignore` excludes is not part of the record, so `record/` leaves it out (FR-071); a record document is never
left out, and a rule that excludes one refuses the seal. It also holds `build/`, the
staged build's outputs, and `build.json`, the staged build manifest that the build digest hashes. Only the
generated binaries of `build/` follow the storage choice.

A `.benchhand/migrate-backups/` folder that the prototype or an earlier apply left stays as it is. Nothing new
writes it, because migrate's apply refuses (FR-002, owner answer 003-Q4).

## The two digests

- **Version digest**: the sha256 of the raw bytes of a version's `manifest.json` (FR-059). The label claim's
  `manifest_sha256`, a carried result's `version_manifest_sha256`, both tool payloads' `manifest_sha256`, the
  frozen marker and `approval.manifest_sha256` all hold this value.
- **Build digest**: the sha256 of a staged build's `build.json` in RFC 8785 canonical JSON (FR-054). A
  version's `build_digest`, a staged result's `build_digest` and the label claim's `build_digest` hold it.

The two are different values, even for the copy of `build.json` in the version folder.

## Wire entities, which have contracts

### Bundle manifest (changed)

Source: `contracts/record/bundle-manifest.tsp`, namespace `Records.BundleManifest`, model `BundleManifest`. It is
the `manifest.json` of every sealed bundle and of every staged result. Every new field is optional, so each
prototype manifest under `hw/` still validates.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `files` | sha256 of each file in the bundle but `manifest.json`, by path within the bundle | unchanged; the hashes of the bytes written (FR-062); each key is a relative path by FR-063 | FR-007 |
| `path` | the bundle's own project-relative path, such as `.benchhand/sealed/checks/v4/LMP-0001` | new; written on every new bundle; absent only in prototype manifests and staged results | FR-007 |
| `kind` | the bundle kind | new; `BundleKind`, one of the nine kinds | FR-006 |
| `version` | the version label the bundle belongs to | new; `Records.Common.version` | FR-015, FR-056 |
| `build_digest` | the staged build the bundle sealed or ran against | new; `Common.sha256`; the build digest | FR-015, FR-055, FR-056 |
| `inputs` | sha256 of each other input a check read, by project-relative path | new; checks and analyses only | FR-055, FR-056 |
| `binaries` | which keys of `files` are generated object-store binaries | new; each must be a key of `files` (a tool rule); never a key under `record/` | FR-011, FR-015, FR-032 |
| `version_manifest_sha256` | the binding of a version-bound bundle to its version | unchanged; the version digest | FR-056, FR-059 |
| `carried[]` | a version's check bundles, each `kind` (never `versions`) and `subject`, sealed as `sealed/<kind>/<V>/<S>/` | new (bhn-grlr9), optional, on a version manifest only. Sorted by `kind`, then `subject`; empty when none was carried. `version.verify` checks that each listed bundle stands. | FR-072, FR-060 |
| `parts` | a version's parts by PN | unchanged | FR-015 |
| `parts.<PN>.source_sha256` | sha256 of the model source | unchanged | |
| `parts.<PN>.rev` | the part's `rev` at the seal | new; `Common.revision` | `version.parts` |
| `parts.<PN>.outputs` | the paths within `build/` that belong to the part | new; each a key of `files` under `build/`; an output that no part lists is assembly-wide | FR-054, `version.parts` |

`binaries` keeps a verification honest when the list of binary extensions changes later: it states which
entries may be absent in a clone, so verification doesn't infer it again (FR-018). A manifest parse is bounded
by FR-064's budgets.

### Staged build manifest (new)

Source: `contracts/record/staged-build.tsp`, namespace `Records.StagedBuild`, model `StagedBuildManifest`. It is
`build.json` in a staging folder, and its copy in the version folder.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `job_id` | the build's job | `Jobs.Job.JobId`; equals the staging folder's name; passed by the build's caller | FR-022 |
| `completed_at` | when the build completed | `Jobs.Job.Timestamp`; with `job_id`, the order of FR-061 | FR-058, FR-061 |
| `inputs` | sha256 of each record file the build read, by path relative to the record root | required | FR-019, FR-054 |
| `outputs` | sha256 of each output, by path within `build/` | required | FR-054, FR-062 |
| `binaries` | which keys of `outputs` are object-store binaries | each a key of `outputs` | FR-032 |
| `parts` | the parts built, by PN, each with `source_sha256` and `outputs` | reuses the bundle manifest's `version_part` | FR-015, FR-054 |
| `output_bytes?` | the sum of the sizes in bytes of the outputs | optional, at least 0; the writer always records it; absent means not known | FR-064 |

**Build digest**: the sha256 of this document in RFC 8785 canonical JSON (FR-054). It has no version label.

**Order**: staged builds are ordered by `completed_at`, then by `job_id`. The latest build in that order is the
one a seal takes, and the seal's cleanup removes it and every build before it (FR-058, FR-061).

### Label claim (new, owner answer 003-Q1)

Source: `contracts/record/label-claim.tsp`, namespace `Records.LabelClaim`, model `LabelClaim`. It is one file per
seal beside the version folder (research R9).

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `version` | the label | `Records.Common.version` | FR-016, FR-024 |
| `manifest_sha256` | the version digest | its first 12 hex digits are in the file name | FR-024, FR-059 |
| `build_digest` | the sealed staged build | `Common.sha256` | FR-024 |

A claim is derived from its version folder. A version folder without its claim is completed by the next seal
(FR-060).

### Seal intent (new, analyze check C1)

Source: `contracts/record/seal-intent.tsp`, namespace `Records.SealIntent`, model `SealIntent`. It is
`staging/<job-id>/seal.json`. The seal writes it under the project lock, which it holds until its staging
cleanup ends (FR-060, FR-069): to a temporary file, synced, renamed into place, with the folder synced, all before the
commit point. The cleanup removes it before the build (FR-060, research R6). It is never sealed and never
cited.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `version` | the label the seal publishes | `Records.Common.version` | FR-016, FR-060 |
| `manifest_sha256` | the version digest of the manifest it publishes | `Common.sha256` | FR-059, FR-060 |
| `build_digest` | the staged build it seals | `Common.sha256` | FR-054 |
| `carried[]` | each check it chose to carry: `kind`, `subject` and `staged_manifest_sha256` | sorted by `kind`, then `subject` | FR-057, FR-060 |

Recovery runs under the project lock, so an intent it finds belongs to an abandoned seal (FR-060; the build
fence and `version.seal_busy` of the earlier design are superseded by ADR-0026). An abandoned intent is completed when its version folder and `manifest.json` exist. Completion hashes the
version's files against that manifest and carries exactly `carried[]`. A check is carried only when every
file of its staged result matches its staged manifest and that manifest has the listed sha256. It reads no
table to do so.

### The storage settings (changed)

Source: `contracts/record/product.tsp`, namespace `Records.Product`, the `storage` block of `Product`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `sealed_binaries` | the storage choice for sealed generated binaries | new; `ignored`, `lfs` or `git`; absent means `ignored` | FR-028 |
| `main_line` | the git branch that versions are sealed on | new (lead decision 003-Q2); a non-empty branch name; written by the storage setup operation | FR-023, FR-066 |
| `results_in_git` | the prototype's boolean | unchanged here; its retirement goes with spec 005's profile question (plan M4) | |

The frozen marker, `Product`'s `frozen` with its `version` and `manifest_sha256`, is on `main` already
(`contracts/record/product.tsp:326`). Spec 001's freeze writes it, and this spec's baseline reads it (ledger
003-M1).

### `version.parts`

Source: `contracts/version/parts.tsp`, namespace `Version.Parts`.

**Descriptor** (`const VersionPartsTool: Tool.Descriptor.ToolDescriptor`):

| Field | Value |
| --- | --- |
| `name`, `title` | `version.parts`, "Parts of a sealed version" |
| `description` | Lists the parts of a sealed version: each part's PN, `rev`, model source sha256 and the outputs built for it, then the assembly-wide outputs, with whether each output's bytes are present. Needs a sealed version. Without a `version` it reads the latest one, and it refuses while that label has an unresolved collision. |
| `access`, `stage_gate_class` | `read`, `none` |
| `execution_mode`, `idempotency_key` | `sync`, none |
| `phase`, `flag` | 3, none |
| `annotations` | `read_only` true, `destructive` false, `idempotent` true, `open_world` false |

**Input** `VersionPartsInput`: `version?` (`Records.Common.version`) and `pn?` (`Records.Common.pn`), to read one
part.

**Payload** `VersionPartsPayload`:

| Field | Meaning |
| --- | --- |
| `version`, `path` | the label and the sealed folder's project-relative path |
| `manifest_sha256`, `build_digest` | the version digest and its sealed build |
| `parts[]` | `pn`, `rev?`, `source_sha256?` and `outputs[]`; a prototype version's parts have an empty `outputs[]` |
| `parts[].outputs[]` | `path` within the version folder, `sha256`, and `present`, false when the storage choice keeps the bytes out of this clone |
| `assembly_outputs[]` | the outputs that no part lists, in the same form as `parts[].outputs[]`; absent when `pn` is given |

### `version.seal`

Source: `contracts/version/seal.tsp`, namespace `Version.Seal`.

**Descriptor** (`const VersionSealTool: Tool.Descriptor.ToolDescriptor`). It lands once, with
`VersionSealInput.idempotency_key` typed (plan-review C6):

| Field | Value |
| --- | --- |
| `name`, `title` | `version.seal`, "Seal a version" |
| `description` | Seals the latest completed staged build and the authored record as the next version `vN` under `.benchhand/sealed/versions/`, with its binaries in the object store, and carries forward that build's staged check results. Needs a completed staged build whose recorded record inputs match the record, the project's main line, and no unresolved version-label collision. |
| `access`, `stage_gate_class` | `write`, `seal` |
| `execution_mode`, `idempotency_key` | `sync-or-job`, `idempotency_key` |
| `phase`, `flag` | 3, none |
| `annotations` | `read_only`, `destructive`, `idempotent` and `open_world` all false |

**Input** `VersionSealInput`: `idempotency_key?`, typed by spec 004's `Jobs.Job.IdempotencyKey` scalar (its
FR-026, bead `bhn-vtvb`).

**Sync or job**: before any work, the tool body estimates the seal from the staged build manifest's output
bytes and the record's file count and bytes, and by spec 011's FR-011 threshold of 30 s answers in the call or
returns `pending` with its own job (FR-050).

**Payload** `VersionSealPayload`:

| Field | Meaning | FR |
| --- | --- | --- |
| `version`, `path`, `manifest_sha256`, `build_digest` | the new version, by its version digest and build digest | FR-015, FR-016, FR-059 |
| `carried[]` | `kind`, `subject`, `staged_manifest_sha256` (the staged identity) and `sealed_path` | FR-057 |
| `not_carried[]` | `kind`, `subject`, `staged_manifest_sha256`, `reason` (`other_build`, `changed_input`, `manifest_unverified` or `writer_unverified`) and `changed_inputs[]` for `changed_input` | FR-057, FR-062 |
| `managed_files_restored[]` | each managed file the seal restored | FR-030 |
| `staging_removed[]` | the job ids of the staged builds removed | FR-058 |
| `staging_retained_bytes?` | optional: the bytes of the build outputs that staging still holds after the cleanup, the sum of the `output_bytes` that each staged build left there records. Absent means not known, never 0: the seal leaves it out when a folder left in staging records no size or the cleanup stopped, since it never walks staging to count | FR-064 |
| `recovered?` | `version`, the label of the interrupted seal that this seal completed first, and `completed[]`, the recovery steps below that it performed, each at most once, in the order of the list | FR-060 |

**Recovery steps** (`recovered.completed[]`). Superseded by bead bhn-8r96: FR-060 listed the steps of a
completed seal in prose only, and the payload gave them no identifiers. The identifiers are a closed set, in
this order. A step is listed when recovery performed it. A step that the interrupted seal had already finished
is not listed, and `completed` is empty when recovery found every step done. Nothing outside this set is ever
listed.

| Identifier | The step recovery performed | FR-060 |
| --- | --- | --- |
| `claim` | wrote the missing label claim, derived from the version folder | step 3 |
| `carried_checks` | landed at least one check the intent lists, which hashed as the intent says and was not at its target yet | step 4 |
| `managed_files` | restored at least one managed file | step 5 |
| `staging_cleanup` | completed the staging cleanup of the interrupted seal, which removes its intent; a cleanup that failed with a warning is not listed | step 6 |

Recovery doesn't verify the version's files or the published manifest as a step. A mismatch is
`version.check_conflict` and nothing is completed. Garbage collection (FR-068) belongs to the seal's own
step 6, not to recovery.

History: `recovered?` was "the label of an interrupted seal that this seal completed first, with what it
completed", and the contract held only `version` behind a stub.

A refusal is the envelope's `refused` with a reason and a next action, or `error` with findings, never a
payload (FR-052). A collection failure after the cleanup is a warning finding beside the payload (FR-068).

### Contracts reused unchanged

`Records.Common.sha256`, `version`, `pn` and `revision`; `Jobs.Job.JobId` and `Timestamp`; the envelope; and
`Finding` for every refusal and verification finding, with spec 008's `host_path` for a path outside the
project (FR-065).

## Finding codes

The codes follow `Finding.code`'s pattern. A refusal's first finding is its first actionable one (constitution
V). Every path in a message is project-relative or shown with `~`, with control characters escaped (FR-065).

| Code | Severity | Raised by | FR |
| --- | --- | --- | --- |
| `version.record_changed` | error | a build or seal whose record inputs differ; names each path and the record root; next action a rebuild | FR-019 |
| `version.build_changed` | error | a seal whose staged output bytes differ from `build.json`; names each output; next action a rebuild | FR-062 |
| `version.no_staged_build` | error | a seal that finds no eligible completed staged build under the lock, including one that got the lock after another seal sealed the build; next action a build | FR-060 |
| `version.not_main_line` | error | a seal off the recorded branch, or on a detached `HEAD`; names the recorded branch | FR-023 |
| `version.main_line_unset` | error | a seal in git with no recorded branch; next action the storage setup (`benchhand setup` from phase 3) | FR-023, FR-066 |
| `version.git_unavailable` | error | a Git project whose `git` is missing, fails or times out; the project is not treated as outside git; next action install git or fix the repository | FR-023 |
| `version.label_collision` | error | validation, seal and freeze; names both seals | FR-024 |
| `version.label_taken` | error | a seal or publish that found a claim, a version folder or any entry already at its label; only for a label already taken | FR-008, FR-060 |
| `version.recovered` | info | a seal that first completed an interrupted seal's claim, carried checks or cleanup | FR-060 |
| `version.seal_busy` | superseded | not raised: the project lock replaces the build fence, and a waiter gets `storage.busy` (ADR-0026) | FR-060, FR-069 |
| `version.check_conflict` | error | recovery that found other bytes at a listed check's target, naming the path, or a published manifest whose digest differs from the intent's, naming the version; changes nothing | FR-060 |
| `version.seal_incomplete` | error | a seal that failed after its commit point, naming the version, which stands, and the steps left; or recovery of an uncommitted intent whose build is gone, with a new build as next action | FR-060 |
| `version.hand_back_failed` | error | a seal refused or failed before its commit point whose rename of `results.taken/` back to `results/` failed too; follows the original failure; names the folder the results stay in | FR-061 |
| `version.carry_lost` | warning | recovery of a check the intent lists whose staged manifest is gone or changed; not assessed | FR-060 |
| `version.file_changed`, `version.file_missing`, `version.file_unlisted`, `version.symlink` | error | verification; `file_changed` also for a malformed or mismatched LFS pointer | FR-010, FR-011 |
| `version.bytes_absent` | info | verification of a binary that the storage choice keeps out; the entry is not assessed | FR-011 |
| `version.no_freeze` | info | a comparison with the freeze when none exists | FR-021 |
| `bundle.exists` | error | a publish of a non-version bundle onto any entry at its target; also a check of a sealed version whose bundle already stands | FR-008, FR-067 |
| `staging.build_gone` | error | a staged result for a build whose folder is gone; names the build | FR-055 |
| `staging.build_taken` | error | a staged result that would land after a seal took its build; next action: run seal recovery, then check the published version if one exists, and retry staging only if the build is still eligible | FR-061 |
| `storage.path_refused` | error | a path that resolves outside its root, or a manifest key with `..` or an absolute or empty part, or a read of a file that isn't regular | FR-063 |
| `storage.budget_exceeded` | error | a manifest or tree walk past its byte, entry or depth budget; names the budget | FR-064 |
| `storage.disk_full`, `storage.cancelled` | error | a publish, `put` or seal stopped by `ENOSPC` or a cancellation before its commit point; nothing published | FR-064 |
| `storage.publish_unsupported` | superseded | not raised: the publish checks that the target is absent and calls `os.rename` under the project lock (FR-008, ADR-0026) | FR-008 |
| `storage.write_failed` | error | a seal whose read or write failed before its commit point for another reason than a full disk; names only the errno; nothing published, results handed back | FR-060, FR-064 |
| `storage.busy` | error | a step that couldn't take the project lock within 10 s; nothing done | FR-069 |
| `storage.fence_busy`, `storage.fence_unsupported`, `storage.collect_deferred` | superseded | not raised: the project lock replaces the folder and object-store fences (ADR-0026); a failure to take the lock that isn't contention refuses and changes nothing | FR-069 |
| `storage.cleanup_failed` | warning | a seal's staging cleanup that failed after the commit point; reported apart from a collection failure | FR-060 |
| `storage.durability_unconfirmed` | warning | a seal whose `fsync` of `sealed/versions/` failed after the publishing rename; the version counts as published | FR-060 |
| `objects.changed` | error | an object whose bytes don't match its name; names every bundle that names it | edge cases |
| `objects.absent` | error | the presence check before a freeze or release; names each artifact | FR-037 |
| `objects.manifest_unreadable` | error | garbage collection, which then removes nothing | FR-035 |
| `state.reset` | info | a database with confirmed corruption (`SQLITE_CORRUPT` or `SQLITE_NOTADB` on open, or a `quick_check` that fails twice) moved aside with its `-wal` and `-shm`, and a fresh file started; names the kept copy | FR-041 |
| `jobs.journal_reset` | info | jobs held only in the moved-aside file, reported once with the kept copy's name; or, when an error or corruption stopped the probe of its `jobs` table or its schema, that its jobs couldn't be checked | FR-041 |
| `state.kept_table_changed` | warning | a kept table, such as `jobs`, whose statements in the file differ from its owner's; never dropped, the file stays in place and the work runs without it | FR-041 |
| `state.unavailable` | info | a busy, locked or read-only database, an open failure or a `quick_check` timeout; the file stays in place and the work runs without it | FR-041 |
| `state.check_skipped` | info | a database past `quick_check_max_pages` (65,536 pages, 256 MiB at SQLite's 4 KiB default page), whose `quick_check` is skipped; the file opens without the check and names the skipped check | FR-041 |
| `storage.state_unsafe` | superseded | not raised: storage makes no link, owner, mode or identity check on the database or its sidecars (FR-063, ADR-0026) | FR-063 |
| `state.foreign_project` | info | a state subfolder that records another path, left unread | FR-042 |
| `lease.held`, `lease.taken_over`, `lease.lost`, `lease.unavailable` | superseded | not raised: the run leases are removed and the project lock replaces them (FR-046 to FR-048, ADR-0026) | FR-069 |
| `ignores.restored` | info | a managed file restored to its managed content | FR-030 |
| `ignores.shadowed` | error | a seal whose planned file `git check-ignore` reports ignored despite the managed exceptions; nothing written | FR-071 |
| `ignores.converted` | error | a seal whose planned file `git check-attr` reports a checkout conversion on (`text`, `eol`, `filter`, `working-tree-encoding` or `ident`), as `$GIT_DIR/info/attributes` can set; nothing written | FR-071 |
| `ignores.case_collision` | error | setup or a seal that finds two record paths, among the walk's files and folders, its rule files and the build's input keys, equal casefolded but spelled apart; names one of them; nothing written | FR-019 |
| `migrate.deprecated` | refused reason | migrate's apply, `--resume` or `--undo`; writes nothing | FR-002 |
| `evidence.scratch_path` | unchanged | a cited path under `.benchhand/` outside `sealed/`; the existing code of `record/evidence/paths.py` | FR-012 |

## The state database's tables

These are SQLite tables of benchhand's own storage. They cross no process boundary other than benchhand's own, and no
other program reads them. Each is derivable, disposable or kept (FR-040).

| Table | Owner | Columns, in prose | Kind |
| --- | --- | --- | --- |
| `jobs` | spec 004 | the job journal (spec 004, FR-003 to FR-006) | kept: a schema change never drops it (FR-040) |
| `objects_index` | this spec | an object's sha256 (key), size, media type and last use | derivable |
| `object_uses` | this spec | an object's sha256 and the project-relative path of each bundle or staged build that names it | derivable |
| `staged_results` | this spec | a staged result's build digest, kind, subject and manifest sha256, the job id of the build, and when the writer published it | disposable: losing a row costs that check a rerun, never a false credit (FR-062) |

Each table's schema version is the statements its owner registers, compared with the ones the file holds. A
disposable table whose statements differ is dropped and created again on its own, with no reset of the file. A
kept table whose statements differ is never dropped: the open refuses with `state.kept_table_changed`, rolls
back, keeps the file and runs without it (FR-041). A table no registered owner names is left as it is. There is
no `leases` table (FR-043). A file with confirmed corruption is moved aside with its `-wal` and `-shm`, and a
fresh file starts; the kept copy holds the `jobs` rows, which `jobs.journal_reset` reports (FR-041).

## In-process entities, which are not wire shapes

These are Python types in `benchhand_core.storage`. Whatever of them reaches the wire goes through a contract
above.

| Entity | Holds | Notes |
| --- | --- | --- |
| `ProjectLayout` | the project root, every zone path, `legacy_record` (the flag's value from the edge) | the one source of zone paths; research R13 |
| `inside`, `read_regular` (`storage.inside`) | a path's containment under the root its caller allows, and a capped read of a regular file | FR-063. Superseded by security cut S18 (bead bhn-5wqf.18): `SafeRoot` is deleted with `storage/paths.py`. History: "`SafeRoot`: one allowed root, with its listed access; a path is accepted only when it resolves inside the root, and a read opens regular files only. FR-063; research R16 is history" |
| `Budgets` | the byte, entry and depth limits, and a cancellation token | FR-064; research R17 |
| `StateDatabase` or `StateUnavailable` | an open connection, or the reason none could be opened | research R11 |
| `TableSchema` | a table's name and statements, and whether it is kept, registered by its owner, who learns from the registry whether the database is available | spec 004 registers `jobs` as kept |
| `UserFolders` | the user state folder and the user cache folder | FR-042; the edge passes `BENCHHAND_STATE_DIR` |
| `ObjectStore` | `put`, `link_into`, `has`, `verify`, `collect` | a Protocol with one filesystem implementation; FR-034, FR-035; research R14. `put` returns no pin (research R4 is history) |
| `StagedBuild` | job id, folder, manifest, build digest | research R5 |
| `SealOutcome` | the payload's facts, plus the input files read for provenance | the tool body maps it to the payload and reports the inputs to spec 011's chain (FR-051) |
| `SetupOutcome` | whether the main line was recorded, and the managed files restored | FR-066 |
| `Verification` | the findings of one bundle's check | FR-010, FR-011 |
| `Baseline` | the sealed version a comparison uses, or "no freeze" | FR-021 |

## State transitions

**A staging folder** (FR-022, FR-058, FR-061; spec 004, FR-033):

```text
created by a build (incomplete) ─┬─ build fails or is killed ─ job ended ─ removed at job-service start (spec 004)
                                 └─ build.json written (complete) ─┬─ results taken by a seal ─┬─ seal refused ─ results handed back
                                                                   │                           ├─ intent written ─ killed before commit ─ intent removed, results handed back
                                                                   │                           └─ version published ─ removed by the seal, intent first
                                                                   ├─ before the sealed one in the order ─ removed by the seal
                                                                   └─ after the sealed one in the order ─ kept for a later seal
```

**The project lock** (FR-045, FR-069): free, then held across one mutating step (or across a seal, from its policy
check through its staging cleanup), then released when the step ends or its process exits. A waiter that can't
take it within 10 s is refused with `storage.busy`. There is no lease, token, heartbeat or takeover.

**A version label** (FR-016, FR-024, FR-060): free, then committed when its version folder publishes, then
claimed when its claim lands. A merge that brings a second claim makes the label collided. It is resolved when
the user deletes the losing claim in git and `<V>/` verifies against the one left (owner answer 003-Q1).

**An object** (FR-034, FR-035): put under a temporary name and renamed to its sha256 name, then named by a
durable manifest, then collectable once no sealed manifest, staged build, staging folder or borrowed part names
it, it is older than 24 hours, and the collection holds the project lock (FR-069).

**The state database** (FR-041): absent or bad, then fresh, then open. Deleting it at any point brings it back to
absent.
