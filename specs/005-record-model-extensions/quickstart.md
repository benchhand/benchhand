<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating the record model extensions

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Data model**: [data-model.md](data-model.md)

Each scenario below names its commands and expected outcomes, not code. The test files are the ones in
[plan.md, Project Structure](plan.md#source-code-repository-root). All fixtures are synthetic, apart from the public
lamp-arm fixture under `reference/examples/`.

## Prerequisites

- The tools that `mise.toml` pins: `mise install`.
- The Python workspace: `uv sync --all-packages`.
- The TypeSpec toolchain: `pnpm --dir contracts install --frozen-lockfile`.

## 1. The quantity contract has one source (B1; FR-049 to FR-051, FR-059, FR-061; SC-011, SC-014)

```sh
task contracts          # compile, normalise, generate
task contracts-drift    # fails if a generated file differs from the tree
uv run pytest tests/test_quantity_contract.py tests/test_contracts.py
PYTHONPATH=tools/gen uv run python -m contracts_gen breaking --base main
```

Expected:

- `common/quantity.schema.json` defines `quantity`, `units`, `dimension` and the `x-units` table. In
  `record/common.schema.json`, `$defs/quantity` and `$defs/units` each hold only a `$ref` to it.
- The test finds the 40 units equal to the table's keys, a dimension and a positive factor for each, and a round trip
  within 1e-12 for every unit.
- Every record example and conformance fixture that validated before still validates.
- The breaking check against `main` reports no unannounced change, given Q2 (a). Without it, the check reports the
  two reference definitions; see research R7.

## 2. Units are checked and converted (B2; US8; FR-052 to FR-058, FR-060; SC-012, SC-013)

```sh
uv run pytest packages/benchhand-contracts/tests/test_validation.py packages/benchhand-core/tests/record/test_units.py
uv run pytest tests/test_quantity_contract.py -k x_dimension
```

Expected:

- A part whose thickness is `{value: 2, units: "N"}` gives one `record.unit_dimension_mismatch` naming the pointer,
  `N` and `length`. `{value: 1, units: "inch"}` gives one `record.unit_unknown`. Neither gives a second
  `record.schema` finding at the same pointer, and neither crashes.
- `{value: 20, units: "deg_C"}` converts to 293.15 K. `1 m` compares as larger than `999 mm`. A length against a
  force gives UNKNOWN with `record.unit_incomparable`.
- The sweep finds no quantity-typed property without `x-dimension`, and no new unit-suffixed field.

## 3. Product identity (B3; US4; FR-023 to FR-026; SC-005)

```sh
uv run pytest packages/benchhand-core/tests/record/test_identity.py
```

Expected: a product with the four fields and one without both validate. The reader gives four values for the first
and four unknowns for the second. A blank or two-line `maker` is refused at `/identity/maker`.

## 4. Bought-part fidelity (B4; US2; FR-011 to FR-017; SC-003)

```sh
uv run pytest packages/benchhand-core/tests/record/test_fidelity.py
```

Expected, for the fixture's four bought parts (the spec's decision table, after FR-017):

- the part with an envelope and a datasheet source is `F3-envelope`, with exactly one `part.fidelity_envelope`
  warning, and counts as a pass;
- the part with a supplier STEP is `F3-as-bought`, with none, and counts as a pass;
- the part with an envelope and no source is not cleared, with one `part.dimension_source_missing`;
- the part with a source and no envelope is not cleared, with one `part.envelope_missing`.

A STEP named by sha256 and url with no `artifact` validates and counts. A part with an envelope, a source and a
named STEP artifact whose bytes changed is `F3-envelope`, with the warning and one `part.step_changed`, and doesn't
count as a pass. `validate()` gives none of these findings.

## 5. Supplier calibration (B5; US3; FR-018 to FR-022; SC-004)

```sh
uv run pytest packages/benchhand-core/tests/record/test_calibration_select.py
```

Expected:

- A supplier calibration with a url, a revision and a date, and no `samples`, validates. One with no revision and no
  samples is refused.
- With no calibration, the synthetic characteristic compares as UNKNOWN. With the supplier calibration it is pass
  or fail, and its basis is `supplier`.
- Adding a measured calibration of the same scope makes the basis `measured`.
- A `supplier_typical` fact is still refused as an allowable.

## 6. Approval manifest hash (B6; US5; FR-027 to FR-030; SC-006)

Deferred (the security cut of 2026-12-06): `bhn-sqtk` and `bhn-xwfx` are closed as will not do, so `test_manifest_hash.py`
and the `SealedManifests` cases of FR-079 and SC-006 don't exist. Only the FR-027 and FR-028 cases below can run.

```sh
uv run pytest packages/benchhand-core/tests/record/test_manifest_hash.py
```

Expected:

- A decision without the hash is valid.
- One with the hash and no `version` is refused.
- With the stub, a hash gives `decision.manifest_unverified`.
- With a test `SealedManifests` that returns a fixed hash, a match gives no finding, and one changed hex digit gives
  one `decision.manifest_mismatch` with both hashes.

## 7. FreeCAD environment pins (B7; US6; FR-031 to FR-033; SC-007)

```sh
uv run pytest tests/test_contracts.py -k manifest
```

Expected:

- A FreeCAD manifest with two addons and a lock validates.
- A commit replaced by `main`, a tag or a 7-hex id is refused at `/environment/addons/<n>/commit`.
- An `http://` url is refused, and so is a lock without its sha256.
- The existing `kernel-build123d` example still validates.

## 8. Design-parameter specs (B8; US9; FR-062 to FR-068; SC-015)

The owner's decision is bead `bhn-hdy4`.

```sh
uv run pytest packages/benchhand-core/tests/record/test_parameters.py
```

Expected:

- A part with three parameter specs validates, and `record.parameters(part)` returns the three in their order.
- A default one unit above its max gives one `part.parameter_out_of_range` naming the part and the parameter. A
  reversed range gives `part.parameter_range_reversed`, and a default of 2.5 on an integer parameter gives
  `part.parameter_not_integer`.
- A default in `m` against a range in `mm` is compared in mm. A default in `N` against a range in `mm` gives
  `record.unit_dimension_mismatch`, and no pass.
- A part without `parameters` is valid.

## 9. Project profile (B9; US1; FR-001 to FR-010; SC-001, SC-002)

```sh
uv run pytest packages/benchhand-core/tests/record/profile/ packages/benchhand-core/tests/record/test_record_transaction.py
```

Expected:

- **Questions**: the nine questions come in the prototype's order and wording, less the approval question, each with
  the default from the product schema.
- **Machining-only product**: the profile records with no printing question asked or required, the cited decision
  approves it, and `check_profile` gives no finding.
- **Printing product**: with one FDM question unanswered, recording is refused with that question named, and the
  product and decisions are unchanged byte for byte.
- **Second recording**: it replaces the profile under its new decision, with one copy of each key, comments and flow
  style kept, and every string quoted.
- **Failure injection**: a write that fails after the product, or on the decision, leaves every file as it was.
- **Conflicts**: each kind of FR-009 gives one `profile.conflict` with both locations.
- **Oracle**: each ported case passes. Each case that doesn't apply (the stage cases go to spec 001, and the index
  case has no v3 index) is listed in the test module with its reason.

## 10. Annotation set (B10; US7; FR-034 to FR-042; SC-008)

```sh
uv run pytest packages/benchhand-core/tests/record/test_annotations.py
```

Expected:

- The fixture assembly's `annotations.yaml` validates.
- Removing one part gives one `annotations.dangling_reference` for each group, callout and step that named it, and
  none other.
- A material edit that differs from the part's gives `annotations.material_mismatch`.
- A record without the file is valid.

## 11. FDM print settings and cosmetic faces (B12; US10; FR-069 to FR-076; SC-016)

```sh
uv run pytest packages/benchhand-core/tests/record/test_print_settings.py
```

Expected:

- An FDM part with print settings, one modifier region and one cosmetic face validates.
- An approved pose whose support contact touches the cosmetic face gives one `part.support_on_cosmetic_face`, and
  none once a trade-off names that region. With two regions on the face and one trade-off, one
  `part.support_on_cosmetic_face` names the other region.
- An infill of 120 percent gives one `part.print_setting_out_of_range`.
- A part with neither validates.

## 12. Everything at once

```sh
task check
```

Expected: lint, the type check, the contracts check (drift and breaking) and the full test suite pass. For the phase
review, run `validate()` on a copy of a real record before and after the change. The record needs no migration step.
Any new finding is a `record.unit_dimension_mismatch` that FR-060 allows or a `decision.manifest_unverified`
warning, and the phase doc lists each one (FR-046, SC-009).
