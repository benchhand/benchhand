# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every committed decision record, fixture and example of record/decision still validates through the record
store's reader (record/decision 2.0.0, spec 005 FR-046). The major announces a reviewed change, not a migration
step, so a record that validated before still validates.

The set is discovered, so a new decision file or example is covered without editing this test. Prototype-format
files are left out: the prototype oracle under reference/, the replayed prototype project, migrate's inputs, and
the outputs of a migrate case that stops with findings, when a file's front matter holds no `id`. A file there
whose front matter holds an `id` is a current-format record and must validate, and a file anywhere else must
validate whatever it holds, so a current-format record can't hide among the prototype files. Deliberately invalid examples
sit in the generated fixture index's `invalid` list, which this set doesn't read."""

from __future__ import annotations

import json
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.formats import FormatError, split_front_matter
from benchhand_core.record.store import decision_from_text

ROOT = Path(__file__).resolve().parents[1]
DECISION = "https://benchhand.github.io/benchhand/contracts/record/decision.schema.json"
MIGRATE_CASES = "packages/benchhand-core/tests/record/migrate_fixtures/"
PROTOTYPE_ROOTS = (
    "reference/",
    "tests/fixtures/replay/",
    "packages/benchhand-core/tests/record/migrate_layout_fixtures/",
)


def _tracked_decision_files() -> list[str]:
    listed = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--", ":(glob)**/decisions/DR-*.md"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(listed.splitlines())


def _is_prototype_file(path: str) -> bool:
    """Whether `path` is a prototype file: under a prototype location, with front matter that holds no `id`."""
    if not _in_prototype_location(path):
        return False
    try:
        front, _ = split_front_matter((ROOT / path).read_text(encoding="utf-8"))
    except FormatError:
        return True  # a prototype front matter the current reader can't split
    return not (isinstance(front, dict) and "id" in front)


def _in_prototype_location(path: str) -> bool:
    if path.startswith(PROTOTYPE_ROOTS):
        return True
    if not path.startswith(MIGRATE_CASES):
        return False
    case, side = path.removeprefix(MIGRATE_CASES).split("/")[:2]
    stopped = (ROOT / MIGRATE_CASES / case / "findings.txt").is_file()
    return side == "before" or (side == "after" and stopped)


def _valid_examples() -> list[dict[str, Any]]:
    index = json.loads(
        files("benchhand_contracts").joinpath("examples/record/decision.examples.json").read_text()
    )
    return [example for case in index["cases"] if case["schema_id"] == DECISION for example in case["valid"]]


FILES = _tracked_decision_files()
RECORDS = [path for path in FILES if not _is_prototype_file(path)]
PROTOTYPES = [path for path in FILES if _is_prototype_file(path)]
EXAMPLES = _valid_examples()


def test_the_set_of_decision_records_and_examples_is_not_empty() -> None:
    assert RECORDS
    assert EXAMPLES
    assert PROTOTYPES, "no prototype file is left out, so the rule that leaves them out has gone stale"


@pytest.mark.parametrize("path", RECORDS)
def test_a_committed_decision_record_validates(path: str) -> None:
    name = Path(path).name
    decision = decision_from_text(name, (ROOT / path).read_text(encoding="utf-8"))
    assert name.startswith(f"{decision.id}-")


@pytest.mark.parametrize("example", EXAMPLES, ids=[example["id"] for example in EXAMPLES])
def test_a_decision_example_validates_as_a_decision_file(example: dict[str, Any]) -> None:
    decision = decision_from_text(f"{example['id']}-example.md", f"---\n{json.dumps(example)}\n---\n")
    assert decision.id == example["id"]
