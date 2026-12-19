# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fingerprints are formed once per assessment (bhn-mol-592.12): the assembly is written once for every subject that
holds it, the record's indexes are built once, and every ledger row reads one shared view. Each digest is the one the
unshared work gave: the golden below was taken on main before the sharing."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.ledger import EntryContext, _fingerprinted
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.view import RecordView, view
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

PARTS, STEPS, INTERFACES = 400, 2000, 300  # parts, and the assembly's step cap (FR-055) and many interfaces
# sha256 of the fingerprints of every subject of `at_the_caps`, as canonical JSON, on main at 9a74bc4b
GOLDEN = "0ce06be4f04fa7ab23bca5da634b008106dee3db3728cce46f38b2742c88f01c"


def at_the_caps() -> RecordView:
    """A record of `PARTS` made parts, `INTERFACES` interfaces and the step cap, every step with instructions."""
    pns = [f"TST-{i:04d}" for i in range(PARTS)]
    parts = {
        pn: {"make_buy": "make", "intent": {"route": [{"id": f"r-{pn}", "kind": "print", "capability": "x"}]}}
        for pn in pns
    }
    steps = [
        {
            "id": f"s{i}",
            "kind": "join",
            "part": pns[i % PARTS],
            "into": pns[(i * 7 + 1) % PARTS],
            "instructions": ["do it " * 5],
            "interface": f"IF-{i % INTERFACES:03d}",
        }
        for i in range(STEPS)
    ]
    interfaces = {
        f"IF-{i:03d}": {"id": f"IF-{i:03d}", "from": pns[i % PARTS], "to": pns[(i * 3 + 2) % PARTS]}
        for i in range(INTERFACES)
    }
    return RecordView(
        product={},
        requirements_document={},
        requirements={},
        interfaces=interfaces,
        assembly={"operations": steps, "subassemblies": [{"id": "main", "parts": pns}]},
        parts=parts,
        materials={},
        capabilities={},
        evidence=(),
        dispositions=(),
        verification=(),
        approved=frozenset(),
    )


def test_a_canonical_value_digests_as_the_value_it_stands_for() -> None:
    held = {"b": [1, 2.5, None, True], "a": {"é": "ü\u2028", "n": {"z": 1, "y": [{"k": "v"}]}}}
    assert fp.digest({"x": fp.Canonical(held), "w": 1}) == fp.digest({"x": held, "w": 1})
    assert fp.digest([fp.Canonical(held), fp.Canonical(held)]) == fp.digest([held, held])
    assert fp.canonical_json({"x": fp.Canonical(held)}) == json.dumps(
        {"x": held}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def test_a_string_that_looks_like_a_sealed_mark_is_left_as_it_is() -> None:
    value = {"a": "\x00mark:0\x00", "b": fp.Canonical({"c": 1})}
    assert fp.canonical_json(value) == '{"a":"\\u0000mark:0\\u0000","b":{"c":1}}'


def test_a_canonical_value_with_a_nan_is_refused_as_the_value_is() -> None:
    with pytest.raises(ValueError, match="Out of range"):
        fp.Canonical({"a": float("nan")})


def test_every_subject_at_the_caps_has_the_digest_it_had_before_the_sharing() -> None:
    found = fp.subject_fingerprints(at_the_caps(), None, {})
    assert len(found) == 2701
    text = json.dumps(found, sort_keys=True)
    assert fp.digest(text) == GOLDEN


def test_the_assembly_is_written_as_canonical_json_once_for_all_its_made_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written: list[Mapping[str, Any]] = []
    real = fp.canonical_json

    def counting(value: Any) -> str:
        if isinstance(value, Mapping) and "subassemblies" in value and "operations" in value:
            written.append(value)
        return real(value)

    monkeypatch.setattr(fp, "canonical_json", counting)
    fp.subject_fingerprints(at_the_caps(), None, {})
    assert len(written) == 1


def test_an_interface_end_is_resolved_a_bounded_number_of_times_not_once_per_part(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolved: list[object] = []
    real = fp._Values._end_part

    def counting(self: fp._Values, end: object) -> str | None:
        resolved.append(end)
        return real(self, end)

    monkeypatch.setattr(fp._Values, "_end_part", counting)
    fp.subject_fingerprints(at_the_caps(), None, {})
    # two ends of each step, and of each interface for its index and again for its own subject
    assert len(resolved) == 2 * STEPS + 4 * INTERFACES


def test_each_part_is_valued_once_however_many_subjects_have_it_as_a_member(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    formed: list[str] = []
    real = fp._Values._part_values

    def counting(self: fp._Values, pn: str) -> dict[str, Any]:
        formed.append(pn)
        return real(self, pn)

    monkeypatch.setattr(fp._Values, "_part_values", counting)
    fp.subject_fingerprints(at_the_caps(), None, {})
    assert len(formed) == PARTS


def test_a_ledger_of_rows_reads_one_shared_fingerprint_view(
    built: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _ = built
    record = load_record(root)
    record_view = view(record)
    placed, _ = inventory(record.assembly, record.parts)
    expected = {o.id: o for o in required_checks(record_view).obligations}
    sealed = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    context = EntryContext(
        with_guideline_digests(record_view, sealed.guidelines), placed, expected, sealed, date(2026, 6, 1), {}
    )
    formed: list[int] = []
    real = fp._Values.__init__

    def counting(self: fp._Values, *args: Any, **kwargs: Any) -> None:
        formed.append(1)
        real(self, *args, **kwargs)

    monkeypatch.setattr(fp._Values, "__init__", counting)
    subject = {"PN": "LMP-0001", "operation": "print"}
    rows = [
        {
            "id": f"EV-{n}",
            "obligation": "process.fdm.trial@LMP-0001/print",
            "subject": subject,
            "level": "trial",
        }
        for n in range(5)
    ]
    judged = [_fingerprinted(row, index, context) for index, row in enumerate(rows)]
    assert [j.result for j in judged if j is not None] == ["unknown"] * 5
    assert len(formed) == 1
