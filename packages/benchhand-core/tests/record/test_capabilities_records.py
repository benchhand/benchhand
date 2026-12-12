# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every committed `record/manufacturing-capabilities` document still reads through the record store.

`record/manufacturing-capabilities` 2.0.0 announces two calibration conditionals that the breaking-change
check can't prove widening (docs/contract/versioning.md). Its migration note is none, and this test holds it
to that: each committed capabilities file, the converted reference records and each valid example of the
contract goes through `store.document_from_text`, the path `read_document` takes, and validates. The set is
discovered, so a new file is covered when it lands, and an empty set fails.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents, store

REPO = Path(__file__).resolve().parents[4]
SPEC = documents.manufacturing("capabilities")
EXAMPLES = (
    REPO
    / "packages/benchhand-contracts/src/benchhand_contracts/examples/record/manufacturing-capabilities.examples.json"
)
CONTRACT_ID = "https://benchhand.github.io/benchhand/contracts/record/manufacturing-capabilities.schema.json"

# Where committed records and fixtures live; each is searched for `*capabilit*.yaml`.
RECORD_ROOTS = ("reference", "packages", "tests", "examples")
# A fixture that holds a capabilities document under one key, beside other documents: the prototype's
# mutation corpus splits it into materials.yaml and capabilities.yaml (mfg_corpus/capability_profile.py).
EMBEDDED = {"reference/skills/cad-design/tests/mfg_corpus/fixtures/test_capabilities.yaml": "profiles"}


def _committed_files() -> list[str]:
    found = {
        path.relative_to(REPO).as_posix()
        for root in RECORD_ROOTS
        for path in (REPO / root).glob("**/*capabilit*.yaml")
        if not {".venv", "node_modules"} & set(path.parts)
    }
    return sorted(found)


def _valid_examples() -> list[Any]:
    cases = json.loads(EXAMPLES.read_text(encoding="utf-8"))["cases"]
    return [instance for case in cases if case["schema_id"] == CONTRACT_ID for instance in case["valid"]]


COMMITTED = _committed_files()
VALID_EXAMPLES = _valid_examples()


def _text(rel: str) -> str:
    text = (REPO / rel).read_text(encoding="utf-8")
    if rel not in EMBEDDED:
        return text
    key = EMBEDDED[rel]
    return yaml.safe_dump({key: yaml.safe_load(text)[key]}, sort_keys=False, allow_unicode=True)


def test_the_discovered_set_holds_the_known_records() -> None:
    """The glob finds files and examples, the reference lamp-arm record among them; an empty set fails."""
    assert "reference/examples/lamp-arm/hw/manufacturing/capabilities.yaml" in COMMITTED
    assert set(EMBEDDED) <= set(COMMITTED)
    assert VALID_EXAMPLES


@pytest.mark.parametrize("rel", COMMITTED)
def test_a_committed_capabilities_file_reads_through_the_store(rel: str) -> None:
    store.document_from_text(SPEC, _text(rel))


@pytest.mark.parametrize("index", range(len(VALID_EXAMPLES)))
def test_a_valid_example_reads_through_the_store(index: int) -> None:
    store.document_from_text(SPEC, json.dumps(VALID_EXAMPLES[index]))


@pytest.mark.parametrize("tree", ["lamp-arm", "template"])
def test_a_converted_reference_record_reads_its_capabilities(
    tree: str, migrated_trees: dict[str, Path]
) -> None:
    """The reference records as a test project holds them, under design/ at record_version 3."""
    root = migrated_trees[tree].parent
    assert (root / SPEC.path).is_file()
    store.read_document(root, SPEC)
