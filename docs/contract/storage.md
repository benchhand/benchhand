<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Project storage

Decisions: [ADR-0026](../adr/0026-threat-model.md) and [ADR-0032](../adr/0032-git-store-and-project-format.md), which replaced [ADR-0023](../adr/0023-storage-layout.md). Sources: the code in `benchhand_core.storage` and `benchhand_core.project`.

This page is for maintainers. Source paths below are under `packages/benchhand-core/src/benchhand_core/`.

## The v8 store

In 0.3.0 a project is TOML and Markdown files in a folder, and its git repository is the version store (ADR-0032). The project package (`project/`) opens the folder, reads and checks its files, and saves, restores and deletes versions as git commits and refs. `project/open.py` refuses a folder in the prototype's layout, one that holds `design/` or `.benchhand/sealed/`, with `project.old_layout`. It writes nothing there.

The prototype's storage went in M5.7 slice (f) (design-v8.7 §13 `storage/`, bead `bhn-dvcjf.7.2`). These parts went:

- its zones (`ProjectLayout`);
- sealed bundles, their manifests, and the seal with its carry, recovery and cleanup;
- labels and their claims;
- the object store and its collection;
- staged builds and staged results;
- the state database and its folders;
- the managed ignore files;
- the re-hash of sealed versions.

The record store (`record/store/`) read and wrote the `design/` record through a journal, and it went with them. The ast-grep rules `no-import-old-storage`, `no-relative-import-old-storage` and `no-relative-import-record-store` refuse an import of any of them.

## What `storage/` keeps

| Module | What it does |
| --- | --- |
| `storage/atomic.py` | Durable writes (FR-064; ADR-0026 decision 2). `write_atomic` replaces a file through a synced temporary file and a synced folder, so a crash leaves the old bytes or the new ones. `write_new` and `rename_new` publish a new name by the platform's no-replace rename, `renameat2(RENAME_NOREPLACE)` on Linux and `renameatx_np(RENAME_EXCL)` on macOS. On a file system with neither, the rename is refused with `storage.publish_unsupported`, never done plainly. `make_dirs` syncs the parent of each folder it creates. On macOS a sync is `F_FULLFSYNC`. |
| `storage/inside.py` | Containment and bounded reads (FR-063). `inside` resolves a path below a root and refuses one that leaves it. `read_regular` reads a regular file up to a cap and refuses anything else, a FIFO or a device among them, before it opens it. `read_regular_below` does the same and follows no link on the way down. `sha256_regular` hashes a regular file as a stream. |
| `storage/observed.py` | The files a call read, as those bounded readers saw them (spec 007, FR-045). |
| `storage/served.py` | Reads through a caller's opener instead of the file system, for a job that reads only the files its starting call reported (spec 011, FR-051). |
| `storage/lock.py` | The `flock` locks. Each waits at most `LOCK_WAIT_SECONDS` (10 s), and a step that can't take it in that time is `storage.busy`. The store lock is `<git-common-dir>/benchhand/<project-id>.lock`, which every worktree of a project shares (design-v8.7 §5). The repository's tag lock is `<git-common-dir>/benchhand/tags.lock`, and the machine library's is `machines.lock`. A lock on a folder itself serialises the steps that run before a project has an id. The kernel drops a lock when its process exits, so a crash leaves nothing to clear. |
| `storage/user_folders.py` | The user state and cache folders: each is the folder the edge passes, else its platform default for `benchhand`. Naming them creates nothing. |

## The fixed bounds

The bounds of these modules are fixed constants in the code (ADR-0026 cut 8). `LOCK_WAIT_SECONDS` is the one this page relies on. Every bounded read takes its cap from its caller, such as the 4 MiB cap on a project TOML file (`project/read.py`).
