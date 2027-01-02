# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``result.retrieve``: the next part of a saved result (spec 008, FR-039, FR-040, FR-049, FR-054; research R12,
R13; quickstart.md scenario 8; bead bhn-bsas).

Each test cuts a result through ``bound()`` and the real ``ResultStore``, then calls ``retrieve`` with the handle the
cut gave, and joins the parts by FR-039's rule."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Envelope, violations
from benchhand_contracts.models.common.finding_schema import Finding as GeneratedFinding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.envelope.retrieve_schema import RetrievedPart
from benchhand_contracts.models.provider.protocol_schema import Artifact
from benchhand_contracts.models.tool.descriptor_schema import Access
from benchhand_core.envelope import ResultParts, build
from benchhand_core.envelope.bounded import PART_UNSHOWABLE, Fit, bound
from benchhand_core.envelope.handle_rows import (
    HandleRows,
    RegistryTools,
    ReplayTools,
)
from benchhand_core.envelope.handle_store import DATABASE
from benchhand_core.envelope.limits import HANDLE_MAX_ROWS as MAX_ROWS
from benchhand_core.envelope.marks import marked_lists
from benchhand_core.envelope.retrieve import retrieve
from benchhand_core.envelope.store import (
    DROPPED_HANDLES_MAX,
    HandleRefused,
    PartFound,
    ResultStore,
    serialise_whole,
)
from benchhand_core.middleware import ToolRegistry
from benchhand_core.middleware.step import CallContext
from benchhand_core.record.finding import Finding
from contracts_gen.normalise import LiftedTool
from contracts_gen.sources import MODELS_OUT, REPO_ROOT, SCHEMAS_OUT, load_contracts
from contracts_gen.tools import write_tool_registry
from middleware.conftest import tool_descriptor
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from .test_bounded import (
    FAIL,
    GATE_VIEW,
    OK,
    context,
    finding,
    gate_view,
    long_gate_view,
    payload_of,
    stamped,
)

RETRIEVE_OUTPUT = json.loads(
    files("benchhand_contracts")
    .joinpath("tools/result.retrieve.output.schema.json")
    .read_text(encoding="utf-8")
)
RETRIEVE_REGISTRY = Registry().with_resource(
    RETRIEVE_OUTPUT["$id"], DRAFT202012.create_resource(RETRIEVE_OUTPUT)
)
ABSENT = "absent"
REFUSED = EnvelopeStatus.refused
PART_BUDGET = 1_500
"""The size a part is held to in the tests that need many parts."""
BOUND = 20_000


def size(envelope: Envelope) -> int:
    return len(serialise_whole(envelope))


def output_violations(envelope: Envelope) -> list[Any]:
    return violations(RETRIEVE_OUTPUT["$id"], envelope.to_wire(), registry=RETRIEVE_REGISTRY)


def fetch(
    store: ResultStore, handle: str | None, budget: int = PART_BUDGET, limit: int = 200
) -> list[Envelope]:
    """Every part from ``handle`` on, each fetched with the handle of the part before it."""
    parts: list[Envelope] = []
    while handle is not None:
        part = retrieve(context(), handle, store=store, budget=budget)
        parts.append(part)
        handle = None if part.truncated is None else part.truncated.handle
        assert len(parts) < limit
    return parts


def retrieved(part: Envelope) -> dict[str, Any]:
    """The ``RetrievedPart`` of a part envelope, as plain JSON."""
    return payload_of(part)


def cut(whole: Envelope, budget: int) -> tuple[ResultStore, str | None, Envelope]:
    """``whole`` cut to ``budget`` and saved in a fresh store: the store, the first handle and the part shown."""
    store = ResultStore()
    result = bound(whole, context(), budget, store=store)
    assert result.fit in {Fit.cut, Fit.does_not_fit}
    return store, result.handle, result.envelope


def joined(shown: Envelope, parts: list[Envelope], whole: Envelope) -> tuple[list[Any], dict[str, Any]]:
    """The findings and the payload of ``whole`` rebuilt by FR-039's rule: the shown findings followed by each
    part's, less the ``synthetic: true`` ones; each marked list as its slices joined; each unmarked field from the
    first envelope that holds it."""
    stamp = whole.provenance
    marked = {path[0] for path in marked_lists(stamp.contracts.payload.id)}  # type: ignore[union-attr]
    findings = list(shown.findings)
    payload: dict[str, Any] = {}
    slices = [payload_of(shown)] if shown.payload is not None else []
    for part in parts:
        findings += [item for item in part.findings if not item.synthetic]
        if "payload" in retrieved(part):
            slices.append(retrieved(part)["payload"])
    for piece in slices:
        for name, value in piece.items():
            if name in marked:
                payload.setdefault(name, []).extend(value)
            else:
                payload.setdefault(name, value)
    return findings, payload


def mixed_findings(errors: int = 60, warnings: int = 40, infos: int = 20) -> list[Finding]:
    return (
        [finding(n) for n in range(errors)]
        + [finding(n, Severity.warning) for n in range(warnings)]
        + [finding(n, Severity.info) for n in range(infos)]
    )


def gate_result(findings: list[Finding], view: dict[str, Any]) -> Envelope:
    return stamped(build(ResultParts(status=OK, check=[FAIL], findings=findings, payload=view)), GATE_VIEW)


def artifact(n: int) -> Artifact:
    return Artifact(
        path=f"/home/user/lamp/.benchhand/sealed/checks/v3/{n}.json",
        media_type="application/json",
        role="check-result",
        bytes=2048 + n,
        sha256="9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    )


def action(n: int, reason: str = "the full check of the staged build is still running") -> EnvelopeNextAction:
    return EnvelopeNextAction(
        tool="jobs.status", arguments={"job_id": f"{n:012x}"}, reason=reason, needs_user=False
    )


def fallback_whole(
    *,
    reason: str = "Seal waits for the staged build. " * 120,
    actions: list[EnvelopeNextAction] | None = None,
    artifacts: int = 6,
    findings: int = 30,
    stamp: dict[str, Any] | None = None,
) -> Envelope:
    """A refused result whose kept parts (its reason, next actions and artifacts) are too large for a budget of a
    few thousand bytes, so the cut is spec 011's fallback."""
    whole = build(
        ResultParts(
            status=REFUSED,
            reason=reason,
            findings=[finding(n) for n in range(findings)],
            next_actions=[action(n) for n in range(12)] if actions is None else actions,
            artifacts=[artifact(n) for n in range(artifacts)],
        )
    )
    held = stamped(whole, GATE_VIEW)
    if stamp is None:
        return held
    return held.model_copy(update={"provenance": stamp})


# --- the join (FR-039, SC-012) ------------------------------------------------------------------------------


def test_parts_join_to_whole() -> None:
    view = gate_view(blockers=120, incomplete=30)
    whole = gate_result(mixed_findings(), view)
    store, handle, shown = cut(whole, 5_000)

    parts = fetch(store, handle, budget=3_000)

    findings, payload = joined(shown, parts, whole)
    assert len(parts) == 15
    assert not any("lossy" in retrieved(part) for part in parts)
    assert not any(item.synthetic for part in parts for item in part.findings)
    assert findings == list(whole.findings)
    assert payload == view
    assert [retrieved(part)["part"] for part in parts] == list(range(2, 17))


def test_lossy_join() -> None:
    huge = finding(1, message="h" * 5_000)
    view = gate_view(blockers=3)
    view["incomplete_scope"] = [{"kind": "part", "id": "A" * 3_000}, {"kind": "part", "id": "B"}]
    findings = [finding(0), huge, finding(2)]
    whole = gate_result(findings, view)
    store, handle, shown = cut(whole, 3_500)

    parts = fetch(store, handle, budget=PART_BUDGET)

    lossy = [part for part in parts if "lossy" in retrieved(part)]
    standins = [(item.code, item.subject, item.synthetic) for part in parts for item in part.findings]
    assert [retrieved(part)["lossy"] for part in lossy] == [True, True]
    assert [item for item in standins if item[0] == PART_UNSHOWABLE] == [
        (PART_UNSHOWABLE, "/findings/1", True),
        (PART_UNSHOWABLE, "/payload/incomplete_scope/0", True),
    ]
    rebuilt, payload = joined(shown, parts, whole)
    assert rebuilt == [whole.findings[0], whole.findings[2]]
    assert payload == view | {"incomplete_scope": [{"kind": "part", "id": "B"}]}
    assert all(size(part) <= PART_BUDGET for part in parts)


# --- the saved metadata after a fallback (FR-054) -----------------------------------------------------------

METADATA = ("guidance", "reason", "next_actions", "artifacts", "stamp")


def artifact_wire(n: int) -> dict[str, Any]:
    return {
        "path": f"/home/user/lamp/.benchhand/sealed/checks/v3/{n}.json",
        "mediaType": "application/json",
        "role": "check-result",
        "bytes": 2048 + n,
        "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    }


def action_wire(
    n: int, reason: str = "the full check of the staged build is still running"
) -> dict[str, Any]:
    return {
        "tool": "jobs.status",
        "arguments": {"job_id": f"{n:012x}"},
        "reason": reason,
        "needs_user": False,
    }


def stamp_wire(whole: Envelope) -> dict[str, Any]:
    return whole.provenance.model_dump(mode="json", by_alias=True, exclude_unset=True)  # type: ignore[union-attr]


def saved_whole(store: ResultStore, handle: str | None) -> Envelope:
    found = store.lookup(context(), str(handle))
    assert isinstance(found, PartFound)
    return found.whole


def test_fallback_first_part_saved_fields() -> None:
    reason = "Seal waits for the staged build. " * 40
    whole = fallback_whole(reason=reason, findings=40)
    store, handle, _ = cut(whole, 2_000)
    saved = saved_whole(store, handle)

    parts = fetch(store, handle, budget=9_000)

    first = retrieved(parts[0])
    assert first["part"] == 2
    assert first["guidance"] == saved.guidance
    assert first["reason"] == reason
    assert first["next_actions"] == [action_wire(n) for n in range(12)]
    assert first["artifacts"] == [artifact_wire(n) for n in range(6)]
    assert first["stamp"] == stamp_wire(saved)
    assert "metadata_continues" not in first
    assert [len(part.findings) for part in parts] == [10, 30]
    for later in parts[1:]:
        assert set(retrieved(later)) == {"tool", "whole_status", "part"}
    assert [item for part in parts for item in part.findings] == list(saved.findings)


def test_metadata_larger_than_one_part() -> None:
    actions = [action(n) for n in range(12)]
    actions[5] = action(5, reason="why " * 600)
    reason = "Seal waits for the staged build. " * 120
    whole = fallback_whole(reason=reason, actions=actions, artifacts=8)
    store, handle, _ = cut(whole, 2_000)
    saved = saved_whole(store, handle)

    parts = fetch(store, handle, budget=PART_BUDGET)

    pieces = [retrieved(part) for part in parts]
    ended = next(n for n, piece in enumerate(pieces) if "metadata_continues" not in piece)
    assert ended == 13
    assert all(piece["metadata_continues"] is True for piece in pieces[:ended])
    named = [name for piece in pieces for name in piece if name in METADATA]
    assert named == sorted(named, key=METADATA.index)
    assert "".join(piece.get("guidance", "") for piece in pieces) == saved.guidance
    assert "".join(piece.get("reason", "") for piece in pieces) == reason
    assert [item for piece in pieces for item in piece.get("next_actions", [])] == [
        action_wire(n) for n in range(12) if n != 5
    ]
    assert [item for piece in pieces for item in piece.get("artifacts", [])] == [
        artifact_wire(n) for n in range(8)
    ]
    assert [piece["stamp"] for piece in pieces if "stamp" in piece] == [stamp_wire(saved)]
    for part, piece in zip(parts, pieces, strict=True):
        assert size(part) <= PART_BUDGET
        assert output_violations(part) == []
        RetrievedPart.model_validate(piece)
        if "metadata_continues" in piece:
            assert "payload" not in piece
    standins = [item for part in parts for item in part.findings if item.synthetic]
    assert [(item.code, item.subject, item.severity) for item in standins] == [
        (PART_UNSHOWABLE, "/next_actions/5", Severity.error)
    ]
    assert "is 2491 bytes in RFC 8785 form" in standins[0].message
    assert [item for part in parts[:ended] for item in part.findings if not item.synthetic] == []
    assert [item for part in parts for item in part.findings if not item.synthetic] == list(saved.findings)


def big_stamp(whole: Envelope) -> dict[str, Any]:
    """The stamp of ``whole`` with enough input entries to be larger than an empty part."""
    inputs = [{"path": f"design/parts/LMP-{n:04d}/part.yaml", "sha256": f"{n:064x}"} for n in range(40)]
    return stamp_wire(whole) | {"inputs": inputs}


# --- stand-ins name the item (FR-049) -----------------------------------------------------------------------


def standins_of(parts: list[Envelope]) -> list[GeneratedFinding]:
    return [item for part in parts for item in part.findings if item.synthetic]


def test_unshowable_names_pointer_and_size() -> None:
    huge = finding(1, message="h" * 5_000)
    findings_whole = stamped(
        build(ResultParts(status=OK, check=[FAIL], findings=[finding(0), huge, finding(2)])), GATE_VIEW
    )
    list_view = gate_view(blockers=3)
    list_view["incomplete_scope"] = [{"kind": "part", "id": "A" * 3_000}, {"kind": "part", "id": "B"}]
    list_whole = gate_result([finding(0)], list_view)
    field_whole = gate_result([], long_gate_view(blockers=2, incomplete=1))

    from_finding = standins_of(fetch(*cut(findings_whole, 2_000)[:2], budget=1_000))
    from_item = standins_of(fetch(*cut(list_whole, 3_500)[:2], budget=PART_BUDGET))
    from_field = standins_of(fetch(*cut(field_whole, 1_000)[:2], budget=1_300))

    assert [(item.subject, item.severity) for item in from_finding] == [("/findings/1", Severity.error)]
    assert "is 5123 bytes in RFC 8785 form" in from_finding[0].message
    assert [item.subject for item in from_item] == ["/payload/incomplete_scope/0"]
    assert "is 3023 bytes in RFC 8785 form" in from_item[0].message
    assert [item.subject for item in from_field] == [
        "/payload/gate",
        "/payload/version",
        "/payload/listing_sha256",
        "/payload/evidence_blockers/0",
        "/payload/evidence_blockers/1",
        "/payload/incomplete_scope/0",
    ]
    assert "is 1502 bytes in RFC 8785 form" in from_field[0].message
    assert "is 106 bytes in RFC 8785 form" in from_field[3].message
    for standin in [*from_finding, *from_item, *from_field]:
        assert (standin.code, standin.synthetic) == (PART_UNSHOWABLE, True)
        assert "command line prints it whole" in standin.message


def test_stamp_unshowable() -> None:
    plain = build(ResultParts(status=OK, check=[FAIL], findings=[finding(0)], payload=gate_view(blockers=1)))
    whole = fallback_whole()
    stamp = big_stamp(whole)
    kept = plain.model_copy(update={"provenance": stamp})
    store, handle, _ = cut(kept, 1_000)

    parts = fetch(store, handle, budget=PART_BUDGET)

    canonical = json.dumps(stamp, sort_keys=True, separators=(",", ":")).encode()
    standins = standins_of(parts)
    assert [item.subject for item in standins] == ["/stamp"]
    assert f"is {len(canonical)} bytes in RFC 8785 form" in standins[0].message
    assert hashlib.sha256(canonical).hexdigest() in standins[0].message
    assert all("stamp" not in retrieved(part) for part in parts)
    lossy = [part for part in parts if retrieved(part).get("lossy")]
    assert len(lossy) == 1
    assert standins[0] in lossy[0].findings
    assert parts[-1].truncated is None
    assert [item for part in parts for item in part.findings if not item.synthetic] == list(kept.findings)


def test_stamp_standin_is_an_error() -> None:
    """FR-049: the ``/stamp`` stand-in is an error, though the saved result itself is fine."""
    plain = build(
        ResultParts(
            status=OK, check=[FAIL], findings=[finding(0, Severity.warning)], payload=gate_view(blockers=1)
        )
    )
    kept = plain.model_copy(update={"provenance": big_stamp(fallback_whole())})
    store, handle, _ = cut(kept, 1_000)

    standins = standins_of(fetch(store, handle, budget=PART_BUDGET))

    assert [(item.code, item.subject, item.severity) for item in standins] == [
        (PART_UNSHOWABLE, "/stamp", Severity.error)
    ]


# --- the original's outcome, the bound and the cursor --------------------------------------------------------


@pytest.mark.parametrize("status", [REFUSED, EnvelopeStatus.error])
def test_join_refused_and_error_originals(status: EnvelopeStatus) -> None:
    findings = [finding(n) for n in range(60)]
    parts = ResultParts(
        status=status,
        findings=findings,
        reason="Seal waits for the staged build." if status is REFUSED else None,
        next_actions=[action(0)] if status is REFUSED else [],
    )
    whole = stamped(build(parts), GATE_VIEW)
    store, handle, shown = cut(whole, 4_000)

    fetched = fetch(store, handle, budget=3_000)

    assert shown.status is status
    assert [retrieved(part)["whole_status"] for part in fetched] == [status.value] * len(fetched)
    assert [part.status for part in fetched] == [OK] * len(fetched)
    assert [part.verdict for part in fetched] == [None] * len(fetched)
    assert all("whole_verdict" not in retrieved(part) for part in fetched)
    assert [*shown.findings, *(item for part in fetched for item in part.findings)] == list(whole.findings)


def test_parts_validate_under_bound() -> None:
    view = gate_view(blockers=999, incomplete=300)
    whole = gate_result(mixed_findings(errors=600, warnings=200, infos=100), view)
    store, handle, _ = cut(whole, BOUND - 1_000)

    parts = fetch(store, handle, budget=BOUND - 1_000)

    assert len(parts) == 14
    for part in parts:
        assert size(part) <= BOUND
        assert output_violations(part) == []
        piece = RetrievedPart.model_validate(retrieved(part))
        assert piece.whole_verdict == FAIL
        if "payload" in retrieved(part):
            assert violations(GATE_VIEW, retrieved(part)["payload"]) == []


def test_part_cut_again() -> None:
    whole = gate_result(mixed_findings(), gate_view(blockers=120, incomplete=30))
    store, handle, _ = cut(whole, 5_000)

    parts = fetch(store, handle, budget=3_000)

    second = parts[1]
    assert retrieved(second)["part"] == 3
    assert second.truncated is not None
    assert second.truncated.left_out.findings.model_dump() == {"error": 10, "warning": 40, "info": 20}
    # every finding is not yet shown, so every marked list item remains
    view = gate_view(blockers=120, incomplete=30)
    items = [*view["evidence_blockers"], *view["incomplete_scope"]]
    assert second.truncated.left_out.payload_bytes == sum(
        len(json.dumps(item, separators=(",", ":"))) for item in items
    )
    assert second.next_actions[0].tool == "result.retrieve"
    assert second.next_actions[0].arguments == {"handle": second.truncated.handle}
    assert second.next_actions[0].needs_user is False
    assert retrieved(parts[2])["part"] == 4
    assert parts[-1].truncated is None
    assert [action.tool for action in parts[-1].next_actions] == []
    assert bound(second, context(), 3_000, store=ResultStore()).fit is Fit.whole


def test_every_retrieval_ends() -> None:
    actions = [action(n) for n in range(12)]
    actions[5] = action(5, reason="why " * 600)
    base = fallback_whole(actions=actions, findings=5)
    findings = [*base.findings[:2], finding(2, message="h" * 5_000), *base.findings[2:]]
    whole = base.model_copy(update={"findings": findings})
    store, handle, _ = cut(whole, 2_000)

    parts = fetch(store, handle, budget=PART_BUDGET)

    cursors = [store.lookup(context(), str(handle))]
    cursors += [store.lookup(context(), str(part.truncated.handle)) for part in parts if part.truncated]
    positions = [
        (found.cursor.metadata, found.cursor.position) for found in cursors if isinstance(found, PartFound)
    ]
    assert len(positions) == len(parts)
    assert len(set(positions)) == len(positions)
    assert positions[0] == ((0, 0), 0)
    assert positions[-1][0] is None
    assert [item.subject for part in parts for item in part.findings if item.synthetic] == [
        "/next_actions/5",
        "/findings/2",
    ]
    assert parts[-1].truncated is None


# --- refusals, handles and the original call (FR-039, FR-040) -----------------------------------------------

UNKNOWN_REASON = "The handle names no saved result."


def elsewhere(*, session: str = "s1") -> CallContext:
    return replace(context(), project_root=Path("/p/other"), session_id=session)


def test_unknown_and_other_project_same_refusal() -> None:
    whole = gate_result(mixed_findings(), gate_view(blockers=10))
    store, handle, _ = cut(whole, 3_000)
    assert handle is not None

    never_issued = retrieve(context(), "ab" * 16, store=store)
    other_live = retrieve(elsewhere(), handle, store=store)
    store.end_session("s1")  # the handle's own session ends: its result is dropped
    other_ended = retrieve(elsewhere(session="s2"), handle, store=store)
    owner_ended = retrieve(context(), handle, store=store)

    assert never_issued == other_live == other_ended
    assert [item.code for item in owner_ended.findings] == ["envelope.handle_expired"]
    assert never_issued.status is REFUSED
    assert never_issued.reason == UNKNOWN_REASON
    assert [(item.code, item.severity) for item in never_issued.findings] == [
        ("envelope.handle_unknown", Severity.error)
    ]
    assert never_issued.findings[0].argument.pointer == "/handle"  # type: ignore[union-attr]
    assert [(item.tool, item.arguments, item.needs_user) for item in never_issued.next_actions] == [
        ("flow.guide", {}, False)
    ]
    assert never_issued.payload is None
    text = serialise_whole(other_live).decode()
    assert "flow.gate" not in text
    assert handle not in text


def test_session_and_dropped_handles_are_expired_not_unknown() -> None:
    whole = gate_result(mixed_findings(), gate_view(blockers=10))
    store, handle, _ = cut(whole, 3_000)
    assert handle is not None

    ended = retrieve(replace(context(), session_id="s2"), handle, store=store)

    assert ended.status is REFUSED
    assert [item.code for item in ended.findings] == ["envelope.handle_expired"]
    assert [item.tool for item in ended.next_actions] == ["flow.guide"]


def test_handles_independent() -> None:
    whole = gate_result(mixed_findings(), gate_view(blockers=10))
    store, first, _ = cut(whole, 3_000)
    assert first is not None
    second_part = retrieve(context(), first, store=store, budget=PART_BUDGET)
    assert second_part.truncated is not None
    second = second_part.truncated.handle
    other = bound(whole, context(), 3_000, store=store).handle

    assert first != second
    assert other is not None
    assert all(re.fullmatch(r"[0-9a-f]{32}", handle) for handle in (first, second, other))
    assert len(os.path.commonprefix([first, second])) < 6
    assert abs(int(first, 16) - int(second, 16)) != 1
    assert abs(int(first, 16) - int(other, 16)) != 1
    neighbour = second[:-1] + ("1" if second[-1] == "0" else "0")
    guessed = retrieve(context(), neighbour, store=store)
    assert [item.code for item in guessed.findings] == ["envelope.handle_unknown"]


def test_reconnect_keeps_handles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("benchhand_core.envelope.bounded._process_store", None)
    whole = gate_result(mixed_findings(), gate_view(blockers=10))
    result = bound(whole, context(), 3_000)
    assert result.handle is not None
    before = retrieve(context(), result.handle, budget=PART_BUDGET)

    reconnected = replace(context(), call_id="c2")
    after = retrieve(reconnected, result.handle, budget=PART_BUDGET)

    assert before.status is OK
    assert after == before
    assert after.truncated is not None
    assert retrieve(reconnected, after.truncated.handle, budget=PART_BUDGET).status is OK


def test_a_handle_the_store_refuses_gives_the_stores_refusal() -> None:
    store = ResultStore(max_result_bytes=1_000)
    whole = gate_result(mixed_findings(), gate_view(blockers=10))
    result = bound(whole, context(), 3_000, store=store)
    assert result.handle is not None
    assert isinstance(store.lookup(context(), result.handle), HandleRefused)

    refused = retrieve(context(), result.handle, store=store)

    assert [item.code for item in refused.findings] == ["envelope.handle_not_saved"]


# --- the budget counts bytes, and a part that can't fit is refused (bhn-bsas r1) ------------------------------


def test_a_part_is_sized_in_utf8_bytes_not_characters() -> None:
    """A next action whose reason is 4,800 emoji is under the 5,000-character quota but over 19,000 bytes: the retrieved
    part's own next actions count bytes, so no part is sent over the budget."""
    emoji = action(0, reason="\U0001f600" * 4_800)
    whole = fallback_whole(actions=[emoji], findings=5)
    store, handle, _ = cut(whole, 2_000)

    parts = fetch(store, handle, budget=BOUND)

    assert all(size(part) <= BOUND for part in parts)
    assert parts[-1].truncated is None


def test_a_part_that_cannot_fit_is_refused_without_a_handle() -> None:
    whole = fallback_whole(findings=5)
    store, handle, _ = cut(whole, 2_000)

    part = retrieve(context(), str(handle), store=store, budget=300)

    assert part.status is REFUSED
    assert part.truncated is None
    assert store.session_handles(context()) == 1


# --- a result without a stamp (FR-045) ----------------------------------------------------------------------


def test_a_result_with_no_stamp_is_retrieved_by_the_tool_name_saved_with_it() -> None:
    whole = build(ResultParts(status=OK, check=[FAIL], findings=mixed_findings()))
    assert whole.provenance is None
    store = ResultStore()
    result = bound(whole, context(), 3_000, store=store, tool="flow.gate")
    assert result.handle is not None

    parts = fetch(store, result.handle, budget=PART_BUDGET)

    assert all(part.status is OK for part in parts)
    assert {retrieved(part)["tool"] for part in parts} == {"flow.gate"}
    shown = len(result.envelope.findings)
    assert shown + sum(len(part.findings) for part in parts) == len(whole.findings)


# --- the last part gets the whole budget -------------------------------------------------------------------


def padded_stamp(base: dict[str, Any], target: int) -> dict[str, Any]:
    """``base`` with input entries added until its compact JSON is exactly ``target`` bytes."""
    stamp = base | {"inputs": []}
    while len(json.dumps(stamp, separators=(",", ":"))) < target - 250:
        count = len(stamp["inputs"])
        stamp["inputs"].append({"path": f"design/p/{count:05d}.yaml", "sha256": f"{count:064x}"})
    last = {"path": "x", "sha256": "0" * 64}
    stamp["inputs"].append(last)
    last["path"] = "x" * (target - len(json.dumps(stamp, separators=(",", ":"))) + 1)
    return stamp


def test_a_stamp_that_fits_the_last_part_is_shown_not_replaced() -> None:
    whole = fallback_whole(findings=0, artifacts=0, actions=[action(0)], reason="Seal waits.")
    stamp = padded_stamp(stamp_wire(whole), 19_650)
    kept = whole.model_copy(update={"provenance": stamp})
    store, handle, _ = cut(kept, 2_000)

    parts = fetch(store, handle, budget=BOUND)

    assert len(json.dumps(stamp, separators=(",", ":"))) == 19_650
    assert standins_of(parts) == []
    assert [retrieved(part)["stamp"] for part in parts if "stamp" in retrieved(part)] == [stamp]
    assert all(size(part) <= BOUND for part in parts)
    assert parts[-1].truncated is None


# --- a retry at another budget skips nothing ---------------------------------------------------------------


def test_a_retry_with_a_smaller_budget_skips_no_finding() -> None:
    whole = gate_result(mixed_findings(), gate_view(blockers=10))
    store, handle, shown = cut(whole, 3_000)
    assert handle is not None
    found = store.lookup(context(), handle)
    assert isinstance(found, PartFound)
    retrieve(context(), handle, store=store, budget=6_000)  # issues the continuation of a large part

    parts = fetch(store, handle, budget=1_200)

    findings, _ = joined(shown, parts, whole)
    assert findings == list(found.whole.findings)


# --- the result_handles rows and the re-run call of an expired handle (FR-040, FR-048; bead bhn-z864) ---------

READ_TOOL = "synthetic.read_view"
WRITE_TOOL = "synthetic.write_view"
ADMIN_TOOL = "synthetic.admin_view"
READ_ARGUMENTS = {"status": "ok", "warm": False, "warm_reason": "cold", "findings": [], "next_actions": []}
"""A value the packaged envelope contract, which the synthetic tools take as their input contract, accepts."""
NOW = 1_800_000_000.0
DAY = 86_400.0


def handles_registry(folder: Path) -> ToolRegistry:
    """A registry of one ``read``, one ``write`` and one ``admin`` tool, each taking the envelope contract as its
    input, with the generator's bundles."""
    lifted = [
        LiftedTool(
            "envelope/envelope.schema.json",
            None,
            tool_descriptor(name, access).model_dump(mode="json", exclude_none=True),
            "../tool/descriptor.schema.json#/$defs/ToolAnnotations",
        )
        for name, access in (
            (READ_TOOL, Access.read),
            (WRITE_TOOL, Access.write),
            (ADMIN_TOOL, Access.admin),
        )
    ]
    write_tool_registry(lifted, load_contracts(REPO_ROOT / SCHEMAS_OUT), REPO_ROOT / MODELS_OUT, folder)
    bodies = dict.fromkeys((READ_TOOL, WRITE_TOOL, ADMIN_TOOL), lambda _call: None)
    return ToolRegistry.load(bodies, defined_flags=set(), enabled_flags=set(), folder=folder)  # type: ignore[arg-type]


@pytest.fixture
def tools(tmp_path: Path) -> ReplayTools:
    return RegistryTools(handles_registry(tmp_path / "registry"))


def project_context(tmp_path: Path, *, session: str = "s1") -> CallContext:
    folder = tmp_path / "lamp"
    folder.mkdir(exist_ok=True)
    return replace(context(), project_root=folder, session_id=session)


def project_store(tools: ReplayTools | None, *, max_session_results: int = 256) -> ResultStore:
    return ResultStore(rows=HandleRows(tools, clock=lambda: NOW), max_session_results=max_session_results)


def cut_by(
    store: ResultStore,
    ctx: CallContext,
    tool: str,
    arguments: dict[str, Any] | None,
    *,
    blockers: int = 10,
) -> str:
    """A result cut through ``bound()``, saved with ``tool`` and ``arguments`` for ``ctx``; its handle."""
    whole = gate_result(mixed_findings(), gate_view(blockers=blockers))
    handle = bound(whole, ctx, 3_000, store=store, tool=tool, arguments=arguments).handle
    assert handle is not None
    return handle


def database(ctx: CallContext) -> sqlite3.Connection:
    assert ctx.project_root is not None
    return sqlite3.connect(ctx.project_root / DATABASE)


def seed(  # noqa: PLR0913 - one row's columns, which each test sets as it needs
    ctx: CallContext, handle: str, project: Path, tool: str, arguments: Any, written_at: float = NOW
) -> None:
    """A row as an earlier run, or another writer, might have left it."""
    connection = database(ctx)
    with connection:
        connection.execute(
            "INSERT INTO result_handles VALUES (?, ?, ?, ?, ?, ?)",
            (
                handle,
                str(project),
                "s0",
                tool,
                None if arguments is None else json.dumps(arguments),
                written_at,
            ),
        )
    connection.close()


def next_calls(refusal: Envelope) -> list[tuple[str, dict[str, Any] | None, bool]]:
    return [(item.tool, item.arguments, item.needs_user) for item in refusal.next_actions]


def test_expired_handle_rerun(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    store = project_store(tools)
    handle = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)
    store.end_session("s1")

    refused = retrieve(ctx, handle, store=store)

    assert refused.status is REFUSED
    assert [item.code for item in refused.findings] == ["envelope.handle_expired"]
    assert next_calls(refused) == [(READ_TOOL, READ_ARGUMENTS, False)]


def test_handle_of_an_earlier_server_run_rerun(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    handle = cut_by(project_store(tools), ctx, READ_TOOL, READ_ARGUMENTS)

    refused = retrieve(
        replace(ctx, session_id="s2"), handle, store=project_store(tools)
    )  # a new server process

    assert [item.code for item in refused.findings] == ["envelope.handle_expired"]
    assert next_calls(refused) == [(READ_TOOL, READ_ARGUMENTS, False)]


def test_dropped_result_rerun(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    store = project_store(tools, max_session_results=1)
    dropped = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS, blockers=10)
    kept = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS, blockers=11)

    refused = retrieve(ctx, dropped, store=store)

    assert [item.code for item in refused.findings] == ["envelope.handle_expired"]
    assert next_calls(refused) == [(READ_TOOL, READ_ARGUMENTS, False)]
    assert retrieve(ctx, kept, store=store).status is OK


def broken_database(ctx: CallContext) -> None:
    """The project's machine folder replaced by a file, so no handle cache can be opened."""
    assert ctx.project_root is not None
    shutil.rmtree(ctx.project_root / ".benchhand")
    (ctx.project_root / ".benchhand").write_text("not a folder")


def deleted_table(ctx: CallContext) -> None:
    connection = database(ctx)
    with connection:
        connection.execute("DROP TABLE result_handles")
    connection.close()


@pytest.mark.parametrize(
    "breakage", [None, deleted_table, broken_database], ids=["no project", "deleted table", "unavailable"]
)
def test_no_row_offers_guide(
    tmp_path: Path, tools: ReplayTools, breakage: Callable[[CallContext], None] | None
) -> None:
    ctx = project_context(tmp_path)
    store = project_store(tools)
    handle = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)
    store.end_session("s1")
    if breakage is None:
        ctx = replace(ctx, project_root=None)
        store = project_store(tools)
        handle = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)
        store.end_session("s1")
    else:
        breakage(ctx)

    refused = retrieve(ctx, handle, store=store)

    assert [item.code for item in refused.findings] == ["envelope.handle_expired"]
    assert next_calls(refused) == [("flow.guide", {}, False)]


def test_a_lookup_with_no_database_creates_nothing(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)

    refused = retrieve(ctx, "a" * 32, store=project_store(tools))

    assert [item.code for item in refused.findings] == ["envelope.handle_unknown"]
    assert next_calls(refused) == [("flow.guide", {}, False)]
    assert os.listdir(tmp_path / "lamp") == []


def test_a_lookup_with_the_table_dropped_leaves_it_dropped(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    store = project_store(tools)
    handle = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)
    store.end_session("s1")
    deleted_table(ctx)

    refused = retrieve(ctx, handle, store=store)

    assert [item.code for item in refused.findings] == ["envelope.handle_expired"]
    assert next_calls(refused) == [("flow.guide", {}, False)]
    connection = database(ctx)
    try:
        tables = connection.execute("SELECT name FROM sqlite_master WHERE name = 'result_handles'").fetchall()
    finally:
        connection.close()
    assert tables == []


def test_replay_checks(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    store = project_store(tools)
    cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)  # opens the database and makes the table
    cases = {
        "write": (WRITE_TOOL, READ_ARGUMENTS),
        "admin": (ADMIN_TOOL, READ_ARGUMENTS),
        "unregistered": ("synthetic.gone", READ_ARGUMENTS),
        "failing the current input contract": (READ_TOOL, {"status": "unknown"}),
    }
    handles = {}
    for number, (name, (tool, arguments)) in enumerate(cases.items()):
        handles[name] = f"{number:032x}"
        seed(ctx, handles[name], ctx.project_root, tool, arguments)  # type: ignore[arg-type]

    for name, (tool, _) in cases.items():
        refused = retrieve(ctx, handles[name], store=project_store(tools))

        assert [item.code for item in refused.findings] == ["envelope.handle_expired"], name
        assert [(item.tool, item.arguments) for item in refused.next_actions] == [("flow.guide", {})], name
        assert tool in refused.next_actions[0].reason, name
        assert tool not in [item.tool for item in refused.next_actions], name


def test_a_foreign_row_and_an_unknown_handle_answer_alike_after_the_history_overflowed(
    tmp_path: Path, tools: ReplayTools
) -> None:
    ctx = project_context(tmp_path)
    store = ResultStore(rows=HandleRows(tools, clock=lambda: NOW), max_session_results=1, max_result_bytes=10)
    cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)  # opens the database and makes the table
    seed(ctx, "c" * 32, tmp_path / "elsewhere", READ_TOOL, READ_ARGUMENTS)
    for number in range(DROPPED_HANDLES_MAX + 2):  # no tool name, so no row: only the history overflows
        store.save(ctx, build(ResultParts(status=EnvelopeStatus.ok, payload={"n": str(number) * 8})))

    foreign = retrieve(ctx, "c" * 32, store=store)
    unknown = retrieve(ctx, "d" * 32, store=store)

    assert foreign == unknown
    assert [item.code for item in foreign.findings] == ["envelope.handle_expired"]
    assert next_calls(foreign) == [("flow.guide", {}, False)]
    assert READ_TOOL not in serialise_whole(foreign).decode()


def test_other_project_row_unknown(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    store = project_store(tools)
    cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)
    seed(ctx, "c" * 32, tmp_path / "elsewhere", READ_TOOL, READ_ARGUMENTS)

    other = retrieve(ctx, "c" * 32, store=project_store(tools))
    never_issued = retrieve(ctx, "d" * 32, store=project_store(tools))

    assert other == never_issued
    assert [item.code for item in other.findings] == ["envelope.handle_unknown"]
    assert next_calls(other) == [("flow.guide", {}, False)]
    assert READ_TOOL not in serialise_whole(other).decode()


def read_row(ctx: CallContext, handle: str) -> tuple[Any, ...] | None:
    connection = database(ctx)
    try:
        return connection.execute(
            "SELECT tool, arguments FROM result_handles WHERE handle = ?", (handle,)
        ).fetchone()
    finally:
        connection.close()


def test_read_arguments_stored_unscanned(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    store = project_store(tools)
    secret = {**READ_ARGUMENTS, "warm_reason": "api_key=hunter2-sk-live-0123456789"}
    read = cut_by(store, ctx, READ_TOOL, secret)
    write = cut_by(store, ctx, WRITE_TOOL, READ_ARGUMENTS)
    admin = cut_by(store, ctx, ADMIN_TOOL, READ_ARGUMENTS)

    assert read_row(ctx, read) == (READ_TOOL, json.dumps(secret))
    assert read_row(ctx, write) == (WRITE_TOOL, None)
    assert read_row(ctx, admin) == (ADMIN_TOOL, None)


def count_rows(ctx: CallContext) -> int:
    connection = database(ctx)
    try:
        return connection.execute("SELECT COUNT(*) FROM result_handles").fetchone()[0]
    finally:
        connection.close()


def test_retention(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    clock = [NOW]
    rows = HandleRows(tools, clock=lambda: clock[0])
    rows.write(ctx, "1" * 32, READ_TOOL, READ_ARGUMENTS)
    rows.write(ctx, "2" * 32, READ_TOOL, READ_ARGUMENTS)
    clock[0] = NOW + 14 * DAY + 1

    rows.write(ctx, "3" * 32, READ_TOOL, READ_ARGUMENTS)  # the first two are now past 14 days

    assert [read_row(ctx, handle) is None for handle in ("1" * 32, "2" * 32, "3" * 32)] == [True, True, False]

    for number in range(MAX_ROWS):  # 1,000 rows, the newest of which a write keeps
        seed(ctx, f"{number + 16:032x}", ctx.project_root, READ_TOOL, READ_ARGUMENTS, clock[0])  # type: ignore[arg-type]
    assert count_rows(ctx) == MAX_ROWS + 1

    rows.write(ctx, "4" * 32, READ_TOOL, READ_ARGUMENTS)

    assert count_rows(ctx) == MAX_ROWS
    assert read_row(ctx, "3" * 32) is None  # the oldest row
    assert read_row(ctx, f"{16:032x}") is None
    assert read_row(ctx, f"{17:032x}") is not None
    assert read_row(ctx, "4" * 32) is not None


def test_retention_at_lookup(tmp_path: Path, tools: ReplayTools) -> None:
    ctx = project_context(tmp_path)
    store = project_store(tools)
    aged = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS, blockers=10)
    pushed_out = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS, blockers=11)
    kept = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS, blockers=12)
    store.end_session("s1")
    assert next_calls(retrieve(ctx, aged, store=store)) == [(READ_TOOL, READ_ARGUMENTS, False)]
    connection = database(ctx)
    with connection:  # no write since: nothing removes this row
        connection.execute(
            "UPDATE result_handles SET written_at = ? WHERE handle = ?", (NOW - 15 * DAY, aged)
        )
    connection.close()
    assert count_rows(ctx) == 3  # far under the row limit, so only the age can refuse the aged row

    refused = retrieve(ctx, aged, store=store)

    assert [item.code for item in refused.findings] == ["envelope.handle_expired"]
    assert next_calls(refused) == [("flow.guide", {}, False)]

    connection = database(ctx)
    with connection:  # now the rows past the newest 1,000, with no write to remove any
        connection.executemany(
            "INSERT INTO result_handles VALUES (?, ?, 's0', ?, NULL, ?)",
            [(f"{n + 16:032x}", str(ctx.project_root), READ_TOOL, NOW) for n in range(MAX_ROWS - 1)],
        )
    connection.close()
    assert count_rows(ctx) == MAX_ROWS + 2

    refused = retrieve(ctx, pushed_out, store=store)

    assert [item.code for item in refused.findings] == ["envelope.handle_expired"]
    assert next_calls(refused) == [("flow.guide", {}, False)]
    assert next_calls(retrieve(ctx, kept, store=store)) == [(READ_TOOL, READ_ARGUMENTS, False)]


def test_a_result_handles_table_that_differs_is_made_again_at_the_next_write(
    tmp_path: Path, tools: ReplayTools
) -> None:
    """The table is disposable: a write that finds other statements for it drops it and makes it again."""
    ctx = project_context(tmp_path)
    store = project_store(tools)
    cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)
    connection = database(ctx)
    with connection:
        connection.execute("DROP TABLE result_handles")
        connection.execute("CREATE TABLE result_handles (handle TEXT)")
        connection.execute("INSERT INTO result_handles VALUES ('x')")
    connection.close()

    handle = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS, blockers=11)

    assert read_row(ctx, handle) == (READ_TOOL, json.dumps(READ_ARGUMENTS))
    assert count_rows(ctx) == 1


def test_a_cache_file_that_is_not_a_database_is_made_again_at_the_next_write(
    tmp_path: Path, tools: ReplayTools
) -> None:
    """The cache holds only these rows, so a damaged file is replaced, and the lookup before it is no row."""
    ctx = project_context(tmp_path)
    assert ctx.project_root is not None
    store = project_store(tools)
    handle = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)
    store.end_session("s1")
    (ctx.project_root / DATABASE).write_bytes(b"not a database" * 100)

    refused = retrieve(ctx, handle, store=store)
    again = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS, blockers=11)

    assert next_calls(refused) == [("flow.guide", {}, False)]
    assert read_row(ctx, again) == (READ_TOOL, json.dumps(READ_ARGUMENTS))


def test_a_linked_cache_folder_gets_no_row_and_nothing_is_written_through_it(
    tmp_path: Path, tools: ReplayTools
) -> None:
    ctx = project_context(tmp_path)
    assert ctx.project_root is not None
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (ctx.project_root / ".benchhand").mkdir()
    (ctx.project_root / ".benchhand" / "cache").symlink_to(elsewhere)
    store = project_store(tools)
    handle = cut_by(store, ctx, READ_TOOL, READ_ARGUMENTS)
    store.end_session("s1")

    refused = retrieve(ctx, handle, store=store)

    assert next_calls(refused) == [("flow.guide", {}, False)]
    assert list(elsewhere.iterdir()) == []
