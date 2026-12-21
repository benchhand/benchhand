# Phase 2a: record core and storage, release candidate 2

Status: Approved by the owner 2026-12-07, for `rc/v0.3.0-rc.2` at `b97bd49a`. Written 2026-12-06 against `main` at `c0fa73da` (security cut S10, #242). The first rc.2 tag, built from `3b138e9c`, failed the release gate because this summary and the `rc2` acceptance did not exist. The tag is deleted and rc.2 is cut again from a commit that carries both.

Verdict: the record core of specs 003, 005, 006 and 007 is on `main`, and `rc2` proves the part of it that the installed wheels expose. The security cut is half done, and the seal service, the object store and the version commands are not built. Against a copy of `benchhand-test-project`, the storage half passes and the record half could not run, because that project's record doesn't convert to the rc.2 contracts. The results are under [Owner verification](#owner-verification-against-a-copy-of-benchhand-test-project).

## What was built

All of it is merged on `main` at `c0fa73da`. Most of it landed before `rc/v0.3.0-rc.1` (`d26f72d1`), but rc.1's acceptance covered only Phases 0 and 1. rc.2 is the first candidate whose gate covers these specs. Each item names the commit's bead or requirement.

**Spec 003, project storage**

- The layout of one project: path helpers that keep a path inside the project folder, and the state swap (`bhn-kumu`).
- The state database in `.benchhand/state.sqlite`: WAL, a reset on confirmed corruption, an unavailable state and a table registry (B3). Spec 003's kept and disposable tables (S7, #237).
- The project lock (`.benchhand/lock`), atomic writes and lock-free coherent reads (S5, #226).
- The main-line check from bounded git metadata reads (`bhn-ji8c`).
- The `version.parts` and `version.seal` models (`bhn-hw5u`), as contracts only.
- The authored record folder is `design/`, not `hw/`, and migrate apply is deprecated: no code path writes under `hw/` (`3494e056`, FR-002).

**Spec 005, record model extensions**

- One transaction for every record store write: the project lock, a journal of earlier bytes that the next open restores, and reads of one committed state (`bhn-t442`).
- `save_document_text` with containment (B9) and `record.url_credentials` for a URL with userinfo (FR-082).
  - Security cut S19 removed `record.url_credentials`: a finding names the real pointer and may quote a rejected scalar, cut to the quote bound.
- Contract changes:
  - `x-dimension` on record quantities and calibration conditionals (`bhn-ajhh`, `bhn-o2v1`).
  - `record/part` 1.4.0 `bought_geometry` and `record/common` 1.4.0 `public_url` (B4).
  - `provider/manifest` 1.1.0 with FreeCAD addon pins and the named environment lock (B7).
  - A decision approval that records a manifest version and hash (`bhn-x5la`).
- One shared limit gate that refuses unusable limit values (`bhn-i5fi`, #210).

**Spec 006, assembly structure and steps**

- Contracts: `record/part` 1.3.0 (`existing`, `purchased_class`) and `record/assembly` 1.1.0 (roles, nesting) (B1), then 1.2.0 with the step kinds `place`, `bench` and `hold` (B4).
- The occurrence resolver with roles, groups, category, stowed kit and identity, subassembly nesting with a cycle check, composed placement, the final-assembly marker and stable tree paths (B2, `bhn-trjk`).
- Validation of roles, context groups and categories, assembly order checks (B3), `assembly.direction_frame` (removed on 2026-12-14, spec 006 research R14: no direction-frame warning ships), per-build state with bench and sub-build key rules, `existing.interface_missing` and duplicate subassembly ids.
- The `assembly.too_large` size budget before the inventory is built (FR-055) and the `cad.product_exports` obligation at release (FR-049).

**Spec 007, record validation and evidence**

- `record/verification-row` 2.0.0 (B2) and `record/service-scope` 0.1.0 with the service-class table and the scope judgement (B1).
- The validator rules ported from the prototype's pin:
  - coverage and the shared unknown-decision rule (B3), and criteria drift;
  - completeness shared with the build (B5) and evidence cells that name a current file (B4);
  - missing documents only from the stage that produces them (B6) and axial retainers (B7);
  - visibility binding and clearance margins (B8), and the freeze's acceptance anchor (FR-046).
- Work bounds for `validate()`: the matrix, YAML documents, part folders and `bom.csv` in bytes and rows (FR-041).

**Security cut, landed**

[ADR-0026](../adr/0026-threat-model.md) sets the threat model, and the cut applies it slice by slice. S1 to S7, S9, S10, S14 and S17 are merged, in the pull requests #221 to #242. The code slices are:

| Slice | Pull request | What it did |
|---|---|---|
| S4 | #228 | Plain config precedence, retired keys and fixed job caps |
| S5 | #226 | One project lock, atomic writes and lock-free coherent reads |
| S6 | #232 | State database opened by path, with no link, mode, owner or identity checks |
| S7 | #237 | Kept and disposable state tables, reset only on confirmed corruption |
| S9 | #233 | Fixed read caps and one bounded YAML loader |
| S10 | #242 | Record writes through `inside`, `read_regular` and `write_atomic`, with no folder identity |
| S14 | #241 | Plain root containment in the middleware, with the schema test in contracts |
| S17 | #240 | Plain packaged reads in guide and config, and a realpath provider dedupe |

S2 (#222) and S3 (#224) cut the specs to the plan, and #227 trimmed spec 003's task graph.

## What was left out and why

- **The rest of the security cut.** S8, S11 to S13, S15, S16 (#243), S18 to S26 and the seal service are still running. They are not in rc.2, so what the candidate ships is the cut as far as #242.
- **The seal and object store.** Building and sealing a version, the object store and `version.verify` are open. `read_built_version()` reads a sealed build only from the prototype's `hw/versions/` layout, which the core's tests build by hand. `assess()` takes a `BuiltVersion`, so the `rc2` acceptance passes it a synthetic one with no sealed record.
- **The profile check and annotations.** Their scope beads are open.
- **The 006 and 007 review-gate runs.** Their review beads are open. The specs' code is merged, but the review gates have not run.
- **Record commands on the command line.** `benchhand record migrate` stays behind its flag, and no command validates or assesses a record. The wheels expose these only as Python calls, as in rc.1.
- **The rest of the rc.2 scope beads.** About 100 are still open. They fall into the groups above.

## Open items

- `bhn-ztkee`: `version.verify`.
- `bhn-k9lv`: `record migrate`.

## How it was verified

The `rc2` acceptance (`tests/test_acceptance_rc2.py`, run by `pytest -m rc2`) installs every workspace wheel into a fresh venv. It runs three scripts there on a `design/` copy of the reference lamp-arm record. The copy comes from the installed wheels' `migrate` dry run, through the same `record_support.convert` that the core's tests use. The conversion and the first script also assert that the installed `benchhand_core` is not the checkout's.

1. `validate()` returns no finding on the clean record. `assess()` returns an `EvidenceAssessment` with `build_staleness` of `not_computed` and `cad.product_exports@product` as `unknown`, because no producer decides it. An unreadable `product.yaml` then gives `record.unreadable`, so the empty list was not a validator that does nothing.
2. A `RecordTransaction` commits a changed `general_tolerance`. A re-read shows the new value, and `validate()` now gives exactly `drawing.general_tolerance`. A second transaction that raises a sentinel exception after staging a write leaves the file as the first one left it, and that exact exception reaches the caller.
3. `ProjectLock.hold` creates `.benchhand/lock`, and while it is held a second file descriptor's non-blocking `flock` fails. `storage_registry().open` creates `.benchhand/state.sqlite`. `sqlite_schema` lists the three storage tables, and a row inserted into `objects_index` is still there after a reopen.

The test does not cover building or sealing a version, any `design/` write by a command, or the job service. Those have no public path from the wheels yet, or belong to another candidate.

Results (2026-12-06, on the branch that holds this file):

- `uv run pytest -q -m rc2 -p no:cacheprovider tests/test_acceptance_rc2.py`: 3 passed.
- `uv run pytest -q -m rc1 -p no:cacheprovider tests/test_acceptance_rc1.py`: 3 passed.
- `just check`: recorded in the pull request.

### Owner verification against a copy of benchhand-test-project

Run 2026-12-07 on a copy of the test project, with the installed `0.3.0rc2` wheels (`benchhand version` reports `0.3.0rc2`) and the tag's `record_support`. The owner signed off the same day.

Passed:

- **Record transaction:** a commit lands, a body that raises rolls back, and the restoring write lands. Only the `generation` file stays in `.benchhand/record-txn/`, so no journal is left behind.
- **Project lock:** it is held exclusively, and a second file descriptor can't take it.
- **State database:** `.benchhand/state.sqlite` is created with `objects_index`, `object_uses` and `staged_results`, and with no findings.

Could not run: converting the record. The migrate dry run refuses with 13 findings, with 67 changes otherwise ready:

- `DR-049` has status `deprecated`, which record version 3 doesn't have.
- `interfaces.yaml` has 6 `record.schema` findings. Some fit limits, such as `press_fit` and `locating_fit`, carry properties the drawing contract doesn't declare.
- `assembly.yaml` has 1 `record.schema` finding.
- `verification.csv` has 6 `verification.criteria_drift` findings, for REQ-001 and REQ-003 to REQ-007.

With those left in, `validate()` gives 15 findings (7 schema, 6 criteria drift, 2 checks skipped), and `load_record()` stops on the schema error. These findings come from the test project's own record, and the candidate has no defect behind them: the lamp-arm reference converts and validates cleanly in the `rc2` acceptance, and `record migrate` stays deprecated (`bhn-k9lv`). Fixing that record, or widening the contracts to accept those fit properties, is a later product decision.

The verification followed this plan, from the design plan's Steps: run the commands below with the candidate's wheels and record the results at sign-off (`docs/design-plan.md`). The install command is the one in [Install a candidate](../release/candidates.md#install-a-candidate), with `rc/v0.3.0-rc.2` and `0.3.0rc2` in place of rc.1's names:

```sh
gh release download rc/v0.3.0-rc.2 -R benchhand/benchhand-next -p '*.whl' -D bh-rc2
gh attestation verify bh-rc2/benchhand-0.3.0rc2-py3-none-any.whl -R benchhand/benchhand-next
cd bh-rc2
uv tool install --python 3.12 ./benchhand-0.3.0rc2-py3-none-any.whl \
  --with ./benchhand_core-0.3.0rc2-py3-none-any.whl \
  --with ./benchhand_contracts-0.3.0rc2-py3-none-any.whl \
  --with ./benchhand_provider-0.3.0rc2-py3-none-any.whl \
  --with ./benchhand_sdk-0.3.0rc2-py3-none-any.whl
benchhand version
```

Then, on a copy of the test project whose record is under `design/`: `validate()` through the same `uvx --from ... python -c` call that candidates.md shows, a record write through `RecordTransaction`, and a first `.benchhand/state.sqlite`. The test project is a prototype `hw/` record and no shipped command converts it, because migrate apply is deprecated. The owner makes the `design/` copy with `record_support.convert` from a checkout of the tag, or records that the copy was not possible and why. The sign-off records each command and its output here.
