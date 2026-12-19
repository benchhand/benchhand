# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`record.yaml_max_bytes` bounds the YAML files the record loader parses and no other `.yaml` path (bead bhn-kbhak)."""

from __future__ import annotations

import pytest
from benchhand_core.record import documents
from benchhand_core.record.rules import run_limits
from benchhand_core.record.store import MAX_DOCUMENT_BYTES, byte_limit

_PARSED = [
    documents.PRODUCT.path,
    documents.REQUIREMENTS.path,
    documents.INTERFACES.path,
    documents.ASSEMBLY.path,
    documents.POLICY.path,
    documents.TRIALS.path,
    documents.ANNOTATIONS.path,
    documents.part("PRT-0001").path,
    documents.manufacturing("evidence").path,
    documents.manufacturing("findings").path,
    documents.guideline("fdm").path,
    documents.legacy(documents.PRODUCT.path),
]
_SUPPORTING = [
    f"{documents.MANUFACTURING_DIR}/sources/supplier-export.yaml",
    f"{documents.PARTS_DIR}/PRT-0001/sources/datasheet.yaml",
    f"{documents.MANUFACTURING_DIR}/extra.yaml",
    f"{documents.GUIDELINES_DIR}/sub/deep.yaml",
    f"{documents.DESIGN}/notes.yaml",
    "product.yaml",
]


@pytest.mark.parametrize("path", _PARSED)
def test_a_parsed_record_yaml_takes_the_yaml_bound_in_force(path: str) -> None:
    with run_limits.in_force(yaml_bytes=4096):
        assert (byte_limit(path).name, byte_limit(path).value) == ("record.yaml_max_bytes", 4096)


@pytest.mark.parametrize("path", _SUPPORTING)
def test_a_supporting_yaml_file_takes_the_text_cap(path: str) -> None:
    with run_limits.in_force(yaml_bytes=4096):
        assert byte_limit(path) == MAX_DOCUMENT_BYTES
