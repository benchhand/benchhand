# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bound on the envelope that leaves the chain (spec 011 FR-028, FR-063; spec 008 FR-037, FR-045; bead
bhn-ozek, review round 1): outbound validation's repairs after the cut, the ``after_cut`` mark on what it writes, a
result saved with no stamp, and the run's own ``envelope.result_bound_bytes``.

Each case runs the real chain with the real validation and provenance steps, the real cut and a real
``ResultStore``. A payload that breaks its contract uses the bundled ``rules.compile`` output schema, whose every
bundle is checked, so outbound validation gives one ``result_invalid`` error per broken bundle."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.common.finding_schema import Finding as GeneratedFinding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.envelope import ResultParts, build
from benchhand_core.envelope.bounded import RESULT_BOUND_BYTES, bound
from benchhand_core.envelope.retrieve import retrieve
from benchhand_core.envelope.store import MARKER_BYTES, PartFound, ResultStore, serialise_whole
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    ContractValidation,
    Envelope,
    ProvenanceStep,
    ToolSchemas,
    bounding,
    findings,
)
from benchhand_core.middleware.chain import ChainSteps
from benchhand_core.middleware.fallback import over_bound_finding
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES
from benchhand_core.record.finding import Finding, Severity
from pydantic_core import to_json
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from .conftest import NO_ARGUMENTS_ID, tool_descriptor
from .test_cut_seam import (
    MINIMUM_BOUND,
    TOOL,
    Adds,
    assert_sound,
    call,
    chain_of,
    context,
    failing_check,
    fallback_bytes,
    finding,
    heavy_actions,
    joined,
    later_steps,
    over_the_kept_parts,
    real_steps,
    retrieved_parts,
    saved_whole,
    schemas,
    sent_handle,
    size,
    wire,
    worst_truncation,
)

COMPILE_OUTPUT = json.loads(
    files("benchhand_contracts")
    .joinpath("tools/rules.compile.output.schema.json")
    .read_text(encoding="utf-8")
)
"""The bundled output schema of ``rules.compile``: its payload's every bundle is checked against the contract."""
COMPILE_REGISTRY = Registry().with_resource(
    COMPILE_OUTPUT["$id"], DRAFT202012.create_resource(COMPILE_OUTPUT)
)
LATE_CODE = "policy.late_note"  # a later step's own code, unlike the saved findings' `check.interference`
_UNSAVED = re.compile(r"The steps after the cut added (\d+) errors?, (\d+) warnings? and (\d+) information")


def compile_schemas() -> ToolSchemas:
    return ToolSchemas(
        input=ContractReference.model_validate({"id": NO_ARGUMENTS_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate(COMPILE_OUTPUT["x-payload"]),
        input_schema=schema_at(NO_ARGUMENTS_ID),
        output_schema=COMPILE_OUTPUT,
    )


def compile_steps(*, with_later: bool = True) -> ChainSteps:
    """The chain's steps over the ``rules.compile`` output contract: the real validation and provenance, and, with
    ``with_later``, the steps after the cut that add their largest findings (``later_steps``)."""
    registry = {TOOL: compile_schemas()}
    base = later_steps(with_validation=False) if with_later else real_steps()
    return base._replace(validation=ContractValidation(registry), provenance=ProvenanceStep(registry))


def compile_violations(envelope: Envelope) -> list[Any]:
    return violations(COMPILE_OUTPUT["$id"], envelope.to_wire(), registry=COMPILE_REGISTRY)


def bundle(index: int, *, broken: bool) -> dict[str, Any]:
    """One compiled bundle; a broken one has a digest its contract refuses, at its own place in the payload."""
    return {
        "file": f"lists/list{index:04d}.cel.toml",
        "reason": "requested",
        "bundle": f"rules/lists/list{index:04d}.celbundle.json",
        "sha256": "not-a-digest" if broken else "0" * 64,
    }


def compile_result(bundles: int, *, broken: int, found: Sequence[Finding] = ()) -> Envelope:
    """A ``rules.compile`` result with ``bundles`` bundles, of which the first ``broken`` break the contract."""
    payload = {"bundles": [bundle(n, broken=n < broken) for n in range(bundles)]}
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload, findings=list(found)))


def returning(result: Envelope) -> Any:
    return lambda state: result.model_copy(deep=True)


def invalid_findings(envelope: Envelope) -> list[GeneratedFinding]:
    return [item for item in envelope.findings if item.code == findings.VALIDATION_RESULT_INVALID]


def unsaved(envelope: Envelope) -> tuple[int, int, int]:
    """The later errors, warnings and information findings the fallback's over-bound finding counts as neither
    shown nor saved."""
    over = [item for item in envelope.findings if item.code == findings.RESULT_OVER_BOUND]
    assert len(over) == 1
    match = _UNSAVED.search(over[0].message)
    return (0, 0, 0) if match is None else (int(match[1]), int(match[2]), int(match[3]))


# --- P0: the final envelope stays within the bound ------------------------------------------------------------


def malformed_oversized() -> Envelope:
    """A failing check of 300 valid findings and one that breaks the finding contract, which the cut can't read, so
    it leaves the result whole for outbound validation, which repairs it into an error still far over the bound."""
    whole = failing_check()
    broken = Finding.model_construct(
        code="Not A Code", severity=Severity.error, subject="LMP-0000", message="a broken finding"
    )
    return whole.model_copy(update={"findings": [*whole.findings, broken]})


def test_a_malformed_oversized_result_is_repaired_then_cut_to_the_bound_with_every_finding_saved(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    body = malformed_oversized()

    sent = call(chain_of(returning(body), later_steps(with_validation=False), store), ctx)

    assert_sound(sent)
    assert sent.status is EnvelopeStatus.error
    assert sent.truncated is not None
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert [item.code for item in invalid_findings(saved)] == [findings.VALIDATION_RESULT_INVALID]
    assert sum(item.code == "check.interference" for item in saved.findings) == 307
    assert [item for item in saved.findings if item.after_cut] == []
    assert joined(sent, retrieved_parts(store, ctx, sent_handle(sent))) == [wire(i) for i in saved.findings]


def test_a_validation_error_per_broken_item_past_the_reserve_is_cut_again_and_every_error_is_saved(
    tmp_path: Path,
) -> None:
    """The payload fits the budget, so nothing is cut; then outbound validation adds 80 errors, far past the
    reserve. The repaired result is saved whole with them and cut, so each error is shown or retrieved."""
    ctx, store = context(project=tmp_path), ResultStore()
    body = compile_result(80, broken=80)
    assert size(body) < RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES

    sent = call(chain_of(returning(body), compile_steps(), store), ctx)

    assert compile_violations(sent) == []
    assert size(sent) <= RESULT_BOUND_BYTES
    assert sent.status is EnvelopeStatus.error
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert len(invalid_findings(saved)) == 80
    assert len({item.message for item in invalid_findings(saved)}) == 80
    assert joined(sent, retrieved_parts(store, ctx, sent_handle(sent))) == [wire(i) for i in saved.findings]


def test_validation_errors_on_a_whole_the_cut_saves_are_saved_with_it_and_each_is_shown_or_retrieved(
    tmp_path: Path,
) -> None:
    """Review round 3: the result is over the budget, and its 70 broken bundles give 70 errors, more than the reserve
    holds. The whole is validated before the cut saves it, so the saved whole holds the 70 errors before the 300
    findings, none marked ``after_cut``, and the handle returns each one the part didn't show."""
    ctx, store = context(project=tmp_path), ResultStore()
    found = [finding(n) for n in range(300)]
    body = compile_result(70, broken=70, found=found)

    sent = call(chain_of(returning(body), compile_steps(), store), ctx)

    assert compile_violations(sent) == []
    assert size(sent) <= RESULT_BOUND_BYTES
    assert sent.status is EnvelopeStatus.error
    assert [item for item in invalid_findings(sent) if item.after_cut] == []
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert len(invalid_findings(saved)) == 70
    assert saved.findings[:70] == invalid_findings(saved)
    assert len(saved.findings) == 370
    assert [item for item in saved.findings if item.after_cut] == []
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    shown = [item for part in [sent, *parts] for item in invalid_findings(part) if not item.after_cut]
    assert len(shown) == 70
    assert joined(sent, parts) == [wire(i) for i in saved.findings]


def holds_a_bundle(envelope: Envelope) -> bool:
    """Whether any part of ``envelope``, its payload or a finding, holds a compiled bundle's path."""
    return ".celbundle.json" in to_json(envelope.to_wire()).decode()


def test_the_bundles_validation_withholds_on_a_refit_are_in_no_retrieved_part_and_no_saved_whole(
    tmp_path: Path,
) -> None:
    """Review rounds 2 and 3: the 70 broken bundles are withheld from the whole before the cut saves it. The saved
    whole holds the findings, with validation's 70 errors, and none of the bundles, so no retrieved part returns one,
    and the whole says it is an error."""
    ctx, store = context(project=tmp_path), ResultStore()
    body = compile_result(70, broken=70, found=[finding(n) for n in range(300)])
    assert holds_a_bundle(body)

    sent = call(chain_of(returning(body), compile_steps(), store), ctx)

    assert sent.payload is None
    assert not holds_a_bundle(sent)
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert len(saved.findings) == 370
    assert len(invalid_findings(saved)) == 70
    assert saved.payload is None
    assert saved.status is EnvelopeStatus.error
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    assert parts
    assert [part for part in parts if holds_a_bundle(part)] == []
    assert all(part.payload is not None and "payload" not in part.payload for part in parts)
    assert {part.payload["whole_status"] for part in parts if part.payload is not None} == {"error"}
    assert joined(sent, parts) == [wire(i) for i in saved.findings]


def test_the_bundles_validation_withholds_from_a_cut_part_that_fits_leave_the_saved_whole(
    tmp_path: Path,
) -> None:
    """The same rule with no refit: the part is cut, validation withholds its two broken bundles and the result
    still fits. The saved whole loses the payload, and the part's truncation counts no payload bytes."""
    ctx, store = context(project=tmp_path), ResultStore()
    body = compile_result(3, broken=2, found=[finding(n) for n in range(300)])

    sent = call(chain_of(returning(body), compile_steps(with_later=False), store), ctx)

    assert sent.truncated is not None
    assert sent.truncated.left_out.payload_bytes == 0
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert saved.payload is None
    assert saved.status is EnvelopeStatus.error
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    assert [part for part in parts if holds_a_bundle(part)] == []
    assert joined(sent, parts) == [wire(i) for i in saved.findings]


def test_a_bad_bundle_the_initial_fallback_omits_is_never_retrieved_and_its_finding_is(
    tmp_path: Path,
) -> None:
    """Review round 3: the next actions the cut keeps whole are over the budget, so the call is sent as the fallback,
    which shows no payload, and outbound validation after the cut sees no broken bundle. The whole is validated
    before it is saved, so the saved whole holds no payload and the bundle's ``result_invalid`` error, and no
    retrieved part returns the bundle."""
    ctx, store = context(project=tmp_path), ResultStore()
    payload = {"bundles": [bundle(n, broken=n == 1) for n in range(3)]}
    body = build(ResultParts(status=EnvelopeStatus.ok, payload=payload, next_actions=heavy_actions()))
    assert len(compile_violations(body)) == 1

    sent = call(chain_of(returning(body), compile_steps(with_later=False), store), ctx)

    assert sent.payload is None
    assert sent.status is EnvelopeStatus.error
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert saved.payload is None
    assert saved.status is EnvelopeStatus.error
    assert compile_violations(saved) == []
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    assert parts
    assert [part for part in [sent, *parts] if holds_a_bundle(part)] == []
    returned = [item for part in [sent, *parts] for item in invalid_findings(part)]
    assert len(returned) == 1
    assert "at /payload/bundles/1/sha256 " in returned[0].message
    assert joined(sent, parts) == [wire(i) for i in saved.findings]


def test_the_largest_fallback_that_counts_unsaved_findings_still_fits_the_least_bound_with_the_reserve() -> (
    None
):
    """The fallback a refit sends counts the later findings it can't show in its over-bound finding. At the largest
    counts, it and the reserve still fit the least bound the registry allows."""
    worst = worst_truncation().left_out.findings
    plain = len(to_json(wire(over_bound_finding(worst))))
    counting = len(to_json(wire(over_bound_finding(worst, worst))))

    assert fallback_bytes() - plain + counting + CHAIN_RESERVE_BYTES < MINIMUM_BOUND


# --- P1: outbound validation's repairs carry after_cut, unless the saved whole holds them ------------------------


def test_the_errors_a_real_validation_repair_writes_before_the_cut_saves_the_whole_are_saved_and_unmarked(
    tmp_path: Path,
) -> None:
    """Review round 3: a result the cut saves is repaired before it is saved, so the repairs are in the saved whole,
    first, and carry no ``after_cut``; the part shows them first, and the join gives the saved whole."""
    ctx, store = context(project=tmp_path), ResultStore()
    found = [finding(n) for n in range(300)]
    body = compile_result(3, broken=2, found=found)

    sent = call(chain_of(returning(body), compile_steps(with_later=False), store), ctx)

    assert compile_violations(sent) == []
    assert sent.truncated is not None
    repairs = invalid_findings(sent)
    assert len(repairs) == 2
    assert sent.findings[:2] == repairs
    assert [item for item in sent.findings if item.after_cut] == []
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert invalid_findings(saved) == repairs
    assert joined(sent, retrieved_parts(store, ctx, sent_handle(sent))) == [wire(i) for i in saved.findings]


def test_a_repair_of_a_result_that_fits_marks_only_what_validation_wrote(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    body = compile_result(3, broken=1, found=[finding(0, Severity.warning)])

    sent = call(chain_of(returning(body), compile_steps(with_later=False), store), ctx)

    assert sent.truncated is None
    assert [(item.code, item.after_cut) for item in sent.findings] == [
        (findings.VALIDATION_RESULT_INVALID, True),
        ("check.interference", None),
    ]


# --- P1: a result saved without a stamp can be retrieved -------------------------------------------------------


class FailingProvenance:
    """A provenance step whose outbound pass raises, so the result goes on with no stamp."""

    def inbound(self, state: CallState) -> Envelope | None:
        return None

    def outbound(self, state: CallState) -> None:
        raise RuntimeError("the stamp could not be built")

    def commit(self, state: CallState) -> None:
        return None


@pytest.mark.parametrize("kind", ["cut", "fallback"])
def test_an_unstamped_result_after_a_provenance_failure_is_retrievable_by_its_tool_name(
    tmp_path: Path, kind: str
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    body = failing_check() if kind == "cut" else over_the_kept_parts()

    sent = call(chain_of(returning(body), real_steps()._replace(provenance=FailingProvenance()), store), ctx)

    assert_sound(sent)
    assert sent.provenance is None
    part = retrieve(ctx, sent_handle(sent), store=store)
    assert part.status is EnvelopeStatus.ok, part.findings
    assert part.payload is not None
    assert part.payload["tool"] == TOOL
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert saved.provenance is None
    assert findings.PROVENANCE_NOT_STAMPED in [item.code for item in saved.findings]


# --- P2: the run's effective result bound ------------------------------------------------------------------------


def between_the_bounds() -> Envelope:
    """A failing check over the least bound less the reserve and under the default bound less the reserve."""
    for errors in range(60, 120):
        whole = failing_check(errors=errors, warnings=0, infos=0)
        if MINIMUM_BOUND < size(whole) < RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES:
            return whole
    raise AssertionError("no failing check lies between the bounds")


def test_a_configured_lower_result_bound_is_the_bound_the_chain_cuts_to(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    whole = between_the_bounds()
    tool = {TOOL: BoundTool(tool_descriptor(TOOL), returning(whole))}
    lower = Chain(tool, ChainSlots(store=store, result_bound=MINIMUM_BOUND), schemas={TOOL: schemas()})
    default = Chain(tool, ChainSlots(store=ResultStore()), schemas={TOOL: schemas()})

    sent = call(lower, ctx)

    assert sent.truncated is not None
    assert size(sent) <= MINIMUM_BOUND - CHAIN_RESERVE_BYTES
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert joined(sent, retrieved_parts(store, ctx, sent_handle(sent))) == [wire(i) for i in saved.findings]
    assert call(default, ctx).truncated is None


def test_later_warnings_past_the_reserve_under_a_lower_bound_are_each_shown_or_counted(
    tmp_path: Path,
) -> None:
    """Under the least bound, a step after the cut adds 100 warnings, more than the reserve holds. The final envelope
    is measured against the run's bound, not the default, and the fallback shows or counts each warning. Its
    over-bound finding names by code both the saved findings and the later ones it doesn't show (hbkqab r1)."""
    ctx, store = context(project=tmp_path), ResultStore()
    added = [
        finding(n, Severity.warning, message=f"later warning {n}").model_copy(update={"code": LATE_CODE})
        for n in range(100)
    ]
    steps = real_steps()._replace(policy=Adds(outbound_adds=added))
    chain = Chain._with_steps(  # noqa: SLF001 (the chain's test-only constructor)
        {TOOL: BoundTool(tool_descriptor(TOOL), returning(failing_check()))},
        steps,
        store,
        result_bound=MINIMUM_BOUND,
    )

    sent = call(chain, ctx)

    assert size(sent) <= MINIMUM_BOUND
    assert (sent.status, sent.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    shown = [item for item in sent.findings if item.after_cut and item.message.startswith("later warning")]
    assert len(shown) + unsaved(sent)[1] == 100
    # bhn-x46xh: the saved errors outrank the later warnings, and the summary names what isn't shown
    errors = [item for item in sent.findings if not item.after_cut and not item.synthetic]
    assert errors and all(item.severity is Severity.error for item in errors)
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert joined(sent, retrieved_parts(store, ctx, sent_handle(sent))) == [wire(i) for i in saved.findings]
    [over] = [item for item in sent.findings if item.code == findings.RESULT_OVER_BOUND]
    # PR #1818 r1: an error is never given up for the summary by code, which doesn't fit beside them here; the
    # over-bound finding still counts what is left out, by severity
    assert " By code: " not in over.message, over.message
    assert f"holds {300 - len(errors)} errors, 5 warnings and 2 information findings" in over.message


# --- outbound validation withholds what a step after the cut broke, from the saved whole too -----------------------


class Corrupts:
    """A policy step that breaks the first bundle of the payload of the part the cut sent, after the cut saved the
    whole: the result met its contract when it was cut, and the part no longer does."""

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        part = call.envelope
        assert part is not None and part.payload is not None
        bundles = [dict(item) for item in part.payload["bundles"]]
        bundles[0]["sha256"] = "not-a-digest"
        call.envelope = part.model_copy(update={"payload": {"bundles": bundles}})

    def commit(self, call: CallState) -> None:
        return None


def corrupted_steps() -> ChainSteps:
    return compile_steps(with_later=False)._replace(policy=Corrupts())


def test_a_part_a_step_after_the_cut_broke_is_withheld_from_the_saved_whole_which_keeps_its_handle(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    body = compile_result(3, broken=0, found=[finding(n, Severity.warning) for n in range(300)])
    assert compile_violations(body) == []

    sent = call(chain_of(returning(body), corrupted_steps(), store), ctx)

    assert sent.payload is None
    assert sent.status is EnvelopeStatus.error
    assert sent.truncated is not None and sent.truncated.left_out.payload_bytes == 0
    saved = saved_whole(store, ctx, sent_handle(sent))  # the handle the cut gave still answers
    assert (saved.payload, saved.status) == (None, EnvelopeStatus.error)
    assert len(saved.findings) == 300
    assert store.session_results(ctx) == 1
    assert store.session_bytes(ctx) == len(serialise_whole(saved))
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    assert [part for part in parts if holds_a_bundle(part)] == []
    assert {part.payload["whole_status"] for part in parts if part.payload is not None} == {"error"}
    assert joined(sent, parts) == [wire(item) for item in saved.findings]


def refusing_the_withheld(whole: Envelope) -> bytes:
    """A store's serialiser that keeps a whole with a payload and fails on the one without."""
    if whole.payload is None:
        raise OSError("the disk is full")
    return serialise_whole(whole)


def test_a_withheld_whole_the_store_can_t_keep_leaves_a_marker_and_the_part_keeps_its_handle(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore(serialise=refusing_the_withheld)
    body = compile_result(3, broken=0, found=[finding(n, Severity.warning) for n in range(300)])

    sent = call(chain_of(returning(body), corrupted_steps(), store), ctx)

    assert (sent.payload, sent.status) == (None, EnvelopeStatus.error)
    refusal = retrieve(ctx, sent_handle(sent), store=store)
    assert refusal.status is EnvelopeStatus.refused
    assert [item.code for item in refusal.findings] == ["envelope.handle_not_saved"]
    assert store.session_bytes(ctx) == MARKER_BYTES


def test_a_whole_the_withheld_state_would_break_keeps_its_findings_alone_under_that_state(
    tmp_path: Path,
) -> None:
    """A check's whole carries a verdict, which no ``error`` result may: when outbound validation turns the part into
    an error, the saved whole can't keep both, so it keeps its findings under the error state."""
    ctx, store = context(project=tmp_path), ResultStore()
    whole = failing_check()
    bounded = bound(whole, ctx, RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES, store=store, tool=TOOL)
    part = bounded.envelope
    assert part.truncated is not None and part.verdict is Verdict.fail
    handle = sent_handle(part)
    validated = part.model_copy(
        update={"status": EnvelopeStatus.error, "verdict": None, "payload": None},
        deep=True,
    )
    state = CallState(descriptor=None, context=ctx)
    state.envelope = validated

    bounding.withhold(state, part, store)

    saved = saved_whole(store, ctx, handle)
    assert (saved.status, saved.verdict, saved.payload, saved.next_actions) == (
        EnvelopeStatus.error,
        None,
        None,
        [],
    )
    assert [wire(item) for item in saved.findings] == [wire(item) for item in whole.findings]


class EndsTheSession:
    """An audit step that, after the cut, ends the call's session in the store, so no saved whole answers the cut's
    handle any more, and adds enough findings to take the part over the bound."""

    def __init__(self, store: ResultStore, ctx: CallContext, added: int) -> None:
        self._store, self._ctx, self._added = store, ctx, added

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        self._store.end_session(self._ctx.session_id)
        for n in range(self._added):
            call.add_finding(finding(n, Severity.warning, "w" * 300))

    def commit(self, call: CallState) -> None:
        return None


def test_a_refit_over_a_handle_no_saved_whole_answers_counts_what_the_part_showed_with_what_it_left_out(
    tmp_path: Path,
) -> None:
    """The cut part shows some of the 300 errors, 5 warnings and 2 information findings of the whole and leaves the
    rest out. The saved whole is gone when the later findings push the part over the bound, so the fallback counts
    the part's own: what it left out and what it showed, by severity, which is the whole's counts."""
    ctx, store = context(project=tmp_path), ResultStore()
    steps = real_steps()._replace(audit=EndsTheSession(store, ctx, 60))

    sent = call(chain_of(returning(failing_check()), steps, store), ctx)

    assert_sound(sent)
    assert sent.truncated is not None
    assert sent.truncated.left_out.findings.model_dump() == {"error": 300, "warning": 5, "info": 2}
    assert [item for item in sent.findings if not item.after_cut and not item.synthetic] == []
    assert retrieve(ctx, sent_handle(sent), store=store).status is EnvelopeStatus.refused


def late_warnings() -> list[Finding]:
    """Warnings a step after the cut appends, enough to push a retrieved part over the least bound."""
    return [finding(n, Severity.warning, "w" * 400).model_copy(update={"after_cut": True}) for n in range(60)]


def test_a_refit_of_a_retrieved_part_keeps_the_part_in_place_so_paging_neither_repeats_nor_skips(
    tmp_path: Path,
) -> None:
    """Bead bhn-f19yb: a ``result.retrieve`` reply that a later step pushes over the bound is cut again into the
    fallback over the handle it names. The fallback shows none of the part's findings but the saved leading errors
    that fit, so that handle starts again where the retrieved part started, past those errors, not at the saved
    whole's start: the findings of the parts before it are not served a second time, and the part's own are served
    by the next retrieve. The fallback advertises only its own continuation, and following it, the findings the
    pages show, joined, are the whole's, each once."""
    ctx, store = context(project=tmp_path), ResultStore()
    room = MINIMUM_BOUND - CHAIN_RESERVE_BYTES
    first = bound(failing_check(), ctx, room, store=store, tool=TOOL).envelope
    second = retrieve(ctx, sent_handle(first), store=store, budget=room)
    assert (
        second.truncated is not None
    )  # not the last part, so a refit cuts it again rather than saving it anew
    step = CallState(descriptor=tool_descriptor("result.retrieve"), context=ctx)
    step.arguments = {"handle": sent_handle(first)}
    later = late_warnings()
    step.envelope = second.model_copy(update={"findings": [*second.findings, *later]})
    assert size(step.envelope) > MINIMUM_BOUND

    bounding.refit(step, MINIMUM_BOUND, store)

    refit = step.envelope
    assert refit is not None
    assert size(refit) <= MINIMUM_BOUND
    assert sent_handle(refit) != sent_handle(second)  # the continuation already issued keeps its cursor
    assert continuations(refit) == [sent_handle(refit)]
    rest = followed(store, ctx, refit)
    pages = [first, refit, *rest]
    shown = [
        wire(item) for page in pages for item in page.findings if not item.synthetic and not item.after_cut
    ]
    assert shown == [wire(item) for item in saved_whole(store, ctx, sent_handle(first)).findings]


def test_a_retried_retrieve_after_a_refit_continues_after_the_page_it_returned(tmp_path: Path) -> None:
    """A retry of a ``result.retrieve`` call gets the same continuation back. A refit of the first reply falls back
    over a handle of its own, so the retry's continuation still starts after the page it returned, not at that
    page's start, and following it repeats none of the page."""
    ctx, store = context(project=tmp_path), ResultStore()
    room = MINIMUM_BOUND - CHAIN_RESERVE_BYTES
    first = bound(failing_check(), ctx, room, store=store, tool=TOOL).envelope
    second = retrieve(ctx, sent_handle(first), store=store, budget=room)
    step = CallState(descriptor=tool_descriptor("result.retrieve"), context=ctx)
    step.arguments = {"handle": sent_handle(first)}
    later = late_warnings()
    step.envelope = second.model_copy(update={"findings": [*second.findings, *later]})
    bounding.refit(step, MINIMUM_BOUND, store)

    retried = retrieve(ctx, sent_handle(first), store=store, budget=room)

    assert sent_handle(retried) == sent_handle(second)
    following = retrieve(ctx, sent_handle(retried), store=store, budget=room)
    page = [wire(item) for item in retried.findings if not item.synthetic]
    whole = [wire(item) for item in saved_whole(store, ctx, sent_handle(first)).findings]
    after = [wire(item) for item in following.findings if not item.synthetic]
    assert after
    assert after[0] == whole[whole.index(page[-1]) + 1]


def test_a_refit_of_a_retrieved_part_the_cut_saved_anew_starts_at_the_new_whole_s_beginning(
    tmp_path: Path,
) -> None:
    """A ``result.retrieve`` reply from past the saved whole's start that a step before the cut makes too large is
    saved as a new whole. When a later step then forces the final refit, the fallback's handle starts at that new
    whole's beginning, not at the offset of the part retrieved from the first whole, so every finding the new whole
    holds is shown once."""
    ctx, store = context(project=tmp_path), ResultStore()
    room = MINIMUM_BOUND - CHAIN_RESERVE_BYTES
    first = bound(failing_check(), ctx, room, store=store, tool=TOOL).envelope
    second = retrieve(ctx, sent_handle(first), store=store, budget=room)
    step = CallState(descriptor=tool_descriptor("result.retrieve"), context=ctx)
    step.arguments = {"handle": sent_handle(first)}
    before_cut = [finding(n, Severity.info, "i" * 400) for n in range(8)]
    step.envelope = second.model_copy(update={"findings": [*before_cut, *second.findings]})
    bounding.cut(step, refresh=False, store=store, bound_bytes=MINIMUM_BOUND)
    anew = step.envelope
    assert anew is not None
    assert not store.same_result(ctx, sent_handle(anew), sent_handle(first))  # the cut saved a new whole
    later = late_warnings()
    step.envelope = anew.model_copy(update={"findings": [*anew.findings, *later]})
    assert size(step.envelope) > MINIMUM_BOUND

    bounding.refit(step, MINIMUM_BOUND, store)

    refit = step.envelope
    assert refit is not None
    assert size(refit) <= MINIMUM_BOUND
    pages = [refit, *retrieved_parts(store, ctx, sent_handle(refit))]
    shown = [
        wire(item) for page in pages for item in page.findings if not item.synthetic and not item.after_cut
    ]
    assert shown == [wire(item) for item in saved_whole(store, ctx, sent_handle(refit)).findings]


def continuations(envelope: Envelope) -> list[str]:
    """The handles of the ``result.retrieve`` calls ``envelope`` advertises, in order."""
    return [
        str(action.arguments["handle"])
        for action in envelope.next_actions
        if action.tool == "result.retrieve" and action.arguments is not None
    ]


def followed(store: ResultStore, ctx: CallContext, envelope: Envelope) -> list[Envelope]:
    """Every part a caller gets by following the ``result.retrieve`` action each reply advertises, from
    ``envelope``'s on, each reply advertising at most one."""
    parts: list[Envelope] = []
    follow = continuations(envelope)
    while follow:
        assert len(follow) == 1, follow
        part = retrieve(ctx, follow[0], store=store)
        assert part.status is EnvelopeStatus.ok, part.findings
        parts.append(part)
        follow = continuations(part)
        assert len(parts) < 400
    return parts


def test_a_refit_of_a_cut_part_advertises_only_its_own_continuation_so_nothing_is_skipped(
    tmp_path: Path,
) -> None:
    """The cut part shows the payload and some findings, and advertises a continuation past them. A later step
    pushes it over the bound, so the refit falls back, showing neither, over a handle of its own. The cut's
    continuation would skip the payload and those findings, so the fallback advertises only its own; following it
    delivers the payload and each saved finding once. The cut's handle, already issued, keeps its cursor."""
    ctx, store = context(project=tmp_path), ResultStore()
    room = MINIMUM_BOUND - CHAIN_RESERVE_BYTES
    whole = build(
        ResultParts(
            status=EnvelopeStatus.ok,
            payload={"note": "a small payload"},
            findings=[finding(n, Severity.warning, "w" * 200) for n in range(60)],
        )
    )
    first = bound(whole, ctx, room, store=store, tool=TOOL).envelope
    assert first.payload == {"note": "a small payload"}
    assert [item for item in first.findings if not item.synthetic]  # the cut part shows some findings
    old = sent_handle(first)
    assert continuations(first) == [old]
    issued = store.lookup(ctx, old)
    assert isinstance(issued, PartFound)
    step = CallState(descriptor=tool_descriptor(TOOL), context=ctx)
    step.envelope = first.model_copy(update={"findings": [*first.findings, *late_warnings()]})
    assert size(step.envelope) > MINIMUM_BOUND

    bounding.refit(step, MINIMUM_BOUND, store)

    refit = step.envelope
    assert refit is not None
    assert size(refit) <= MINIMUM_BOUND
    assert refit.payload is None
    assert continuations(refit) == [sent_handle(refit)]
    parts = followed(store, ctx, refit)
    payloads = [
        part.payload["payload"]
        for part in parts
        if isinstance(part.payload, dict) and "payload" in part.payload
    ]
    assert payloads == [{"note": "a small payload"}]
    shown = [
        wire(item)
        for page in [refit, *parts]
        for item in page.findings
        if not item.synthetic and not item.after_cut
    ]
    assert shown == [wire(item) for item in saved_whole(store, ctx, old).findings]
    kept = store.lookup(ctx, old)
    assert isinstance(kept, PartFound)
    assert (kept.part, kept.cursor) == (issued.part, issued.cursor)
