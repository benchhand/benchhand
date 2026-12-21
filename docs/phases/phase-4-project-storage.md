<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Phase 4: the collection gate on a record copy, borrowed parts deferred

Status: run for the owner's final review gate of spec 003 (bead `bhn-mol-9jv.6`, task-review T5). Written 2026-12-21 against `main` at `5f03e9470`. The run used a copy of the public lamp-arm fixture. The fixture's source folder was only read. This page gives commands, exit codes, counts, codes and timings, and no value or line from the record (constitution X). `just check` isn't run on the shared host; the pull request's CI runs it. The gate stops here for the owner's approval.

The owner ruled on 2026-12-21 that the gate runs now. Part sourcing (spec 33, `bhn-agwd`) isn't built, so garbage collection has no borrowed-part roots (`STUB(bhn-t5xe)`), and the bead's `--borrowed-part <pn>` step can't run. It is the deferred item [G1](#deferred) and waits on `bhn-t5xe`. The tool has no `--borrowed-part` flag: there is no part sourcing to record a borrowed part through.

## Verdict

- **The gate runs and exits 0 with `--collect`. All 12 steps give the expected outcome.** The run seals `v1`, collects, seals `v2`, and collects again. Every collecting step names the objects it kept and removed. Every sealed version verifies, with no finding, after four steps: `plant` and `collect` (3 bundles, after the first seal) and `seal-again` and `collect-again` (4 bundles, after the second). `release` runs no verification, and the `seal` step is judged by the Phase 2 checks.
- **Collection removes what nothing names and keeps the rest.** After the first seal the run puts 3 objects in the store next to the sealed binary. One is old and named by nothing. One is young and named by nothing. One is old and named by nothing, with a second hard link outside the store. The first collection removes 1 of 4 objects (the old, unnamed one) and keeps the other 3, findings none. The second collection, after the extra link is gone and the young object has aged, removes exactly those 2 of 4 and keeps the binary that `v1` and `v2` both name.
- **The manifest root and the link-count guard are each shown alone.** The run turns the sealed binary's hard link into a copy of its bytes, as FR-033's fallback leaves it, and ages the object. Its link count is then 1 and it is old, so only `v1`'s manifest keeps it. The collection keeps it, and `v1` still verifies. The object with the extra link is old and named by nothing, so only its link count of 2 keeps it. The collection keeps it, with the count still 2.
- **The seal's own collection (FR-068) removes an eligible orphan and spares the guarded objects.** Just before the second seal the run plants a separate object that is old and named by nothing. The seal runs its collection after its cleanup. The orphan is gone afterwards, so the seal itself collected. The seal adds exactly 1 object (the new binary), the young and the linked object survive the seal (that shows survival; the orphan shows the collection), and it reports no collection finding. A test makes the second seal's collection a no-op and checks that the run stops at `seal-again`.
- **The shared binary is stored once.** `v2`'s build writes the same bytes as `v1`'s for one binary and new bytes for another. The store adds 1 object for the second seal, and the shared one has 2 links after it.
- **Borrowed-part roots are not shown.** `collect` takes its borrowed-part roots from `_borrowed_part_roots()`, which returns an empty set (`collection.py:243`, marked `STUB(bhn-t5xe)`). So FR-038's "keep them while the record names the part" isn't exercised. See [Deferred](#deferred).
- **The source folder is byte-identical after the run.** Its digest is `43691f4e7207cbce` before and after, and so is the copy's.
- **The staged build is not a kernel's.** As in Phase 2, the staged-build writer writes the builds (one text output and generated binaries) and two staged check results of made-up content.
- **One mismatch with spec 003:** the code and `docs/contract/storage.md` still require a link count of 1 for removal, but FR-035 doesn't. See [Findings](#findings), item 1.

## Commands and exit codes

`$D` is a folder under a scratch folder made by `mktemp -d -p`. `TMPDIR` is that scratch folder too, so pytest's base folder lies there and not in `/tmp`. The tool puts its conversion scratch under `--work`, so it never reaches the temp root. `H()` is `find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum`, first 16 characters.

| # | Command | Exit |
|---|---|---|
| 1 | `H` of `reference/examples/lamp-arm` | 0: `43691f4e7207cbce` |
| 2 | `cp -R reference/examples/lamp-arm "$D/record"` | 0 |
| 3 | `H` of `$D/record` | 0: `43691f4e7207cbce` |
| 4 | `PYTHONPATH=tools/storage_run uv run python -m storage_run --record-copy "$D/record/hw" --convert-prototype --collect --work "$D/work"` | 0: `all 12 steps gave the expected outcome` |
| 5 | `H` of the source folder and of `$D/record` again | 0: `43691f4e7207cbce` for each |
| 6 | the command of 4 without `--convert-prototype`, `--work "$D/work-neg"` | 1: stops at `setup` with `record.version_unsupported`, as the record sits under `hw/` |
| 6b | the command of 4 with `--work "$D/record/hw/inside"` | 2: `the work folder … lies inside the record copy`; the digest of `$D/record` is `43691f4e7207cbce` after, and nothing was created |
| 7 | the command of 4 without `PYTHONPATH` | 1: `No module named storage_run` |
| 8 | `uv run pytest -m gate_run tests/test_storage_run_collection.py --basetemp="$TMPDIR/g1" -n 0` | 0 (8 passed) |
| 9 | the same file without `-m gate_run` | 5: all 8 deselected |
| 10 | `uv run pytest tests/test_storage_run*.py --basetemp="$TMPDIR/g3" -n 4`, the default selection | 0 (29 passed) |
| 11 | `uv run ruff check tools/storage_run tests`, `ruff format --check`, `uv run pyright tools/storage_run tests/test_storage_run.py tests/test_storage_run_collection.py` | 0 each; pyright 0 errors |
| 12 | `git grep -n 'STUB(bhn-fz5a)\|STUB(bhn-t5xe)' -- . ':!specs' ':!docs'` | 0: one line, `packages/benchhand-core/src/benchhand_core/storage/collection.py:243` (`bhn-t5xe`); the tool's docstring names the bead without the marker |
| 13 | `uvx slopvac@2.18.1 lint` on this page | 0, 0 errors |
| 14 | `mise x -- just hooks`, `just eval-inventory --check` | 0 each |

The bead's smoke command takes a copy of the record's folder and `--borrowed-part <pn>`. Command 4 names `--collect` and the `hw/` folder inside the fixture, with `--convert-prototype`, which reads the prototype record as `design/` as in Phase 2. Command 7 shows that the tool needs `PYTHONPATH=tools/storage_run`, as `chain_run` does, because it isn't installed or packaged.

## The tool

`--collect` runs the Phase 2 `copy` (or `convert`), `repository`, `setup`, `build`, `result-1`, `result-2` and `seal` steps unchanged, and then these steps. The code is `tools/storage_run/storage_run/collection.py`.

| Step | What it does | Expected |
|---|---|---|
| `plant` | turns the sealed binary's bundle link into a copy and puts 3 objects with no root in the store; gives one an extra hard link; ages the sealed binary and two of those objects to 48 hours | link counts 1, 1, 1 and 2 (sealed binary, old, young, linked); `v1` still verifies |
| `collect` | `collect(layout)`, the library entry point | removes exactly the old unnamed object; findings none; the sealed binary, young and linked objects stay, the linked one at count 2; every version verifies |
| `seal-again` | plants an orphan (old, named by nothing, link count 1), makes a second build (job `storage-run-2`) with the shared binary and a new one, then `seal(layout)` | `v2`, the build's digest, the staged build removed, no finding, 1 new object, the orphan gone (the seal collected), the young and linked objects still there, every version verifies |
| `release` | removes the extra link and ages the young and linked objects to 48 hours | the linked object's count is 1 |
| `collect-again` | `collect(layout)` | removes exactly the young and the linked object and nothing else; the shared binary stays; every version verifies |

"Every version verifies" is `verify_version_bundles` over all taken labels under the `ignored` storage choice: at least one bundle, and no finding on any.

The tool resolves `--work` and `--record-copy` before it creates anything and refuses a work folder that is, or lies inside, the record copy (exit 2 on the command line). The prototype conversion's throwaway copy lies in a fresh folder under the work folder and is removed after the step, not in the system temp folder.

`tests/test_storage_run_collection.py` runs the flag on a small synthetic record and on the lamp-arm prototype. The module carries the `gate_run` marker, which this branch registers in `pyproject.toml` and leaves out of the default run (`addopts`). It asserts each step's outcome and the step order. It also replaces `collect` with four wrong ones and checks that the run stops at the right step. The first removes nothing. The second removes the cited objects too. The third ignores the link count. The fourth leaves the released objects in place the second time. A fifth test replaces the seal's own collection with a no-op and checks that the run stops at `seal-again`. A last test checks the CLI's output and exit code. Two tests in `tests/test_storage_run.py` (default tier, no project run) check the refusal of a work folder inside the record copy, for both runners, and that the conversion scratch lies under the work folder.

## Outcomes on the record copy

The copy holds 40 record files in `design/` after the conversion (10 migrate changes, 0 refusals). Timings are one run's wall time.

| Step | Outcome | Expected | Seconds |
|---|---|---|---|
| `convert` | migrate ready, 10 changes, 0 refusals | yes | 0.52 |
| `repository` | a first commit on `main` | yes | 0.06 |
| `setup` | set up, finding `ignores.restored` | yes | 0.15 |
| `build`, `result-1`, `result-2` | a build digest; both results carried | yes | 0.08 |
| `seal` | `v1`, 2 carried, 0 not carried, 1 staged build removed, 40 inputs read, published as staged | yes | 0.24 |
| `plant` | 4 objects stored; the sealed binary had 2 links, now a copy; link counts 1/1/1/2; 3 bundles verified, no finding | yes | 0.02 |
| `collect` | removed 1 of 4, the old unnamed one; kept the sealed binary, the young object and the linked one; 3 stored; 3 bundles verified | yes | 0.02 |
| `seal-again` | `v2`, 1 new object, the shared binary stored once with 2 links, 1 staged build removed, no finding; the seal's own collection removed the orphan planted before it and spared the young and linked ones; 4 stored; 4 bundles verified | yes | 0.22 |
| `release` | the extra link gone (count 1), the young object aged; no verification | yes | 0.00 |
| `collect-again` | removed 2 of 4, no finding; the shared binary kept; 2 stored; 4 bundles verified | yes | 0.03 |

Both collections take 0.02 to 0.03 s on a store of 4 objects.

## Findings

1. **P3. The code and the contract doc keep a link-count rule that spec 003 retired.** FR-035 lets collection remove an unreferenced object older than 24 hours. The plan (B5 and `research.md` R4) call the link-count guard history, as ADR-0026 removed the pins that it served. `collection.py` (`_remove_unneeded`) and `docs/contract/storage.md` (the collection section) still keep an object whose link count isn't 1. The effect is a stricter collection: an old, unnamed object that something outside the store links stays until that link goes (the `linked` object of this run). That is the safe direction, and the owner's brief asks the gate to show the guard holds, so the run shows it. But it is not what FR-035 says. The owner may want the spec's wording changed to keep the guard, or the code changed to drop it. No code changes in this pull request.
2. **P3. `STUB(research R4:74)` in `storage/layout.py:179` names no bead.** It is about the lease holder's process identity, and the lease was removed with ADR-0026. It isn't a bead's stub. The owner may want the marker removed.
3. **P3. The bead's acceptance can't hold yet.** `git grep -n 'STUB(bhn-fz5a)\|STUB(bhn-t5xe)'` exits 1 only once `bhn-t5xe` lands. It exits 0 now, with the one line `collection.py:243`. The `bhn-fz5a` marker is gone.
4. **P3. The cited object kept by its manifest alone is a made-up state.** On a file system with hard links, every sealed binary has a link count of at least 2, so the link guard keeps it too. The run turns one link into a copy to show the manifest root alone, the state that FR-033's copy fallback leaves. A real copy-fallback seal wasn't run: the fixture's file system links.
5. **P3. The `gate_run` tests don't run in the PR tier.** The marker is outside `addopts`. The 8 tests take a few seconds together. Run them with `pytest -m gate_run`. No CI job runs them yet. The nightly or release job that runs the marker is not set up by this change.

The real test project's record isn't on this host, so only the lamp-arm fixture was run. That is the fixture the brief names.

## Stub beads of spec 003

Closed:

| Bead | Title | Marker left in code |
|---|---|---|
| `bhn-fz5a` | Swap: the jobs table registered by spec 004's journal | none |
| `bhn-psgd` | Swap: the baseline's frozen label for spec 001's frozen-marker reader | none |
| `bhn-knih` | Parse `gitdir:` files in `open_git_target` (stub from #175) | none |
| `bhn-r2s0` | Name the storage log files in one list (stub from #175) | none |

Still open:

| Bead | Where | What it means for the gate |
|---|---|---|
| `bhn-t5xe` | `storage/collection.py:243` | Borrowed-part roots for garbage collection come from part sourcing (spec 33, `bhn-agwd`). Until then collection has no roots for FR-038. This is [G1](#deferred). |

`git grep -n 'STUB('` in `packages/benchhand-core/src/benchhand_core/storage` gives two lines: that one and the `research R4:74` marker of finding 2, which names no bead.

## Deferred

- **G1. The borrowed-part step.** The bead asks for `--borrowed-part <pn>`: record a borrowed library part through part sourcing's store, seal, collect, show that the part's objects survive, drop the borrow, and collect again to remove them (FR-038). It needs part sourcing's store, so it waits on `bhn-t5xe`, as the owner ruled on 2026-12-21. When `bhn-t5xe` lands: add the flag, replace `_borrowed_part_roots()` with the real roots, remove `STUB(bhn-t5xe)`, then run the gate's remaining step on a record copy and update this page. Until then FR-038 and the last clause of FR-035 ("a borrowed part names") stay outside what the gate shows.

## Checklist

- [x] The gate runs on a lamp-arm copy with `--collect` and exits 0.
- [x] Collection removes the old unnamed object and keeps the manifest-named, young and linked ones, with every version verifying.
- [x] The link-count guard holds: an old unnamed object with a second link stays, and goes once the link goes and the object is old.
- [x] The seal's own collection removes a planted eligible orphan and spares the same guarded objects.
- [x] The source folder is byte-identical after the run.
- [ ] The borrowed part's objects survive the first collection and go in the second: deferred (G1, `bhn-t5xe`).
- [ ] `git grep -n 'STUB(bhn-fz5a)\|STUB(bhn-t5xe)'` exits 1: only after `bhn-t5xe` lands (finding 3).
- [ ] `just check` exits 0: the pull request's CI decides, as the shared host doesn't run it.
- [x] This page holds no record content and no `/Users/` path.
