# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The format dispatch rule (design-v8.7 §3; bead bhn-gp6tx.1) [C-40]: a record whose format version this binary
doesn't read is ``store.format_unknown``, naming the record and its version, and its reader never runs, so nothing is
touched. M2.2a, M2.2b and M2.8 assert the rule on their own records."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.project.formats import dispatch


def _readers(read: list[Mapping[str, Any]]) -> dict[str, Any]:
    def intent_v1(document: Mapping[str, Any]) -> str:
        read.append(document)
        return f"intent from {document['from']}"

    return {"benchhand.intent/1": intent_v1}


def test_a_known_format_is_read_by_its_reader() -> None:
    read: list[Mapping[str, Any]] = []
    document = {"format": "benchhand.intent/1", "from": "01KD0000000000000000000000"}

    assert dispatch("intent.json", document, _readers(read)) == "intent from 01KD0000000000000000000000"
    assert read == [document]


@pytest.mark.parametrize(
    ("document", "named"),
    [
        ({"format": "benchhand.intent/2", "from": "x"}, "'benchhand.intent/2'"),
        ({"format": "benchhand.pin/1"}, "'benchhand.pin/1'"),
        ({"format": 1}, "1"),
        ({"from": "x"}, "none"),
        (["benchhand.intent/1"], "none"),
    ],
    ids=["newer-version", "another-kind", "not-text", "no-format", "not-an-object"],
)
def test_an_unknown_format_is_format_unknown_naming_the_record_and_its_version_and_no_reader_runs(
    document: object, named: str
) -> None:
    read: list[Mapping[str, Any]] = []

    refused = dispatch("tmp/write-01KD/plan.json", document, _readers(read))

    assert isinstance(refused, Finding)
    assert refused.code == "store.format_unknown"
    assert refused.subject == "tmp/write-01KD/plan.json"
    assert f"declares the format {named}," in refused.message
    assert read == []
