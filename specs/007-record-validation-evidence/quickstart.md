<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: Record validation and evidence

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

How to check that each block works once it is built. The rules and findings are in [data-model.md](data-model.md),
and the block contents are in [plan.md](plan.md#build-order-and-phases).

## Prerequisites

- The repository checked out, and `uv sync --all-packages` run.
- Tools pinned through mise (`mise install`).
- For B1's capture only: a copy of the prototype at the reference commit in `release.toml`.

## Every block

```bash
task contracts-check   # B1, B2, B7, B12: generated artefacts current, breaking check passes
task check             # lint at the ruff limits, pyright, every test
```

Expected: both exit 0. The breaking check reports `record/verification-row` at 2.0.0 (lead, 007-Q3),
and `record/assembly` at its next minor.

The migrate guard (FR-029, SC-003) runs in every block:

```bash
uv run pytest packages/benchhand-core/tests/record/test_migrate_service.py
```

Expected: both reference records migrate and validate with zero findings.

## Scenarios by block

| Block | Command | Expected |
| --- | --- | --- |
| B1 | `uv run pytest packages/benchhand-core/tests/record/evidence/test_service_scope.py` | The scope judgement equals the captured prototype answers for every family, level and class. The class keys equal the record's service classes without `unknown`. |
| B3 | `uv run pytest packages/benchhand-core/tests/record/test_record_validate.py -k "shuffled_columns or criteria_drifted or not_applicable"` | The IR-056, IR-226 and IR-055 tests pass. |
| B4 | `... test_record_validate.py -k "trailing_colon"` | The IR-063 test passes: three `pass` rows, three findings, and a clean row for an existing file. |
| B5 | `... test_record_validate.py -k "unused_part_folder"` | The IR-218 test passes: one finding each, none when both are fixed. |
| B6 | `... test_record_validate.py -k "stage"` | An INTENT-stage record without a layout document gives no finding, and a LAYOUT-stage one gives one. |
| B7, B8 | `uv run pytest packages/benchhand-core/tests/record/test_design_rules.py` | Every ported oracle case of SC-002 passes. The malformed-margin case gives a named finding and no exception. |
| B10 | `uv run pytest packages/benchhand-core/tests/record/evidence/test_evidence.py -k "staged or carried"` | A staged citation is `evidence.scratch_path`, and a carried one with its sealed path and manifest sha256 counts. |
| B12 | the API test through spec 011's `Chain.call`, one per tool | Each tool returns an envelope whose payload validates against its payload contract. |

## Against a copy of a real record

The phase gate runs the built code on a copy of a record. Use the public lamp-arm fixture, which is a prototype
record. Migrate is deprecated (spec 003, owner answer 003-Q4): `migrate(root, apply=True)` refuses with
`migrate.deprecated` and writes nothing. So the script takes the dry run's own steps and keeps its validation copy: the
dry run's changes written over a copy of the record under `design/` (`copy_for_validation`). That is what the dry run
validates and what a future apply would write. No test-project data goes into the repository or into this file.

```bash
work=$(mktemp -d)
cp -R reference/examples/lamp-arm "$work/"
uv run python - "$work/lamp-arm" "$work/kept" <<'EOF'
import sys
from pathlib import Path
from benchhand_core.record.migrate import inventory as scanning
from benchhand_core.record.migrate.service import migrate
from benchhand_core.record.rules.stage_documents import shipped_stage_outputs
from benchhand_core.record.validate import validate
root, kept = Path(sys.argv[1]), Path(sys.argv[2]) / "project"
dry = migrate(root)
print(dry.status.value, [f.code for f in dry.refusals])
inventory, _ = scanning.scan(root)
rewritten = {change.path: change.after.encode("utf-8") for change in dry.changes}
scanning.copy_for_validation(root, inventory, kept, rewritten)
print([f.code for f in validate(kept, stage_outputs=shipped_stage_outputs())])
EOF
```

The script passes the stage-output map built from the shipped `flow.yaml` (FR-014). The no-map fallback is tested
only in `test_record_validate.py -k stage`, never here.

Expected: `ready []` and then `[]` (SC-007). The record is at the `layout` stage. Then edit the kept copy
(`$work/kept/project`, whose record files are under `design/`) to make each of these problems in
turn, rerun `validate`, and check that it names the problem:

1. Reorder two columns of `design/verification.csv` and save it with a byte-order mark. Expected: no finding.
2. Set one row to `pass` with an evidence path that doesn't exist. Expected: one `verification.evidence_missing`.
3. Add a part folder that no occurrence uses. Expected: one `record.unused_part`.
4. Set the stage to `parts` and remove the `torque` of a revolute. Expected: one `assembly.torque_undeclared` for
   the revolute, plus one for each undeclared fixed joint on its child.

Remove the copy afterwards: `rm -rf "$work"`.
