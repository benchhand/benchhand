# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result cache's truth rules at the schema (bead bhn-2nzqh; result cache design §5). store/result-cache-entry
0.1.0 stores a sweep side only as pass or fail with the moving, engaged and non-empty envelope a lookup checks, and a
load case only when it converged, with its picture exactly when its key asks for one. store/result-key 0.1.0 keys a
sweep side's parent frame and static fit ends whether or not they are near, and a load case only with the solver's
tools digest. process/check-result 0.4.0 and model/build 0.6.0 keep a reused row's source and reused_from together, a
reused stage at 0 s; store/receipt 0.5.0 needs reused_results once an output came from the result cache. A release
reads a kept build's receipt only once it passes this schema (kernel/attach.py `_receipt_of`)."""

from __future__ import annotations

import copy
import functools
import json
from importlib.resources import files
from typing import Any

import pytest
from benchhand_contracts import violations

CONTRACTS = "https://benchhand.dev/contracts/"
ENTRY_ID = f"{CONTRACTS}store/result-cache-entry.schema.json"
KEY_ID = f"{CONTRACTS}store/result-key.schema.json"
RECEIPT_ID = f"{CONTRACTS}store/receipt.schema.json"
CHECK_ID = f"{CONTRACTS}process/check-result.schema.json"
STAGE_ID = f"{CONTRACTS}model/build.schema.json#/$defs/BuildStage"
PAYLOAD_ID = f"{CONTRACTS}model/build.schema.json#/$defs/BuildPayload"


@functools.cache
def _schema(path: str) -> dict[str, Any]:
    return json.loads(files("benchhand_contracts").joinpath(f"schemas/{path}.schema.json").read_text())


def _entry(kind: str) -> dict[str, Any]:
    """The contract's example entry of `kind`, as a copy."""
    (example,) = (each for each in _schema("store/result-cache-entry")["examples"] if each["kind"] == kind)
    return copy.deepcopy(example)


def _key(kind: str) -> dict[str, Any]:
    """The contract's example key document of `kind`, as a copy."""
    (example,) = (each for each in _schema("store/result-key")["examples"] if each["kind"] == kind)
    return copy.deepcopy(example)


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


@pytest.mark.parametrize("field", ["moving", "envelope"])
def test_a_sweep_entry_refuses_an_empty_moving_set_or_envelope(field: str) -> None:
    # An empty envelope meets no static box, so a lookup would reuse a pass when a shelf moves into the sweep.
    entry = _entry("sweep")
    entry["payload"]["subject"][field] = []
    assert violations(ENTRY_ID, entry)


@pytest.mark.parametrize("field", ["parent_frame", "fit_ends"])
def test_a_sweep_key_holds_its_parent_frame_and_fit_ends(field: str) -> None:
    # The kernel takes the joint's axis and origin through the parent's frame, and a static fit end's placement and
    # part decide which fits qualify and what left_out holds: neither need be near, so the key holds both itself.
    key = _key("sweep")
    assert violations(KEY_ID, key) == []
    del key[field]
    assert violations(KEY_ID, key)
    entry = _entry("sweep")
    del entry["key_document"][field]
    assert violations(ENTRY_ID, entry)


def test_a_fea_key_needs_the_solver_tools_digest() -> None:
    key = _key("fea")
    del key["tools_key"]
    assert violations(KEY_ID, key)
    entry = _entry("fea")
    del entry["key_document"]["tools_key"]
    assert violations(ENTRY_ID, entry)


def test_a_fea_entry_holds_its_picture_exactly_when_its_key_asks_for_one() -> None:
    entry = _entry("fea")
    assert entry["key_document"]["images"] is True
    unpictured = copy.deepcopy(entry)
    del unpictured["payload"]["image"]
    assert violations(ENTRY_ID, unpictured)
    unasked = copy.deepcopy(entry)
    unasked["key_document"]["images"] = False
    assert violations(ENTRY_ID, unasked)
    del unasked["payload"]["image"]
    assert violations(ENTRY_ID, unasked) == []


def test_a_fea_entry_refuses_an_unconverged_report() -> None:
    entry = _entry("fea")
    (report,) = (each for each in _schema("solver/analysis")["examples"] if each["status"] == "not_converged")
    assert violations(f"{CONTRACTS}solver/analysis.schema.json", report) == []
    entry["payload"]["report"] = copy.deepcopy(report)
    assert violations(ENTRY_ID, entry)


def test_a_receipt_row_names_an_entry_and_a_key_document_of_its_kind() -> None:
    row_id = f"{RECEIPT_ID}#/$defs/ReceiptReusedResult"
    (row,) = _schema("store/receipt")["$defs"]["ReceiptReusedResult"]["examples"]
    assert violations(row_id, row) == []
    elsewhere = copy.deepcopy(row)
    elsewhere["entry"] = row["entry"].replace("result-cache/fea/", "result-cache/pair/")
    assert violations(row_id, elsewhere)
    relabelled = copy.deepcopy(row)
    relabelled["kind"] = "pair"
    relabelled["entry"] = elsewhere["entry"]
    assert violations(row_id, relabelled)


def _reused_check() -> dict[str, Any]:
    (example,) = (each for each in _schema("process/check-result")["examples"] if "reused_from" in each)
    return copy.deepcopy(example)


def _reused_stage() -> dict[str, Any]:
    examples = _schema("model/build")["$defs"]["BuildPayload"]["examples"]
    (payload,) = (each for each in examples if any("reused_from" in row for row in each.get("stages", [])))
    assert violations(PAYLOAD_ID, payload) == []
    (stage,) = (row for row in payload["stages"] if "reused_from" in row)
    return copy.deepcopy(stage)


@pytest.mark.parametrize("mark", ["source", "reused_from"])
def test_a_reused_check_result_keeps_both_marks(mark: str) -> None:
    result = _reused_check()
    assert violations(CHECK_ID, result) == []
    del result[mark]
    assert violations(CHECK_ID, result)


@pytest.mark.parametrize("mark", ["source", "reused_from"])
def test_a_reused_stage_keeps_both_marks(mark: str) -> None:
    stage = _reused_stage()
    assert violations(STAGE_ID, stage) == []
    del stage[mark]
    assert violations(STAGE_ID, stage)


@pytest.mark.parametrize(("field", "value"), [("seconds", 1.5), ("stage", "parts")])
def test_a_reused_stage_is_a_result_row_of_no_time(field: str, value: Any) -> None:
    stage = _reused_stage()
    stage[field] = value
    assert violations(STAGE_ID, stage)


def _pictured_receipt() -> dict[str, Any]:
    """The example receipt with a reused load case's picture among its outputs, and that case in reused_results."""
    (receipt,) = copy.deepcopy(_schema("store/receipt")["examples"])
    (row,) = _schema("store/receipt")["$defs"]["ReceiptReusedResult"]["examples"]
    receipt["outputs"].append(
        {
            "role": "fea/SCL-0003/tilt_left.png",
            "subject": "SCL-0003",
            "sha256": "e1f3a5b7c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f3",
            "size": 184320,
            "producer": row["entry"],
        }
    )
    receipt["reused_results"] = [copy.deepcopy(row)]
    return receipt


@pytest.mark.parametrize("reused", ["omitted", "empty", "no load case"])
def test_a_receipt_with_a_cache_produced_output_lists_its_reuse(reused: str) -> None:
    # Without its list such a receipt would read as fresh, and a release takes only a build that reused nothing.
    receipt = _pictured_receipt()
    assert violations(RECEIPT_ID, receipt) == []
    if reused == "omitted":
        del receipt["reused_results"]
    elif reused == "empty":
        receipt["reused_results"] = []
    else:
        receipt["reused_results"][0] = {
            **_pair_row(),
            "reused_from": receipt["reused_results"][0]["reused_from"],
        }
        assert violations(f"{RECEIPT_ID}#/$defs/ReceiptReusedResult", receipt["reused_results"][0]) == []
    assert violations(RECEIPT_ID, receipt)


def _pair_row() -> dict[str, Any]:
    entry = _entry("pair")
    return {
        "kind": "pair",
        "key": entry["key"],
        "key_document": entry["key_document"],
        "entry": f"result-cache/pair/{entry['key']}",
        "payload_sha256": entry["payload_sha256"],
    }
