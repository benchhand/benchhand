# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""store/result-cache-entry.schema.json 0.1.0 holds the result cache's truth rules at the schema (bead bhn-2nzqh;
result cache design §5.2): a sweep side is stored only as pass or fail, with the moving, engaged and envelope a
lookup checks, and a load case only when it converged, so no unknown or unconverged output validates as an entry.
store/receipt 0.5.0 ties a reused result's kind to its entry's folder and to its key document."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from typing import Any

import pytest
from benchhand_contracts import violations

ENTRY_ID = "https://benchhand.dev/contracts/store/result-cache-entry.schema.json"


def _schema(path: str) -> dict[str, Any]:
    return json.loads(files("benchhand_contracts").joinpath(f"schemas/{path}.schema.json").read_text())


def _entry(kind: str) -> dict[str, Any]:
    """The contract's example entry of `kind`, as a copy."""
    (example,) = (each for each in _schema("store/result-cache-entry")["examples"] if each["kind"] == kind)
    return copy.deepcopy(example)


def test_every_example_entry_validates() -> None:
    kinds = [each["kind"] for each in _schema("store/result-cache-entry")["examples"]]
    assert sorted(kinds) == ["fea", "pair", "sweep"]
    for kind in kinds:
        assert violations(ENTRY_ID, _entry(kind)) == [], kind


def test_a_sweep_entry_refuses_an_unknown_side() -> None:
    entry = _entry("sweep")
    (unknown,) = _schema("provider/protocol")["$defs"]["KernelSweepUnknown"]["examples"]
    subject = copy.deepcopy(unknown)
    for field in ("moving", "engaged", "envelope"):
        subject[field] = entry["payload"]["subject"][field]
    entry["payload"]["subject"] = subject
    assert violations(ENTRY_ID, entry)


@pytest.mark.parametrize("field", ["moving", "engaged", "envelope"])
def test_a_sweep_entry_needs_what_its_lookup_checks(field: str) -> None:
    entry = _entry("sweep")
    del entry["payload"]["subject"][field]
    assert violations(ENTRY_ID, entry)


def test_a_fea_entry_refuses_an_unconverged_report() -> None:
    entry = _entry("fea")
    (report,) = (each for each in _schema("solver/analysis")["examples"] if each["status"] == "not_converged")
    assert violations("https://benchhand.dev/contracts/solver/analysis.schema.json", report) == []
    entry["payload"]["report"] = copy.deepcopy(report)
    assert violations(ENTRY_ID, entry)


def test_a_receipt_row_names_an_entry_and_a_key_document_of_its_kind() -> None:
    receipt_id = "https://benchhand.dev/contracts/store/receipt.schema.json#/$defs/ReceiptReusedResult"
    (row,) = _schema("store/receipt")["$defs"]["ReceiptReusedResult"]["examples"]
    assert violations(receipt_id, row) == []
    elsewhere = copy.deepcopy(row)
    elsewhere["entry"] = row["entry"].replace("result-cache/fea/", "result-cache/pair/")
    assert violations(receipt_id, elsewhere)
    relabelled = copy.deepcopy(row)
    relabelled["kind"] = "pair"
    relabelled["entry"] = elsewhere["entry"]
    assert violations(receipt_id, relabelled)
