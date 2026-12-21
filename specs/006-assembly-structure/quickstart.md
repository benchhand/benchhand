<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating assembly structure and steps

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Data model**: [data-model.md](data-model.md)

Each scenario names its commands and expected outcomes, not code. The test files are the ones in
[plan.md, Project Structure](plan.md#source-code-repository-root). All fixtures are synthetic.

## Prerequisites

- The tools that `mise.toml` pins: `mise install`.
- The Python workspace: `uv sync --all-packages`.
- The TypeSpec toolchain: `pnpm --dir contracts install --frozen-lockfile`.

## 1. The contracts compile and stay additive (B1, B4; FR-033; SC-007)

```sh
just contracts
just contracts-drift
just contracts-check
uv run pytest tests/test_part_contract.py tests/test_assembly_contract.py
```

Expected:

- the generated `record/part` and `record/assembly` schemas carry the new `x-version`s, one minor up each time;
- an existing part with a `supplier`, `procurement`, `manufacture` or `intent` is refused, and one with a
  dimension range, basis and sources is accepted;
- a `purchased_class` on a `make` part is refused;
- a `place` with `torque`, a `bench` with `into`, a `hold` with `retained_by`, and `retained_by` on a `fasten` are
  each refused;
- a `place` with no `retained_by` is accepted by the schema (FR-019);
- `docs/contract/versioning.md` argues each conditional and the `part` branch, as research R2 lists.

## 2. Roles, groups and existing equipment (B2; US1, US6; FR-001 to FR-013, FR-051)

```sh
uv run pytest packages/benchhand-core/tests/record/test_assembly_roles.py \
  packages/benchhand-core/tests/record/test_assembly_structure.py \
  packages/benchhand-core/tests/record/test_existing_parts.py
```

Expected, on the synthetic assembly of US1 and US3:

- a made part's occurrence with no role resolves to `product`, and an existing part's to `context`;
- an occurrence's own `role: tooling` wins over its part's default;
- a nested subassembly with no role takes its nearest stated parent's (research R4);
- an existing occurrence with `role: product` or `kit` gives `assembly.role_conflict`;
- a nesting cycle and an unknown `parent` are each refused. A second `final_assembly` gives
  `assembly.final_assembly_repeated`;
- every occurrence maps to exactly one filter category, and its identity is `PN@occurrence` (SC-009's resolver
  half);
- a placed existing part with no BOM row gives no `bom.quantity` finding (research R10);
- the existing part's purchase, route, process, form and manufacture rows are `not_applicable`, each with the role
  as its reason;
- after its dimension range changes, its geometry, interface and clearance rows are stale and the purchase rows
  aren't.

## 3. The pin's order checks, unchanged (B3; FR-014; SC-001)

```sh
uv run pytest packages/benchhand-core/tests/record/test_assembly_order.py
```

Expected: each ported case of `reference/skills/cad-record/tests/test_assembly_operations.py` (`NormalizeTests`,
`NeverInstalledTests`, `NeverInstalledPacketTests` and `SchemaParity`) passes with its original assertions.

## 4. The step kinds (B4; US2, US4, US8; FR-015 to FR-028, FR-030)

```sh
uv run pytest packages/benchhand-core/tests/record/test_assembly_steps.py \
  packages/benchhand-core/tests/record/test_record_validate.py
```

Expected: each acceptance scenario of US2, US4 and US8 gives the finding its spec text names, and no other, for
example:

- a `place` of a product part with no `retained_by` gives `assembly.place_unretained`;
- a `retained_by` that names an earlier step gives `assembly.retained_by_not_joining`, and an unknown id gives
  `assembly.retained_by_unknown`;
- two `bench` steps for one unit give `assembly.bench_misplaced`, and an uninstalled unit gives
  `assembly.sub_build_not_installed`;
- a cure temperature with no datasheet source gives `assembly.cure_unsourced`;
- an existing part as a `fasten`'s `part` gives `existing.installed`;
- a rotated receiver with an assembly-axis direction gives no finding: the frame check is IR-220's access check
  (FR-028, research R14).

## 5. The assembly evidence (B5; FR-020, FR-021, FR-026, FR-027, FR-029, FR-049)

```sh
uv run pytest packages/benchhand-core/tests/record/evidence/
```

Expected:

- a `place` step's `assembly.joint` row is `not_applicable`, and its reason names the retaining step;
- a change to that retaining `fasten` makes the placed part's order and access rows stale;
- a change to a step's `instructions` only changes no fingerprint;
- a `bench` step's access row and a tool-free `hold` step's access row are `not_applicable`;
- moving a product occurrence makes `cad.product_exports@product` stale;
- the lamp-arm obligations fixture differs only by `cad.product_exports@product` (research R17).

## 6. Sealed compatibility (B6; US7; FR-031 to FR-033; SC-006)

```sh
uv run pytest packages/benchhand-core/tests/record/evidence/test_evidence_upgrade.py
```

Expected:

- every sealed snapshot of the fixtures still reads after the contract bumps, with its bytes unchanged;
- a sealed assembly with a `place` and no `retained_by` reads with no error;
- the upgrade opens no path: it takes text and returns text.

Migrate is deprecated (owner decision 003-Q4), and its write is still refused: only the dry run runs, and no code
path writes under `hw/`. Three rows of `record/migrate/rules.py` are registered for this spec's forms, and the dry run
reports them:

- `assembly-bench-unit` is the one conversion. It gives each bench unit a record subassembly and adds `sub_build` to
  the bench step and to the unit's steps.
- `assembly-bench-sub-build` is a refusal. A bench step with no `sub_build` is refused until the user names the
  sub-build it opens. It yields to `assembly-bench-unit`.
- `assembly-place-retained-by` is a refusal. A `place` step whose `retained_by` is one step id is refused until the
  user writes it as a list.

The splices are `insert_after` and `replace_text` in `record/migrate/yaml_edit.py`.

At the phase review, copy the test project's record into a `mktemp -d` folder, check that no symlink in the copy
resolves outside it, and apply the documented hand edits there (kinds design, "Test project outcome"), the
conversions included, and each `kind: install` written as `kind: place`, which no row does. Then validate the copy with the strict gate (`docs/phases/phase-2-assembly-structure.md`,
"The strict gate"): `validate(root, legacy_record=True)`, then count two lists. The first holds the error-severity
findings whose code starts with `assembly` or `existing`, on any document: an `assembly.model_frame` error on a
`part.yaml` counts. The second holds every finding at `assembly.yaml`, of any severity, except `decision.reference`.
The gate exits 0 only when both lists are empty, and 1 otherwise, so an assembly document that doesn't read fails
it. Expect
the original record's tree hash unchanged. The phase document records the commands and exit codes, with no project
data or counts.

The containment check fails closed. It prints the number of symlinks that resolve outside the folder and exits
0 only when that number is 0. A dangling link, a link loop or an unreadable folder stops it with a non-zero
exit:

```sh
contained() { uv run python -c 'import os, sys; root = os.path.realpath(sys.argv[1], strict=True); walk = os.walk(root, onerror=lambda e: sys.exit(f"unreadable: {e}")); links = [os.path.join(t, n) for t, ds, fs in walk for n in ds + fs if os.path.islink(os.path.join(t, n))]; bad = [p for p in links if os.path.commonpath([root, os.path.realpath(p, strict=True)]) != root]; print(len(bad)); sys.exit(1 if bad else 0)' "$1"; }
```

Before the real copy, the gate runs it on a synthetic folder, so the check is shown to catch an escape. Each
case must exit exactly 1. Any other status, such as 127 when the checker can't start, fails the smoke run, and
so does a non-zero status for the real copy. The cleanup runs only after both statuses are checked:

```sh
set -eu
NEG="$(realpath "$(mktemp -d)")"
mkdir "$NEG/escape" "$NEG/dangling"
ln -s / "$NEG/escape/out"
ln -s "$NEG/dangling/none" "$NEG/dangling/link"
rc=0; contained "$NEG/escape" || rc=$?
[ "$rc" -eq 1 ] || { echo "escape case exited $rc, expected 1"; exit 1; }
rc=0; contained "$NEG/dangling" || rc=$?
[ "$rc" -eq 1 ] || { echo "dangling case exited $rc, expected 1"; exit 1; }
rm -r -- "$NEG"
contained "$COPY"   # the real copy: exit 0 or the smoke run stops
```

## 7. The public record gains nothing

```sh
uv run pytest packages/benchhand-core/tests/record/test_record_validate.py \
  -k test_the_lamp_arm_record_validates_with_no_findings
```

Expected: it still passes, so the migrated lamp-arm record gives no finding (SC-007 of spec 007). The lamp-arm
record has no existing part and no new step kind. The pin's order checks of B3 add no finding to it either.

## 8. Phase 4 acceptance (other specs; FR-034 to FR-048, FR-050, FR-052; SC-002 to SC-005)

These run with the end-to-end tests, once the Build kernel spec writes the files.

- Read `product.step` and `scene.step` back: their trees match FR-036 to FR-042, with 0 context or tooling
  occurrences in the product file.
- FreeCAD opens each file with the hidden-by-default items it holds hidden, its visible items visible, and no
  item FR-035 leaves out of it (FR-045, FR-046, automated). The product file holds the product groups and the
  kit only.
- Fusion and Onshape are checked by hand from the first phase review that produces the files, and the phase
  document records the result by application and version.
- The owner specs hold these tests (plan, "Phase 4 owner trace"). Phase 2 has no file to import.

## Full check

```sh
just check
```

Expected: it passes, with the ruff complexity limits unchanged (SC-008).
