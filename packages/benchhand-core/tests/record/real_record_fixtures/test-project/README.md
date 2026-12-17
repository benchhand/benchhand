<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# The test project's record, as the BOM quantity rule reads it

A copy of `hw/bom.csv`, `hw/assembly.yaml` and the 21 `hw/parts/*/part.yaml` of the test project (the project
`benchhand-test-project`, its Class S gimbal anchor record), placed under `design/`. Nothing else of the record
is here: the rule needs the BOM, the assembly document and the part records. Used by
`../../test_bom_quantity_real_record.py`. The files are the project's text, not reformatted.

Two changes were made to the copy, the two that stopped it reading in the current layout (spec 006 review gate
F8, bead bhn-xnvlh):

1. `bom.csv`: the header's `specification_ref,specification_rev` became `specification_reference,specification_revision`
   (the `bom-columns` row of `record/migrate/rules.py`). The rows are unchanged.
2. `assembly.yaml`: each of the four `bench` steps gained the `sub_build` key its kind requires
   (`s-collar-unit`, `s-ring-unit`, `s-hanger-unit`, `s-tab-unit`). No migrate row builds this conversion
   (FR-031, owner decision 003-Q4), so it is a hand edit, the author's call in a real project.

The copy still has assembly findings (`assembly.sub_build_not_installed`, `assembly.part_absent` and others), because
the other FR-031 hand edits were not made. They don't stop the BOM-row check: the assembly document reads, so the
check runs. `product.yaml` (record version 2) is not copied.
