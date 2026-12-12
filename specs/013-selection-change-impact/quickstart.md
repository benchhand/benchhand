<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating selection, change impact and re-checks

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-12-03

Each section is one validation scenario, with the block that delivers it and the spec items it proves. The
shapes are in [data-model.md](data-model.md). Each command names a test folder; the tasks step writes the tests
in it.

## Prerequisites

- A checkout with `uv sync --all-packages` done, and `git` on the path for section 6.
- All test data is synthetic: the rebuilt selection scenarios and the rebuilt `verify-project` fixture.

## 1. The digest and the currency fact (B1; FR-001, FR-005, FR-044)

```sh
uv run pytest -q packages/benchhand-core/tests/record/selection -k digest
```

Expected: a colour change and a confirmation leave the digest unchanged; a material profile change changes it;
`current` is absent with no assessment recorded, true when the digests match, and false otherwise.

## 2. The selection report is honest and read-only (B2; US2; FR-006 to FR-018, FR-025)

```sh
uv run pytest -q packages/benchhand-core/tests/record/selection -k "not digest and not refresh"
```

Expected: the 36 ported assessment cases and the acceptance tests of IR-065, IR-066, IR-067, IR-070 and IR-080
pass. The record tree's digest is unchanged after each run (SC-005). A list-valued role gives a schema finding
and no crash (SC-006).

## 3. The refresh at a stage advance (B3; US1; FR-002 to FR-004; SC-001, SC-002)

```sh
uv run pytest -q packages/benchhand-core/tests/record/selection -k refresh
uv run pytest -q packages/benchhand-core/tests/flow/test_end_to_end.py
```

Expected:

- a new project goes from `intent` to `layout` with no placeholder record or digest;
- a confirmed choice whose inputs changed is reported reopened and keeps its recorded assessment;
- `layout_freeze` refuses while it is reopened, and passes after a fresh assessment, its review and a confirming
  decision; a confirmation citing the digest reviewed before the change gives `selection.confirm_stale` (FR-069);
- `git grep 'STUB(bhn-58gb)'` returns nothing.

## 4. What a change affects (B4; US3, US5; FR-019 to FR-025, FR-029 to FR-031)

```sh
uv run pytest -q packages/benchhand-core/tests/record/impact -k "not reopen"
```

Expected: the ported impact and guideline cases pass. Among them:

- a grade change stales engineering and fit and leaves the read-back current;
- a colour change stales only families that declare `appearance`;
- unchanged evidence is a carry-forward candidate only, and no change gives `unchanged`;
- a refused guideline file gives `incomplete`, never `unchanged`, and withholds carry-forward for the parts whose
  route resolves to its profile (FR-070);
- an unreadable earlier or current selection side gives `incomplete` with a window over every stage whose gate
  reads the selection, and the gate over it doesn't pass (FR-076);
- a materials change since a sealed version writes nothing.

## 5. What a change reopens (B5; US4; FR-026 to FR-028, FR-043)

```sh
uv run pytest -q packages/benchhand-core/tests/record/impact -k reopen
```

Expected:

- the proposed threshold is at or before `recheck_from`, and the result proposes no `flow.stage`;
- a change to one of two approved interfaces names only that one in the change set;
- a new part is an addition;
- after freeze, a part change names its dependents.

## 6. The recheck stamp (B6; US6; FR-032 to FR-038)

```sh
uv run pytest -q packages/benchhand-core/tests/recheck
```

Expected: the ported cases pass. Among them:

- with the approving decision and the advance staged before 23:59 and the stamp made at 23:59, verify at
  00:01 against the unchanged index passes (IR-087, FR-047);
- malformed input gives one named finding in an `error` envelope (FR-037, FR-064);
- an edited staged input makes the stamp stale, and the finding lists the changed inputs;
- a branch switch during capture gives `recheck.snapshot_moved`. A first commit has no baseline in staged and
  committed mode, and a committed verify on an unborn HEAD refuses with `recheck.no_target` and no verdict
  (FR-073, FR-077);
- verify compares the manifest's `blob` ids, in a SHA-1 repository and, when Git supports it, a SHA-256 one
  (FR-079).

## 7. Contracts and the catalogue (B7; FR-039, FR-041, FR-042)

```sh
just contracts
uv run pytest -q tests/test_capability_catalogue.py tests/test_capability_specs.py
```

Expected: the new contracts compile and their examples validate; the catalogue names each tool's input and
payload; the four descriptors appear in `registry.json`.

## 8. The record-copy run (closing)

On a copy of a real record, outside the test suite, run the assessment, the impact against the last sealed
version, and verify. Report the timings against the plan's estimates in the phase doc. Nothing from the copy enters
the repository.
