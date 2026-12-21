<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating project storage

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Data model**: [data-model.md](data-model.md)

Each scenario below names its commands and expected outcomes, not code. The test files are the ones in
[plan.md, Project Structure](plan.md#source-code-repository-root). Every test makes its own temporary project, from
synthetic files or a copy of `reference/examples/lamp-arm/`.

## Prerequisites

- The tools that `mise.toml` pins: `mise install`.
- The Python workspace: `uv sync --all-packages`.
- The TypeSpec toolchain: `pnpm --dir contracts install --frozen-lockfile`.
- `git` on `PATH`, for the tests that make repositories, clones and merges. The services themselves don't run
  it.

## 1. The contracts compile and generate (B2; FR-007, FR-028, FR-050, FR-054)

```sh
just contracts
just contracts-drift
uv run pytest tests/test_contracts.py tests/test_contracts_gen_breaking.py
```

Expected:

- `record/bundle-manifest` is at `1.0.0`, `record/product` at `1.1.0`, and `record/staged-build`,
  `record/label-claim`, `version/parts` and `version/seal` at `0.1.0`.
- The breaking-change check reports no breaking change for the two changed contracts.
- Every example validates, and a prototype manifest from `packages/benchhand-core/tests/record/evidence/`
  validates against `1.0.0`.
- Once spec 011 B1 has merged, `registry.json` lists both tools with the descriptor values in data-model.

## 2. The record lives in `design/`, and `hw/` is never written (B1; US1; FR-001 to FR-005)

```sh
uv run pytest packages/benchhand-core/tests/record packages/benchhand-core/tests/storage/test_layout.py
```

Expected:

- Every record, validation, evidence and migrate test passes against `design/`.
- A test that runs the build, check and seal services three times finds the same files in `design/` before and
  after, and every new file under `.benchhand/` (SC-001).
- With `legacy_record` on, a synthetic prototype tree under `hw/` with sealed versions verifies where it lies.
  The sha256 of every file under `hw/versions/`, `hw/checks/` and `hw/releases/` is unchanged.
- With `legacy_record` off, nothing under `hw/` is opened.

## 3. Seal and verify (B5, B6, B7; US2; FR-008 to FR-011, FR-015 to FR-022, FR-054 to FR-058)

```sh
uv run pytest packages/benchhand-core/tests/storage/test_bundles.py \
  packages/benchhand-core/tests/storage/test_staging.py \
  packages/benchhand-core/tests/storage/test_seal.py
```

Expected:

- A seal of a staged build publishes `.benchhand/sealed/versions/v1/` with `record/`, `build/`, `build.json` and
  `manifest.json`. The manifest's `build_digest` equals the RFC 8785 sha256 of `build.json`.
- Two staged results of that build are sealed byte for byte under `sealed/checks/v1/<S>/`. A result of an older
  build is listed in `not_carried` with `other_build`, and one dropped into `results/` by hand with
  `writer_unverified` (SC-011, FR-062).
- A result written after the seal took its build gets `staging.build_taken`.
- A staged output changed after the build refuses the seal with `version.build_changed`.
- A record file edited between the build and the seal refuses the seal with `version.record_changed`, naming
  the path and `design/`. Staging is unchanged.
- After the seal, the sealed staged build and every older one are gone, and a later one stays (SC-012).
- A `.DS_Store` file in `design/` isn't in the snapshot. One written into the sealed folder later doesn't stale
  it. A changed sealed byte gives `version.file_changed` (SC-004).
- With no freeze, the comparison with the freeze gives `version.no_freeze` and no drift.

## 4. The managed files and a clone (B8, B5; US3; FR-011, FR-026 to FR-031)

```sh
uv run pytest packages/benchhand-core/tests/storage/test_ignores.py
```

Expected:

- In a git repository with a hand-written top-level `.gitignore`, `git check-ignore` and `git check-attr` show
  the managed rules: sealed text and every file under `sealed/versions/*/record/` tracked, generated binaries
  by the storage choice, and `-text` on `sealed/**`. The ten-seal and clone run of SC-003 is in the API test
  (scenario 10).
- A clone verifies every version's text and record snapshot, a supplier STEP included. Each absent generated
  binary gives `version.bytes_absent` (info, not assessed), and none is reported as passing (SC-002).
- A managed file edited by hand is restored by the next seal, and the seal's result lists it in
  `managed_files_restored`.
- Under the `lfs` choice, `.gitattributes` routes the generated binaries to LFS. A pointer whose object ID
  matches is reported as not assessed, and a malformed or mismatched pointer as `version.file_changed`.

## 5. Evidence reads sealed paths (B9; US4; FR-012, FR-013)

```sh
uv run pytest packages/benchhand-core/tests/record/evidence
```

Expected:

- A ledger entry citing `.benchhand/sealed/checks/v1/<S>/` is verified and credited.
- One citing `.benchhand/staging/…`, `.benchhand/work/…` or `.benchhand/logs/…` gives `evidence.scratch_path`
  and is not credited.
- The captured prototype digest, `lamp_arm_acceptance.412b5d9.json`, with its `hw/` keys, still verifies with
  `legacy_record` on.

## 6. The object store, garbage collection, paths and budgets (B5; US5; FR-032 to FR-038, FR-063, FR-064)

```sh
uv run pytest packages/benchhand-core/tests/storage/test_objects.py \
  packages/benchhand-core/tests/storage/test_collect.py \
  packages/benchhand-core/tests/storage/test_paths.py \
  packages/benchhand-core/tests/storage/test_bounds.py
```

Expected:

- Three versions with the same STL bytes hold one object, and each version verifies (SC-005).
- On a file system where `os.link` fails, the bytes are copied and the bundle verifies the same.
- With `objects_index` deleted, collection removes no object that a sealed manifest names (SC-010). It removes
  an object that nothing names and nothing links.
- In every forced interleaving of put, copy, publish and collect, with the database unavailable, an object that
  a manifest, staged build or staging folder names survives, and so does an unreferenced object younger than 24
  hours (FR-034, FR-035).
- An unreadable or over-budget manifest stops collection with a named finding, and nothing is removed.
- A path that resolves outside its root (through a link or otherwise), a `..` or absolute manifest key and a FIFO
  read are each refused with `storage.path_refused` (FR-063).
- An injected `ENOSPC` while publishing or putting leaves `sealed/` unchanged and removes no cited object.
- A freeze precondition on a version whose cited binary is absent gives `objects.absent`, naming it.

## 7. The state database (B3; US6; FR-039 to FR-044)

```sh
uv run pytest packages/benchhand-core/tests/storage/test_state.py
```

Expected:

- Deleting `state.sqlite` at any step of the API test's session loses no version, decision or log, and the next
  call succeeds (SC-006).
- A disposable table whose version differs is dropped and recreated on its own; the `jobs` rows and the other
  tables stay (FR-041). The registry has no `leases` table (FR-043).
- A `jobs` table whose statements differ is never dropped: the open refuses with `state.kept_table_changed`,
  and the file stays in place (FR-041).
- A file with confirmed corruption (`SQLITE_CORRUPT` or `SQLITE_NOTADB` on open, or a `quick_check` that fails
  twice) is moved aside with its `-wal` and `-shm`, only under the project lock and when no other connection
  holds it. A fresh file starts, `state.reset` names the kept copy as info, and the jobs held only in the old
  file are reported once as `jobs.journal_reset`. There is no exception and no exit 2.
- A busy, locked or read-only file, an open failure or a `quick_check` timeout leaves the file in place, and
  the work runs without it (`state.unavailable`).
- With a state directory for two projects, it holds two hex subfolders, each with a `project` file naming its
  project. No `state.sqlite` is inside either project, and a subfolder whose `project` file names another path
  isn't opened.

## 8. The project lock, kills and races (B4, B7; US7; FR-049, FR-060, FR-069)

```sh
uv run pytest packages/benchhand-core/tests/storage/test_seal.py -k "kill or race"
```

Expected:

- A lock wait that times out is refused with `storage.busy`. A lock whose holder was killed is free at once,
  because it ends with its process (FR-049).
- In one run that kills a build while it stages, the killed build leaves no `build.json`, the latest version is
  unchanged, and the next collection runs with the leftover folder present (SC-007). Spec 004's job-service
  start removes the folder; its own tests cover that half. *Amended 2026-12-20 (`bhn-4ryy0`): one run, not 20.*
- In two seals started at once over one eligible build, exactly one publishes. The other is refused
  with `storage.busy` or `version.no_staged_build`, never `version.label_taken` (SC-008, FR-060). Each named outcome runs once, with the state database present
  and with it unavailable. *Amended 2026-12-20 (`bhn-4ryy0`): one run of each, not 5 runs.*
- A seal killed at each publish boundary of FR-060 leaves no partial version folder, and the next seal
  completes it with `version.recovered` (SC-013).
- `benchhand record migrate --apply` refuses with `migrate.deprecated` and writes nothing (FR-002).

## 9. The main line and collisions (B7; US8; FR-023 to FR-025)

```sh
uv run pytest packages/benchhand-core/tests/storage/test_git_main_line.py \
  packages/benchhand-core/tests/storage/test_labels.py
```

Expected:

- A seal on a branch other than `storage.main_line` gives `version.not_main_line`, naming the recorded branch. A
  detached `HEAD` does too. A project outside git seals.
- Two clones that each seal `v4` and are merged give `version.label_collision` in validation, naming both claims.
  The next seal and the freeze precondition refuse until one claim is left (SC-009).

## 10. The whole path (API test)

```sh
uv run pytest packages/benchhand-core/tests/api/test_version_lifecycle.py
```

Expected: one test stages, checks, seals, changes the record, verifies, clones, collects and deletes the
database on a copy of the lamp-arm fixture, with a supplier STEP added to the record, and every step's outcome
matches scenarios 2 to 9. Across setup and ten seals, the top-level `.gitignore` is byte-identical and `git
status --porcelain` offers only sealed text, record snapshot files and the two managed files (SC-003). It
reports the seal and verify timings for the phase doc.

## 11. The phase-gate run

At the Phase 2 review gate, run the built services against a copy of a real project record, and record the
commands and outputs in `docs/phases/phase-2-project-storage.md`:

```sh
D=$(mktemp -d)
cp -R <a real project record> "$D/record"
uv run python -m storage_run --record-copy "$D/record"
```

`tools/storage_run/` is a dev tool, not packaged, like spec 011's `chain_run`. It:

1. copies the record into a temporary git repository, as `design/`, and calls the storage setup entry point
   (FR-066);
2. writes a staged build of it with the staged-build writer, because Phase 2 has no kernel provider, and two
   staged results;
3. seals it, verifies it, edits a record file, and verifies again;
4. clones the repository, verifies the clone, and runs `git status` in both.

Expected: the outcomes of scenarios 3, 4 and 6, on real data. The phase doc says that the build in step 2 was
written by the writer, not by a kernel.

The Phase 3 gate runs `version.parts` and `version.seal` through the chain on a record copy, and the Phase 4 gate
runs the collection with a borrowed part. Their task beads name their commands.

## Full check

```sh
just check
```
