# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cut (spec 008, FR-036 to FR-039, FR-041, FR-049, FR-053; research R9 to R11; bead bhn-nro4).

The sizes are the bytes of compact JSON, as the store holds them. Each test builds its result with the production
builder and cuts it through ``bound()`` and the real ``ResultStore``."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Envelope, violations
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import (
    EnvelopeNextAction,
    EnvelopeStatus,
    Verdict,
)
from benchhand_contracts.models.jobs.job_schema import JobHandle
from benchhand_core.envelope import LeftOut, ResultParts, bounded, build
from benchhand_core.envelope.bounded import (
    PART_UNSHOWABLE,
    RESULT_BOUND_BYTES,
    Fit,
    Part,
    bound,
    next_part,
)
from benchhand_core.envelope.marks import marked_lists
from benchhand_core.envelope.store import PartFound, ResultStore, serialise_whole
from benchhand_core.middleware.step import CallContext, Surface
from benchhand_core.record.finding import Finding
from referencing import Registry
from referencing.jsonschema import DRAFT202012

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
OUTPUT = json.loads(
    files("benchhand_contracts")
    .joinpath("tools/record.validate.output.schema.json")
    .read_text(encoding="utf-8")
)
OUTPUT_REGISTRY = Registry().with_resource(OUTPUT["$id"], DRAFT202012.create_resource(OUTPUT))
GATE_VIEW = f"{CONTRACTS}flow/flow.schema.json#/$defs/GateView"
NO_PAYLOAD = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload"
FAIL = Verdict.fail
OK = EnvelopeStatus.ok


def context(surface: Surface = Surface.mcp) -> CallContext:
    return CallContext(
        project_root=Path("/p/lamp"),
        session_id="s1",
        call_id="c1",
        benchhand_version="0.3.0",
        surface=surface,
    )


def finding(index: int, severity: Severity = Severity.error, message: str | None = None) -> Finding:
    return Finding.model_validate(
        {
            "code": "check.interference",
            "severity": severity,
            "path": "design/parts/LMP-0001/part.yaml",
            "subject": f"LMP-{index:04d}",
            "message": message or f"LMP-{index:04d} overlaps LMP-9999 by {index} mm",
        }
    )


def output_violations(envelope: Envelope) -> list[Any]:
    """The violations of ``envelope`` against the output schema of record.validate, a check-type tool."""
    return violations(OUTPUT["$id"], envelope.to_wire(), registry=OUTPUT_REGISTRY)


def size(envelope: Envelope) -> int:
    return len(serialise_whole(envelope))


def failing_check(errors: int = 300, warnings: int = 5, infos: int = 2) -> Envelope:
    """A check that failed: ``errors`` errors, then warnings and information findings, in the producer's order
    (warnings first), which the builder puts in order."""
    findings = [finding(i, Severity.warning) for i in range(warnings)]
    findings += [finding(i, Severity.info) for i in range(infos)]
    findings += [finding(i) for i in range(errors)]
    return build(ResultParts(status=OK, check=[FAIL], findings=findings))


def stamped(envelope: Envelope, payload_schema_id: str) -> Envelope:
    """``envelope`` with the provenance stamp that names ``payload_schema_id`` as its payload contract."""
    stamp = {
        "tool": "flow.gate",
        "benchhand_version": "0.3.0",
        "contracts": {
            "input": {"id": f"{CONTRACTS}flow/flow.schema.json#/$defs/GateRequest", "version": "0.1.0"},
            "payload": {"id": payload_schema_id, "version": "0.1.0"},
        },
        "arguments_sha256": "3f2a9c1e7b5d40868a1f6e2c9d3b7a5014e8c6f2a9d3b1e7c5f08a2d4b6e9c13",
        "inputs": [],
        "providers": [],
        "cached": False,
    }
    fields: dict[str, Any] = {name: getattr(envelope, name) for name in envelope.model_fields_set}
    fields["provenance"] = stamp
    return Envelope(**fields)


def gate_view(blockers: int, incomplete: int = 0) -> dict[str, Any]:
    """A gate view whose marked lists hold ``blockers`` and ``incomplete`` items; the rest is unmarked."""
    return {
        "gate": "layout_freeze",
        "version": "v3",
        "items": [],
        "migrated_decisions": [],
        "evidence_blockers": [
            {"decision": f"DR-{n:03d}", "evidence_sha256": f"{n:064x}"} for n in range(1, blockers + 1)
        ],
        "incomplete_scope": [{"kind": "part", "id": f"LMP-{n:04d}"} for n in range(incomplete)],
        "listing_sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    }


def long_gate_view(blockers: int = 40, incomplete: int = 0) -> dict[str, Any]:
    """A valid gate view whose gate id, which the contract doesn't bound, makes its unmarked fields 1,500 bytes."""
    return gate_view(blockers, incomplete) | {"gate": "g" * 1_500}


def frame_of(view: dict[str, Any]) -> dict[str, Any]:
    """``view`` with each marked list empty."""
    return view | {name: [] for (name,) in marked_lists(GATE_VIEW)}


def compact_size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def part_size(part: Part) -> int:
    """The bytes of a retrieved part's findings, each with its comma, and its payload."""
    findings = sum(compact_size(_wire(item)) + 1 for item in part.findings)
    return findings + (0 if part.payload is None else compact_size(part.payload))


def _wire(item: Any) -> Any:
    return item.model_dump(mode="json", by_alias=True, exclude_unset=True)


def retrieved(whole: Envelope, budget: int) -> list[Part]:
    """Every part of ``whole`` in ``budget`` bytes, from the start, each call given the last part's cursor."""
    parts = [next_part(whole, 0, budget)]
    while not parts[-1].done:
        last = parts[-1]
        parts.append(
            next_part(
                whole, last.position, budget, payload_shown=last.payload_shown, fields_named=last.fields_named
            )
        )
        assert len(parts) < 100
    return parts


def job_handle() -> JobHandle:
    return JobHandle.model_validate(
        {
            "jobId": "3f9c1a7b02de",
            "kind": "collision/sweep",
            "idempotencyKey": None,
            "inputsDigest": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
            "status": "running",
            "progress": {"fraction": None, "message": None},
            "resultPath": None,
            "logPath": "/work/lamp/.benchhand/logs/jobs/3f9c1a7b02de.log",
            "exitCode": None,
            "error": None,
            "createdAt": "2026-03-02T09:14:07Z",
            "startedAt": "2026-03-02T09:14:07Z",
            "finishedAt": None,
        }
    )


def payload_of(envelope: Envelope) -> dict[str, Any]:
    assert isinstance(envelope.payload, dict)
    return envelope.payload


def saved(store: ResultStore, handle: str | None) -> Envelope:
    found = store.lookup(context(), str(handle))
    assert isinstance(found, PartFound)
    return found.whole


# --- when to cut (FR-037) -----------------------------------------------------------------------------------


def test_just_under_budget_not_cut() -> None:
    whole = failing_check(errors=20)
    store = ResultStore()

    result = bound(whole, context(), size(whole), store=store)

    assert result.fit is Fit.whole
    assert result.envelope.truncated is None
    assert result.handle is None
    assert store.session_results(context()) == 0
    assert result.envelope.findings == whole.findings


def test_between_budget_and_bound_cut() -> None:
    whole = failing_check(errors=60)
    assert size(whole) < RESULT_BOUND_BYTES
    store = ResultStore()

    result = bound(whole, context(), size(whole) - 1, store=store)

    assert result.fit is Fit.cut
    assert result.envelope.truncated is not None
    assert result.handle == result.envelope.truncated.handle
    assert size(result.envelope) <= size(whole) - 1
    assert len(result.envelope.findings) < len(whole.findings)
    assert saved(store, result.handle) == whole


def test_failing_check_cut() -> None:
    whole = failing_check(errors=300, warnings=5, infos=2)
    store = ResultStore()
    budget = 6_000

    result = bound(whole, context(), budget, store=store)

    cut = result.envelope
    assert result.fit is Fit.cut
    assert (cut.status, cut.verdict) == (OK, FAIL)
    assert cut.findings[0].subject == "LMP-0000"
    assert cut.findings[0].severity is Severity.error
    assert len(cut.findings) == 32
    assert cut.truncated is not None
    assert cut.truncated.left_out.findings.model_dump() == {"error": 268, "warning": 5, "info": 2}
    assert cut.truncated.left_out.payload_bytes == 0
    assert cut.guidance is not None
    assert "This part shows 32 of 307 findings and leaves out 268 errors." in cut.guidance
    retrieve = cut.next_actions[-1]
    assert (retrieve.tool, retrieve.arguments, retrieve.needs_user) == (
        "result.retrieve",
        {"handle": result.handle},
        False,
    )
    assert size(cut) <= budget
    assert output_violations(cut) == []
    assert saved(store, result.handle) == whole


def test_the_cut_leaves_what_it_keeps_whole() -> None:
    parts = ResultParts(
        status=EnvelopeStatus.pending,
        job=job_handle(),
        findings=[finding(i) for i in range(200)],
        reason=None,
        next_actions=[
            EnvelopeNextAction(tool="flow.guide", reason="read the guide", needs_user=True),
        ],
    )
    whole = build(parts)

    cut = bound(whole, context(), 5_000, store=ResultStore()).envelope

    assert cut.job == whole.job
    assert (cut.warm, cut.warm_reason) == (whole.warm, whole.warm_reason)
    assert cut.next_actions[:-1] == whole.next_actions
    assert cut.guidance is not None
    assert cut.guidance.startswith(whole.guidance or "")


def test_cli_surface_never_cut() -> None:
    whole = failing_check(errors=300)
    store = ResultStore()

    for surface in (Surface.cli, Surface.debug):
        result = bound(whole, context(surface), 1_000, store=store)
        assert result.fit is Fit.whole
        assert result.envelope is whole
        assert result.handle is None
    assert store.session_results(context()) == 0


# --- the terminal cases (FR-041, FR-049, FR-053) ------------------------------------------------------------


def test_kept_parts_over_budget_reports_fallback() -> None:
    actions = [
        EnvelopeNextAction(tool="flow.guide", reason=f"step {n}: " + "r" * 200, needs_user=False)
        for n in range(30)
    ]
    whole = build(
        ResultParts(status=OK, check=[FAIL], findings=[finding(i) for i in range(5)], next_actions=actions)
    )
    store = ResultStore()

    result = bound(whole, context(), 3_000, store=store)

    assert result.fit is Fit.does_not_fit
    assert (result.envelope.status, result.envelope.verdict) == (OK, FAIL)
    assert result.handle is not None
    assert result.truncated is not None
    assert result.truncated.handle == result.handle
    assert result.truncated.left_out.findings.model_dump() == {"error": 5, "warning": 0, "info": 0}
    assert saved(store, result.handle) == whole


def test_unmarked_payload_over_budget_reports_fallback() -> None:
    view = long_gate_view()
    whole = stamped(build(ResultParts(status=OK, findings=[finding(0)], payload=view)), GATE_VIEW)

    result = bound(whole, context(), 2_000, store=ResultStore())

    assert result.fit is Fit.does_not_fit
    assert result.truncated is not None
    assert result.truncated.left_out.payload_bytes == compact_size(view)
    assert result.truncated.left_out.findings.model_dump() == {"error": 1, "warning": 0, "info": 0}


def first_finding_too_large_result(status: EnvelopeStatus) -> Envelope:
    big = finding(0, message="m" * 3_000)
    rest = [finding(n, Severity.warning) for n in range(1, 4)]
    if status is EnvelopeStatus.refused:
        action = EnvelopeNextAction(tool="flow.guide", reason="read the guide", needs_user=False)
        return build(
            ResultParts(status=status, reason="not yet", next_actions=[action], findings=[big, *rest])
        )
    if status is EnvelopeStatus.pending:
        return build(ResultParts(status=status, job=job_handle(), findings=[big, *rest]))
    return build(ResultParts(status=status, findings=[big, *rest]))


@pytest.mark.parametrize("status", [OK, EnvelopeStatus.refused, EnvelopeStatus.pending])
def test_first_finding_too_large(status: EnvelopeStatus) -> None:
    whole = first_finding_too_large_result(status)
    store = ResultStore()

    result = bound(whole, context(), 2_600, store=store)

    shown = result.envelope
    assert result.fit is Fit.cut
    assert shown.status is status
    assert shown.findings == []
    assert shown.guidance is not None
    assert 'The first finding blocks: check.interference on "LMP-0000"' in shown.guidance
    assert "This part shows 0 of 4 findings and leaves out 1 error." in shown.guidance
    assert shown.truncated is not None
    assert shown.truncated.left_out.findings.model_dump() == {"error": 1, "warning": 3, "info": 0}
    second = next_part(saved(store, result.handle), result.position, RESULT_BOUND_BYTES - 1_000)
    assert second.findings[0] == whole.findings[0]
    assert len(second.findings) == 4
    assert second.done
    assert size(shown) <= RESULT_BOUND_BYTES


def test_an_error_result_cut_to_exactly_its_one_error_part() -> None:
    """Review r1 P1: the budget equal to the size of a valid cut with one of two errors gets that cut, not the
    fallback: the part is sized as it is, not by the largest numbers its guidance and left-out counts could hold."""
    whole = build(
        ResultParts(
            status=EnvelopeStatus.error,
            findings=[finding(0, message="a" * 1_000), finding(1, message="b" * 1_000)],
        )
    )
    one_error = bound(whole, context(), size(whole) - 1, store=ResultStore()).envelope
    assert [item.subject for item in one_error.findings] == ["LMP-0000"]

    result = bound(whole, context(), size(one_error), store=ResultStore())

    assert result.fit is Fit.cut
    assert [item.subject for item in result.envelope.findings] == ["LMP-0000"]
    assert size(result.envelope) == size(one_error)
    assert result.truncated is not None
    assert result.truncated.left_out.findings.model_dump() == {"error": 1, "warning": 0, "info": 0}
    assert output_violations(result.envelope) == []


def test_error_first_finding_too_large_reports_fallback() -> None:
    big = finding(0, message="m" * 3_000)
    whole = build(ResultParts(status=EnvelopeStatus.error, findings=[big, finding(1)]))
    store = ResultStore()

    result = bound(whole, context(), 2_600, store=store)

    assert result.fit is Fit.does_not_fit
    assert result.envelope.status is EnvelopeStatus.error
    assert result.truncated is not None
    assert result.truncated.left_out.findings.model_dump() == {"error": 2, "warning": 0, "info": 0}
    assert saved(store, result.handle) == whole


def test_item_unshowable_advances() -> None:
    huge = finding(1, message="h" * 5_000)
    whole = build(ResultParts(status=OK, findings=[finding(0), huge, finding(2)]))

    first = next_part(whole, 0, 1_000)
    second = next_part(whole, first.position, 1_000)

    assert [item.subject for item in first.findings] == ["LMP-0000"]
    assert not first.lossy
    assert first.position == 1
    standin = second.findings[0]
    assert (standin.code, standin.subject, standin.severity, standin.synthetic) == (
        PART_UNSHOWABLE,
        "/findings/1",
        Severity.error,
        True,
    )
    assert "is 5123 bytes in RFC 8785 form" in standin.message
    assert "command line prints it whole" in standin.message
    assert second.lossy
    assert second.position == 3
    assert [item.subject for item in second.findings[1:]] == ["LMP-0002"]
    assert second.done


def test_oversized_unmarked_payload_unshowable() -> None:
    view = long_gate_view()
    whole = stamped(build(ResultParts(status=OK, payload=view)), GATE_VIEW)

    part = next_part(whole, 0, 1_000)

    assert part.payload is None
    assert part.lossy
    assert not part.done
    assert [item.subject for item in part.findings] == ["/payload/gate", "/payload/version"]
    assert {(item.code, item.severity, item.synthetic) for item in part.findings} == {
        (PART_UNSHOWABLE, Severity.error, True)
    }
    assert "is 1502 bytes in RFC 8785 form" in part.findings[0].message
    assert f"repeats beside it are {compact_size(frame_of(view))} bytes" in part.findings[0].message
    assert (part.position, part.payload_shown, part.fields_named) == (0, False, 2)
    assert part_size(part) == 707
    assert part_size(part) <= 1_000


def test_an_oversized_frame_names_every_field_and_item_it_leaves_out() -> None:
    """Review r1 P1 (FR-039, FR-049): when the unmarked fields don't fit an empty part, each unmarked field and
    each marked list item, the evidence blockers among them, is named by a stand-in, each part within its budget,
    and no part advances past one it neither shows nor names."""
    view = long_gate_view(blockers=2, incomplete=1)
    whole = stamped(build(ResultParts(status=OK, payload=view)), GATE_VIEW)

    parts = retrieved(whole, 1_000)

    named = [item.subject for part in parts for item in part.findings]
    assert named == [
        "/payload/gate",
        "/payload/version",
        "/payload/listing_sha256",
        "/payload/evidence_blockers/0",
        "/payload/evidence_blockers/1",
        "/payload/incomplete_scope/0",
    ]
    assert all(part.payload is None and part.lossy for part in parts)
    assert all(part_size(part) <= 1_000 for part in parts)
    assert [part.done for part in parts] == [False, False, True]


def test_a_part_drops_the_frame_when_it_and_a_standin_break_the_budget() -> None:
    """Review r1 P1: the frame fills the budget and one marked item remains. The part shows the item's stand-in
    without the frame, within the budget, and the next part shows the frame."""
    view = long_gate_view(blockers=1)
    whole = stamped(build(ResultParts(status=OK, payload=view)), GATE_VIEW)
    budget = compact_size(frame_of(view))

    part = next_part(whole, 0, budget)

    assert part.payload is None
    assert [item.subject for item in part.findings] == ["/payload/evidence_blockers/0"]
    assert part.lossy
    assert part_size(part) <= budget
    assert (part.position, part.payload_shown, part.done) == (1, False, False)
    rest = next_part(whole, part.position, budget, payload_shown=part.payload_shown)
    assert rest.payload == frame_of(view)
    assert rest.findings == ()
    assert rest.done


def test_a_part_that_drops_the_frame_does_not_skip_the_next_item() -> None:
    """Review delta1 P1: the frame fills the budget, so the first blocker's stand-in drops it from the part. The
    second blocker must not advance the cursor while the frame is absent: the next part resumes there."""
    view = long_gate_view(blockers=2)
    whole = stamped(build(ResultParts(status=OK, payload=view)), GATE_VIEW)
    budget = compact_size(frame_of(view))

    parts = retrieved(whole, budget)

    returned = [item for part in parts if part.payload for item in part.payload["evidence_blockers"]]
    named = [item.subject for part in parts for item in part.findings]
    for n, blocker in enumerate(view["evidence_blockers"]):
        assert blocker in returned or f"/payload/evidence_blockers/{n}" in named
    assert len(returned) + len(named) == 2
    assert all(part_size(part) <= budget for part in parts)
    assert parts[-1].done


def test_oversized_list_item_beside_a_frame_that_fits_keeps_both() -> None:
    view = gate_view(2)
    view["evidence_blockers"][0]["decision"] = "DR-" + "9" * 3_000
    whole = stamped(build(ResultParts(status=OK, payload=view)), GATE_VIEW)

    part = next_part(whole, 0, 1_500)

    assert part.payload == frame_of(view) | {"evidence_blockers": [view["evidence_blockers"][1]]}
    assert [item.subject for item in part.findings] == ["/payload/evidence_blockers/0"]
    assert part_size(part) <= 1_500
    assert part.done


def test_oversized_list_item_unshowable() -> None:
    view = gate_view(3)
    view["incomplete_scope"] = [{"kind": "part", "id": "A" * 3_000}, {"kind": "part", "id": "B"}]
    whole = stamped(build(ResultParts(status=OK, payload=view)), GATE_VIEW)

    part = next_part(whole, 0, 1_500, payload_shown=True)
    # the three blockers come first: positions 0 to 2 of the flat order are the first marked list
    assert part.position == 3
    follow = next_part(whole, part.position, 1_500, payload_shown=True)

    assert follow.findings[0].subject == "/payload/incomplete_scope/0"
    assert follow.lossy
    assert follow.payload["incomplete_scope"] == [{"kind": "part", "id": "B"}]
    assert follow.done


# --- marked lists (FR-037, research R11) --------------------------------------------------------------------


def test_marked_lists_follow_the_contract_marks() -> None:
    assert marked_lists(GATE_VIEW) == (
        ("items",),
        ("migrated_decisions",),
        ("evidence_blockers",),
        ("incomplete_scope",),
    )
    assert marked_lists(NO_PAYLOAD) == ()
    assert marked_lists(f"{CONTRACTS}nothing/here.schema.json") == ()
    assert marked_lists(None) == ()


def test_marked_lists_are_cut_after_the_findings_and_unmarked_fields_stay_whole() -> None:
    view = gate_view(blockers=200, incomplete=4)
    whole = stamped(
        build(ResultParts(status=OK, findings=[finding(0, Severity.warning)], payload=view)), GATE_VIEW
    )
    store = ResultStore()

    result = bound(whole, context(), 6_000, store=store)

    cut = result.envelope
    assert result.fit is Fit.cut
    assert [item.subject for item in cut.findings] == ["LMP-0000"]
    payload = payload_of(cut)
    assert (payload["gate"], payload["version"], payload["listing_sha256"]) == (
        view["gate"],
        view["version"],
        view["listing_sha256"],
    )
    assert payload["evidence_blockers"] == view["evidence_blockers"][: len(payload["evidence_blockers"])]
    assert len(payload["evidence_blockers"]) == 40
    assert payload["incomplete_scope"] == []
    assert violations(GATE_VIEW, payload) == []
    assert cut.truncated is not None
    assert cut.truncated.left_out.payload_bytes == 17_247
    assert size(cut) <= 6_000
    assert saved(store, result.handle).payload == view


def test_parts_cover_the_whole_in_order() -> None:
    view = gate_view(blockers=120, incomplete=30)
    findings = [finding(n, Severity.warning) for n in range(40)]
    whole = stamped(build(ResultParts(status=OK, findings=findings, payload=view)), GATE_VIEW)
    result = bound(whole, context(), 5_000, store=ResultStore())
    shown = result.envelope

    findings_seen = list(shown.findings)
    blockers = list(payload_of(shown)["evidence_blockers"])
    incomplete = list(payload_of(shown)["incomplete_scope"])
    position, parts = result.position, 0
    while True:
        part = next_part(whole, position, 3_000, payload_shown=True)
        parts += 1
        findings_seen += part.findings
        if part.payload is not None:
            assert violations(GATE_VIEW, part.payload) == []
            blockers += part.payload["evidence_blockers"]
            incomplete += part.payload["incomplete_scope"]
        assert part.position > position or part.done
        position = part.position
        if part.done:
            break

    assert parts > 1
    assert findings_seen == list(whole.findings)
    assert blockers == view["evidence_blockers"]
    assert incomplete == view["incomplete_scope"]


# --- guidance follows the findings present (FR-036) ---------------------------------------------------------


def added_after_build(whole: Envelope, extra: Finding) -> Envelope:
    """``whole`` with a finding a chain step added after the build, appended unordered and the guidance stale."""
    return whole.model_copy(update={"findings": [*whole.findings, extra]})


def test_guidance_follows_present_findings() -> None:
    late = finding(77, message="late blocker")
    quiet = build(ResultParts(status=OK, findings=[finding(1, Severity.info)]))
    busy = failing_check(errors=0, warnings=2, infos=150)

    under = bound(added_after_build(quiet, late), context(), 100_000, store=ResultStore())
    cut = bound(added_after_build(busy, late), context(), 5_000, store=ResultStore())

    assert under.fit is Fit.whole
    assert [item.severity for item in under.envelope.findings] == [Severity.error, Severity.info]
    assert under.envelope.guidance is not None
    assert under.envelope.guidance.startswith('The first finding blocks: check.interference on "LMP-0077"')
    assert cut.fit is Fit.cut
    assert cut.envelope.findings[0].message == "late blocker"
    assert cut.envelope.guidance is not None
    assert cut.envelope.guidance.startswith('The first finding blocks: check.interference on "LMP-0077"')
    assert "This part shows" in cut.envelope.guidance


def test_bound_checks_an_unchecked_settled_copy_whole() -> None:
    """Review r1 P1: a settled envelope copied with ``reason=""`` skipped the contract check. ``bound`` doesn't
    send it whole or cut it: the builder refuses it, as for any envelope that breaks the contract."""
    whole = failing_check(errors=60)
    copy = whole.model_copy(update={"reason": ""})

    for budget in (size(whole) + 100, 4_000):
        with pytest.raises(ValueError, match="reason"):
            bound(copy, context(), budget, store=ResultStore())


# --- the oracle: reference/skills/cad-record/tests/test_emit.py ---------------------------------------------


def test_short_form_names_verdict_first_blockers_rest_and_where_the_whole_is() -> None:
    """test_emit.py:97: the short form names the verdict, the first blockers, a count of the rest and where the
    full result is."""
    whole = failing_check(errors=8, warnings=0, infos=0)
    store = ResultStore()

    result = bound(whole, context(), 1_600, store=store)

    cut = result.envelope
    assert (cut.verdict, [item.subject for item in cut.findings]) == (
        FAIL,
        [f"LMP-{n:04d}" for n in range(5)],
    )
    assert cut.guidance is not None
    assert "This part shows 5 of 8 findings and leaves out 3 errors." in cut.guidance
    assert cut.next_actions[-1].arguments == {"handle": result.handle}
    assert saved(store, result.handle) == whole


def test_a_result_no_longer_than_its_short_form_is_sent_whole() -> None:
    """test_emit.py:113: a result that fits in its short form prints whole."""
    whole = build(ResultParts(status=OK, check=[Verdict.pass_], payload={"label": "v1"}))

    result = bound(whole, context(), 5_000, store=ResultStore())

    assert result.fit is Fit.whole
    assert result.envelope.payload == {"label": "v1"}
    assert result.envelope.truncated is None


def test_the_saved_whole_equals_what_the_command_line_prints() -> None:
    """test_emit.py:120: the full file holds exactly what plain mode prints."""
    whole = failing_check(errors=100)
    store = ResultStore()
    printed = bound(whole, context(Surface.cli), 1_000, store=store).envelope

    result = bound(whole, context(), 4_000, store=store)

    assert serialise_whole(saved(store, result.handle)) == serialise_whole(printed)


def test_a_check_that_abstained_still_says_so_when_cut() -> None:
    """test_emit.py:104: the short form names the checks that abstained."""
    abstained = LeftOut(
        subject="checks", items=["declared_dimensions", "glb_step_agreement"], reason="no provider ran them"
    )
    findings = [finding(n, Severity.info) for n in range(150)]
    whole = build(ResultParts(status=OK, check=[Verdict.pass_], findings=findings, left_out=abstained))

    result = bound(whole, context(), 4_000, store=ResultStore())

    cut = result.envelope
    assert cut.verdict is Verdict.not_assessed
    assert cut.findings[0].code == "envelope.items_left_out"
    assert "declared_dimensions, glb_step_agreement" in cut.findings[0].message
    assert cut.guidance is not None
    assert 'The first warning: envelope.items_left_out on "checks"' in cut.guidance


# --- performance --------------------------------------------------------------------------------------------


def test_cut_serialises_only_what_it_shows_however_many_findings_there_are(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_cut_time: the cut is linear in the findings (spec 008 plan: 10,000 findings under 20 ms). A wall-clock
    bound measures the host's load as much as the cut, so this counts the work: the findings the cut serialises, to
    size the prefix it keeps. That count follows the findings shown, so doubling the findings adds none."""
    serialised: list[Any] = []
    real_size = bounded._json_size

    def counted(value: Any) -> int:
        serialised.append(value)
        return real_size(value)

    monkeypatch.setattr(bounded, "_json_size", counted)
    counts: dict[int, int] = {}
    for total in (10_000, 20_000):
        findings = [
            Finding.model_validate(
                {
                    "code": "check.overlap",
                    "severity": Severity.error,
                    "path": "design/p.yaml",
                    "message": f"m{n}",
                }
            )
            for n in range(total)
        ]
        whole = build(ResultParts(status=OK, check=[FAIL], findings=findings))
        serialised.clear()

        outcome = bound(whole, context(), 18_000, store=ResultStore())

        assert outcome.fit is Fit.cut
        assert len(outcome.envelope.findings) == 206
        counts[total] = len(serialised)

    assert counts[10_000] == counts[20_000]
    assert counts[10_000] < 1_000
