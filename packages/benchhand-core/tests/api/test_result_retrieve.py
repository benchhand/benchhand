# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A cut result and its retrieval through spec 011's real chain, with no server (spec 008 FR-037, FR-039, FR-041,
FR-048, FR-049, FR-053, FR-054, SC-012, SC-013; spec 011 FR-028, FR-063; plan.md "Testing"; quickstart.md scenario 8;
bead bhn-pmpp).

Every call is ``Chain.call`` on the ``mcp`` surface over the shipped registry, with the real validation, policy,
audit and provenance steps and the real cut. The body of ``record.validate`` (a check) or of ``version.parts`` (a tool
whose payload lists aren't marked ``x-bounded``) returns the synthetic result under test; ``result.retrieve`` is the
shipped tool, which reads the chain's own ``ResultStore``. A case that needs a step after the cut to add its largest
finding runs the chain over steps that add them (``tests/middleware/test_cut_seam.py``)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
import rfc8785
from benchhand_contracts import violations
from benchhand_contracts.models.common.finding_schema import Finding as GeneratedFinding
from benchhand_contracts.models.envelope.envelope_schema import (
    EnvelopeStatus,
    Verdict,
)
from benchhand_contracts.models.provider.protocol_schema import Artifact
from benchhand_core.envelope import ResultParts, build
from benchhand_core.envelope.bounded import PART_UNSHOWABLE, RESULT_BOUND_BYTES, RETRIEVE_TOOL
from benchhand_core.envelope.store import PartFound, ResultStore
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    ContractValidation,
    Envelope,
    ProvenanceStep,
    Surface,
)
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.build import RunInputs
from benchhand_core.middleware.chain import ChainSteps, PassThroughStep, ToolBody
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES, FALLBACK_REASON, FALLBACK_REASON_BYTES
from benchhand_core.middleware.parse import MAX_ARGUMENTS_BYTES
from benchhand_core.record.finding import Severity
from benchhand_core.tools import wiring
from job_handle_support import largest_handle
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from middleware.test_cut_seam import (
    AddingValidation,
    Adds,
    failing_check,
    finding,
    heavy_actions,
    largest_later,
    over_the_kept_parts,
    size,
    wire,
)
from referencing import Registry
from referencing.jsonschema import DRAFT202012

CHECK = "record.validate"
"""A check-type tool with no payload; its body is the synthetic one."""
PAYLOAD = "version.parts"
"""A read tool whose payload (``parts``) holds no list marked ``x-bounded``, so the cut can't shorten it."""
RETRIEVE = "result.retrieve"
BUDGET = RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES
"""What the cut may keep of a result: the bound less the chain's reserve (spec 011 FR-063)."""
OUTPUTS = {
    name: json.loads(
        files("benchhand_contracts").joinpath(f"tools/{name}.output.schema.json").read_text(encoding="utf-8")
    )
    for name in (CHECK, PAYLOAD, RETRIEVE)
}
"""The bundled output schema of each tool the tests call: the contract every sent result meets."""
OUTPUT_REGISTRY = Registry().with_resources(
    [(schema["$id"], DRAFT202012.create_resource(schema)) for schema in OUTPUTS.values()]
)
LATER = ("audit_outbound", "policy_outbound", "validation_outbound", "audit_commit")
"""The largest finding of each step after the cut, but the cache's: the audit, policy and validation steps on the
outbound pass and the audit step's warning at commit (plan.md, A9)."""
ARGUMENTS = {CHECK: b"{}", PAYLOAD: b"{}"}


@dataclass
class Rig:
    """A chain with the synthetic body of ``tool``, its own store and the call context of one project."""

    chain: Chain
    store: ResultStore
    where: CallContext
    tool: str

    def call(self, surface: Surface | None = None) -> Envelope:
        where = self.where if surface is None else replace(self.where, surface=surface)
        return self.chain.call(self.tool, ARGUMENTS[self.tool], where)

    def retrieve(self, handle: str) -> Envelope:
        return self.chain.call(RETRIEVE, json.dumps({"handle": handle}).encode(), self.where)

    def saved(self, handle: str) -> Envelope:
        found = self.store.lookup(self.where, handle)
        assert isinstance(found, PartFound)
        return found.whole

    def parts(self, sent: Envelope) -> list[Envelope]:
        """Every part ``result.retrieve`` returns through the chain from ``sent``'s handle on, each following the
        handle of the part before, and each one a valid envelope within the bound."""
        parts: list[Envelope] = []
        follow = handle_of(sent)
        seen: set[str] = set()
        while follow is not None:
            assert follow not in seen  # a retrieval that returns to a handle never ends
            seen.add(follow)
            part = self.retrieve(follow)
            assert part.status is EnvelopeStatus.ok, [(item.code, item.message) for item in part.findings]
            assert_sound(part, RETRIEVE)
            assert part.payload is not None
            assert part.payload["tool"] == self.tool
            assert part.payload["part"] == len(parts) + 2  # the part sent is the first
            parts.append(part)
            follow = handle_of(part)
            assert len(parts) < 200
        return parts


def context(project: Path, surface: Surface = Surface.mcp) -> CallContext:
    return CallContext(
        project_root=project, session_id="s-a", call_id="c1", benchhand_version="0.3.0", surface=surface
    )


def handle_of(envelope: Envelope) -> str | None:
    return None if envelope.truncated is None else str(envelope.truncated.handle)


def assert_sound(envelope: Envelope, tool: str = CHECK) -> None:
    """``envelope`` validates against the output contract of ``tool`` and is within the bound (SC-013)."""
    assert violations(OUTPUTS[tool]["$id"], envelope.to_wire(), registry=OUTPUT_REGISTRY) == []
    assert size(envelope) <= RESULT_BOUND_BYTES


def returning(whole: Envelope) -> ToolBody:
    return lambda _call: whole.model_copy(deep=True)


def shown(envelope: Envelope) -> list[GeneratedFinding]:
    """The findings of ``envelope`` that the saved whole holds or stands for: none added after the cut."""
    return [item for item in envelope.findings if not item.after_cut]


def fallback_own(envelope: Envelope) -> list[str]:
    """The codes of the findings the fallback itself shows, after the saved whole's leading errors it shows, which
    must all be errors (bead bhn-x46xh)."""
    whole = [item for item in shown(envelope) if not item.synthetic]
    assert all(item.severity is Severity.error for item in whole)
    return [item.code for item in shown(envelope) if item.synthetic]


def after_cut(envelope: Envelope) -> list[str]:
    return [item.code for item in envelope.findings if item.after_cut]


def joined(sent: Envelope, parts: Sequence[Envelope]) -> list[Any]:
    """Spec 008 FR-039's join: the findings the sent part shows and each retrieved part's, with each ``synthetic``
    finding and each ``after_cut`` finding left out."""
    every = [item for envelope in (sent, *parts) for item in envelope.findings]
    return [wire(item) for item in every if not item.synthetic and not item.after_cut]


@pytest.fixture
def make(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., Rig]:
    """Builds a ``Rig`` whose tool body returns ``whole`` (or is ``body``), over the real steps, or, for each name in
    ``later``, over steps that add that largest finding after the cut."""

    def rig(
        whole: Envelope | None = None,
        *,
        tool: str = CHECK,
        body: ToolBody | None = None,
        later: Sequence[str] = (),
        result_bound: int = RESULT_BOUND_BYTES,
    ) -> Rig:
        chosen = body if body is not None else returning(whole) if whole is not None else None
        assert chosen is not None

        def factory(_inputs: RunInputs) -> ToolBody:
            return chosen

        monkeypatch.setattr(wiring, "BODIES", MappingProxyType({**wiring.BODIES, tool: factory}))
        store = ResultStore()
        slots = ChainSlots(store=store, result_bound=result_bound)
        registry, chain = build_chain(
            Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS, slots=slots
        )
        if later:
            chain = Chain._with_steps(  # noqa: SLF001 (the chain's test-only constructor)
                registry._tools_for_chain(),  # noqa: SLF001
                later_steps(registry.view(Surface.mcp), registry, later),
                store,
                result_bound=result_bound,
            )
        return Rig(chain, store, context(tmp_path), tool)

    return rig


def later_steps(names: Any, registry: Any, later: Sequence[str]) -> ChainSteps:
    """The chain's steps with the real validation and provenance, and an audit, a policy and a validation step that
    add the largest finding of each name in ``later`` after the cut."""
    schemas = {name: registry.schemas(name) for name in names}
    largest = largest_later()
    outbound = [largest[name] for name in ("audit_outbound",) if name in later]
    commit = [largest[name] for name in ("audit_commit",) if name in later]
    validation = [largest[name] for name in ("validation_outbound",) if name in later]
    policy = [largest[name] for name in ("policy_outbound",) if name in later]
    return ChainSteps(
        validation=AddingValidation(ContractValidation(schemas), validation),
        policy=Adds(outbound_adds=policy),
        audit=Adds(outbound_adds=outbound, commit_adds=commit),
        provenance=ProvenanceStep(schemas),
        cache=PassThroughStep(),
        telemetry=PassThroughStep(),
    )


# --- the cut and the join -------------------------------------------------------------------------------------


def test_cut_after_provenance(make: Callable[..., Rig]) -> None:
    """An oversized result is stamped, then cut: the sent part carries the stamp the saved whole holds, and
    outbound validation, which runs after the cut, passes it."""
    rig = make(failing_check())

    sent = rig.call()

    assert_sound(sent)
    assert sent.truncated is not None
    assert (sent.status, sent.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert sent.provenance is not None
    assert sent.provenance.tool == CHECK
    saved = rig.saved(str(sent.truncated.handle))
    assert saved.provenance == sent.provenance  # the whole was saved after the stamp, not before it
    assert len(saved.findings) == 307
    assert len(shown(sent)) < 307
    assert codes.VALIDATION_RESULT_INVALID not in [item.code for item in sent.findings]
    first = rig.retrieve(str(sent.truncated.handle))
    assert first.status is EnvelopeStatus.ok
    assert first.payload is not None
    assert (first.payload["tool"], first.payload["whole_status"], first.payload["part"]) == (CHECK, "ok", 2)
    assert first.provenance is not None
    assert first.provenance.tool == RETRIEVE


def test_parts_join_through_chain(make: Callable[..., Rig]) -> None:
    """SC-012; spec 011 FR-028: findings a later step adds after the cut carry ``after_cut``, follow the part shown
    in step order but for outbound validation's error, which goes first, and the join leaves them out."""
    rig = make(failing_check(), later=LATER)

    sent = rig.call()

    assert_sound(sent)
    assert sent.truncated is not None
    assert [item.code for item in sent.findings if item.after_cut] == [
        codes.VALIDATION_RESULT_INVALID,
        codes.AUDIT_NOT_WRITTEN,
        codes.POLICY_FAILED,
        codes.AUDIT_NOT_WRITTEN,
    ]
    assert sent.findings[0].code == codes.VALIDATION_RESULT_INVALID  # the error goes first
    assert [item.code for item in sent.findings[-3:]] == [
        codes.AUDIT_NOT_WRITTEN,
        codes.POLICY_FAILED,
        codes.AUDIT_NOT_WRITTEN,
    ]  # the others follow the part shown, in step order
    assert all(not item.after_cut for item in sent.findings[1:-3])
    parts = rig.parts(sent)
    saved = rig.saved(str(sent.truncated.handle))
    assert len(parts) >= 1
    assert joined(sent, parts) == [wire(item) for item in saved.findings]
    assert [item for item in saved.findings if item.after_cut] == []
    for part in parts:
        assert part.findings[-1].after_cut is True  # a part sent through the chain meets the later steps too


# --- the cases the cut can't shorten ----------------------------------------------------------------------------


def sealed_part(index: int) -> dict[str, Any]:
    return {"pn": f"LMP-{index:04d}", "outputs": []}


def indivisible_payload() -> Envelope:
    """A ``version.parts`` result whose ``parts`` list is over the bound and isn't marked ``x-bounded``."""
    payload = {
        "version": "v1",
        "path": ".benchhand/sealed/versions/v1",
        "manifest_sha256": "0" * 64,
        "build_digest": "1" * 64,
        "parts": [sealed_part(n) for n in range(1_500)],
        "assembly_outputs": [],
    }
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))


CROWDED_PARTS, CROWDED_ERRORS = 400, 90
"""A ``version.parts`` payload and errors that each fit the bound and together don't: the cut would keep the
payload and leave out errors."""


def test_a_payload_that_crowds_out_an_error_is_left_out_before_any_error(make: Callable[..., Rig]) -> None:
    """bhn-x46xh: a result's errors sat only in the part the cut left out, behind its ``ok`` payload. The payload
    goes first: the part sent keeps none and shows every error. This guard moved here from the server's dry-run save,
    whose refusal of a failed check carries no checks payload since bhn-v9chz."""
    payload = {
        "version": "v1",
        "path": ".benchhand/sealed/versions/v1",
        "manifest_sha256": "0" * 64,
        "build_digest": "1" * 64,
        "parts": [sealed_part(n) for n in range(CROWDED_PARTS)],
        "assembly_outputs": [],
    }
    errors = [finding(n) for n in range(CROWDED_ERRORS)]
    whole = build(ResultParts(status=EnvelopeStatus.ok, payload=payload, findings=errors))
    assert size(whole) > RESULT_BOUND_BYTES

    sent = make(whole, tool=PAYLOAD).call()

    assert_sound(sent, PAYLOAD)
    assert sent.payload is None
    assert sent.truncated is not None
    assert sent.truncated.left_out.findings.error == 0
    assert [wire(item) for item in shown(sent) if not item.synthetic] == [wire(item) for item in errors]


def first_finding_too_large() -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.error,
            findings=[finding(0, message="m" * 22_000), finding(1, Severity.warning)],
        )
    )


TERMINAL = {
    "kept parts over the budget": (over_the_kept_parts, CHECK, EnvelopeStatus.ok, Verdict.fail, []),
    "first finding too large": (first_finding_too_large, CHECK, EnvelopeStatus.error, None, ["/findings/0"]),
    "indivisible payload": (
        indivisible_payload,
        PAYLOAD,
        EnvelopeStatus.ok,
        None,
        [
            "/payload/version",
            "/payload/path",
            "/payload/manifest_sha256",
            "/payload/build_digest",
            "/payload/parts",
            "/payload/assembly_outputs",
        ],
    ),
}


@pytest.mark.parametrize("case", sorted(TERMINAL))
def test_terminal_cases(make: Callable[..., Rig], case: str) -> None:
    whole, tool, status, verdict, standins = TERMINAL[case]
    rig = make(whole(), tool=tool, later=LATER)

    sent = rig.call()

    assert_sound(sent, tool)
    assert (sent.status, sent.verdict) == (status, verdict)
    assert size(sent) <= RESULT_BOUND_BYTES
    assert fallback_own(sent)[0] == codes.RESULT_OVER_BOUND
    handle = handle_of(sent)
    assert handle is not None
    parts = rig.parts(sent)
    saved = rig.saved(handle)
    assert (saved.status, saved.verdict) == (status, verdict)
    found = [item.subject for part in parts for item in part.findings if item.code == PART_UNSHOWABLE]
    assert found == standins
    assert parts[-1].truncated is None
    assert [part.payload["part"] for part in parts if part.payload] == list(range(2, 2 + len(parts)))
    named = {int(pointer.split("/")[2]) for pointer in standins if pointer.startswith("/findings/")}
    assert joined(sent, parts) == [wire(item) for n, item in enumerate(saved.findings) if n not in named]
    assert any(part.payload is not None and part.payload.get("lossy") is True for part in parts) == bool(
        standins
    )


# --- the budget's edges with every later addition ---------------------------------------------------------------

EDGES = {
    "at the budget": BUDGET,
    "one byte over the budget": BUDGET + 1,
    "one byte under the bound": RESULT_BOUND_BYTES - 1,
}
ADDED = {
    "audit_outbound": [codes.AUDIT_NOT_WRITTEN],
    "policy_outbound": [codes.POLICY_FAILED],
    "validation_outbound": [codes.VALIDATION_RESULT_INVALID],
    "audit_commit": [codes.AUDIT_NOT_WRITTEN],
}
VARIANTS = {name: (name,) for name in LATER} | {"all together": LATER}


def sized_whole(length: int) -> Envelope:
    """A failing check of twelve findings of about 800 bytes and a last one of ``length`` characters of message, so
    that the size grows by one byte for each character."""
    items = [finding(n, message="f" * 600) for n in range(12)]
    items.append(finding(99, message="t" * length))
    return build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.fail], findings=items))


def whole_of_size(probe: Rig, current: list[Envelope], target: int) -> Envelope:
    """The check whose stamped and refreshed result is ``target`` bytes at the cut: the command line prints that
    result, which is what the chain's cut sees, and no step adds a finding in ``probe``."""
    length, got = 100, 0
    for _ in range(8):
        current[0] = sized_whole(length)
        got = size(probe.call(Surface.cli))
        if got == target:
            return current[0]
        length += target - got
    raise AssertionError(f"no result of {target} bytes was found: the last was {got}")


@pytest.mark.parametrize("variant", sorted(VARIANTS))
@pytest.mark.parametrize("edge", sorted(EDGES))
def test_budget_boundary_with_later_findings(make: Callable[..., Rig], edge: str, variant: str) -> None:
    current = [sized_whole(100)]
    body: ToolBody = lambda _call: current[0].model_copy(deep=True)  # noqa: E731
    probe = make(body=body)
    whole = whole_of_size(probe, current, EDGES[edge])
    rig = make(body=body, later=VARIANTS[variant])

    sent = rig.call()

    assert_sound(sent)
    assert (sent.status, sent.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert (sent.truncated is None) == (edge == "at the budget")
    assert sorted(after_cut(sent)) == sorted(code for name in VARIANTS[variant] for code in ADDED[name])
    parts = rig.parts(sent)
    if sent.truncated is not None:
        saved = rig.saved(str(sent.truncated.handle))
        assert saved.findings == whole.findings
        assert joined(sent, parts) == [wire(item) for item in whole.findings]
    else:
        assert parts == []


# --- the fallback (spec 008 FR-053; spec 011 FR-063) ------------------------------------------------------------


def artifact(n: int) -> Artifact:
    return Artifact(
        path=f"/home/user/lamp/.benchhand/sealed/checks/v3/{n}.json",
        media_type="application/json",
        role="check-result",
        bytes=2048 + n,
        sha256="9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    )


def cold(whole: Envelope) -> Envelope:
    """``whole`` as a result that ran cold, with the longest ``warm_reason`` the contract allows."""
    return whole.model_copy(update={"warm": False, "warm_reason": "w" * 200})


def of_status(status: EnvelopeStatus) -> Envelope:
    """A result of ``status`` whose kept parts (its next actions and artifacts, and for ``error`` its first
    finding) are over the budget, so the cut sends the fallback."""
    common: dict[str, Any] = {"artifacts": [artifact(n) for n in range(3)]}
    if status is EnvelopeStatus.ok:
        found = [finding(0), finding(1, Severity.warning), finding(2, Severity.info)]
        return cold(
            build(
                ResultParts(
                    status=status,
                    check=[Verdict.fail],
                    findings=found,
                    next_actions=heavy_actions(),
                    **common,
                )
            )
        )
    if status is EnvelopeStatus.refused:
        return cold(
            build(
                ResultParts(
                    status=status,
                    reason="the staged build isn't finished",
                    findings=[finding(0)],
                    next_actions=heavy_actions(),
                    **common,
                )
            )
        )
    if status is EnvelopeStatus.pending:
        return cold(
            build(ResultParts(status=status, job=largest_handle(), next_actions=heavy_actions(30), **common))
        )
    found = [finding(0, message="m" * 18_000), finding(1, Severity.warning)]
    return cold(build(ResultParts(status=status, findings=found, next_actions=heavy_actions(5), **common)))


LEFT_OUT = {  # bhn-x46xh: the fallback shows the leading error that fits, so only the first too large stays out
    EnvelopeStatus.ok: {"error": 0, "warning": 1, "info": 1},
    EnvelopeStatus.refused: {"error": 0, "warning": 0, "info": 0},
    EnvelopeStatus.pending: {"error": 0, "warning": 0, "info": 0},
    EnvelopeStatus.error: {"error": 1, "warning": 1, "info": 0},
}


@pytest.mark.parametrize("status", list(LEFT_OUT), ids=lambda status: status.value)
def test_fallback_per_status(make: Callable[..., Rig], status: EnvelopeStatus) -> None:
    whole = of_status(status)
    rig = make(whole, later=LATER)

    sent = rig.call()

    assert_sound(sent)
    handle = handle_of(sent)
    assert handle is not None
    assert sent.status is status
    assert sent.verdict == (Verdict.fail if status is EnvelopeStatus.ok else None)
    assert (sent.warm, sent.warm_reason) == (False, "w" * 200)
    assert sent.truncated is not None
    assert sent.truncated.left_out.findings.model_dump() == LEFT_OUT[status]
    assert sent.truncated.left_out.payload_bytes == 0
    retrieve_action = [action for action in sent.next_actions if action.tool == RETRIEVE_TOOL]
    assert [(action.arguments, action.needs_user) for action in retrieve_action] == [
        ({"handle": handle}, False)
    ]
    saved = rig.saved(handle)
    assert sent.provenance is not None
    assert sent.provenance == saved.provenance
    over = [item for item in sent.findings if item.code == codes.RESULT_OVER_BOUND]
    assert len(over) == 1
    assert over[0].synthetic is True
    assert over[0].action is not None
    assert RETRIEVE_TOOL in over[0].action
    assert over[0].severity is (Severity.error if LEFT_OUT[status]["error"] else Severity.warning)
    assert not sent.artifacts
    assert saved.artifacts == whole.artifacts
    assert saved.next_actions == whole.next_actions
    assert codes.PROVENANCE_STAMP_SAVED not in [item.code for item in sent.findings]
    if status is EnvelopeStatus.error:  # the first finding doesn't fit, and the fallback shows exactly one
        assert [(item.code, item.severity) for item in shown(sent)] == [
            (codes.RESULT_OVER_BOUND, Severity.error)
        ]
    if status is EnvelopeStatus.refused:
        assert sent.reason == "the staged build isn't finished"
        kept = sent.next_actions[:-1]  # the longest prefix of the whole's own actions that fits
        assert 0 < len(kept) < len(whole.next_actions), kept  # some fit and some don't: a prefix, never none
        assert kept == whole.next_actions[: len(kept)]
    if status is EnvelopeStatus.pending:
        assert whole.job is not None
        assert sent.job == whole.job
        assert sent.next_actions[0].tool == "jobs.status"
        kept = sent.next_actions[1:-1]  # the longest prefix of the whole's own actions that fits
        assert 0 < len(kept) < len(whole.next_actions) - 1, kept
        assert kept == whole.next_actions[1 : len(kept) + 1]
        assert sent.next_actions[0].arguments == {"job_id": whole.job.job_id}
        assert sent.next_actions[0].needs_user is False


# --- what the leading parts return after a fallback (spec 008 FR-054) ---------------------------------------------


def dumped(item: Any) -> Any:
    return json.loads(item.model_dump_json(by_alias=True, exclude_unset=True))


def refusal(reason: str, actions: int, artifacts: int) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            reason=reason,
            findings=[finding(n) for n in range(40)],
            next_actions=heavy_actions(actions),
            artifacts=[artifact(n) for n in range(artifacts)],
        )
    )


def reading(whole: Envelope, project: Path, count: int) -> ToolBody:
    """A body that reports ``count`` input files of 200-character names, so that the stamp is about 280 bytes the
    larger for each."""
    names = [f"in{n:03d}" + "a" * 190 for n in range(count)]
    for name in names:
        (project / name).write_bytes(b"x")

    def body(call: CallState) -> Envelope:
        for name in names:
            call.report.pre_read_input(None, name, sha256="0" * 64)
        return whole.model_copy(deep=True)

    return body


def stamped_check(artifacts: int = 30) -> Envelope:
    """A failing check with artifacts, whose stamp makes it too large to keep whole."""
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            check=[Verdict.fail],
            findings=[finding(n) for n in range(5)],
            artifacts=[artifact(n) for n in range(artifacts)],
        )
    )


def leading_case(name: str, project: Path) -> tuple[ToolBody, str]:
    """The body of the case ``name`` and the reason the fallback sends."""
    long_reason = "Seal waits for the staged build. " * 90
    if name == "reason that fits":
        return returning(
            refusal("Seal waits for the staged build. " * 20, 80, 12)
        ), "Seal waits for the staged build. " * 20
    if name == "reason over the fallback's bound":
        assert len(long_reason) > FALLBACK_REASON_BYTES
        return returning(refusal(long_reason, 40, 12)), FALLBACK_REASON
    if name == "stamp kept":
        return reading(stamped_check(), project, 54), ""
    if name == "stamp replaced":
        return reading(stamped_check(), project, 60), ""
    return returning(refusal(long_reason, 120, 30)), FALLBACK_REASON


CASES = (
    "reason that fits",
    "reason over the fallback's bound",
    "stamp kept",
    "stamp replaced",
    "metadata larger than one part",
)


@pytest.mark.parametrize("name", CASES)
def test_fallback_first_part_returns_saved(make: Callable[..., Rig], tmp_path: Path, name: str) -> None:
    body, sent_reason = leading_case(name, tmp_path)
    rig = make(body=body, later=LATER)

    sent = rig.call()

    assert_sound(sent)
    assert fallback_own(sent)[0] == codes.RESULT_OVER_BOUND
    assert (sent.reason or "") == sent_reason
    assert (codes.PROVENANCE_STAMP_SAVED in [item.code for item in sent.findings]) == (
        name == "stamp replaced"
    )
    assert (sent.provenance is None) == (name == "stamp replaced")
    handle = handle_of(sent)
    assert handle is not None
    saved = rig.saved(handle)
    parts = rig.parts(sent)
    carried = [part.payload or {} for part in parts]
    assert "".join(piece.get("guidance", "") for piece in carried) == saved.guidance
    assert "".join(piece.get("reason", "") for piece in carried) == (saved.reason or "")
    assert [item for piece in carried for item in piece.get("next_actions", [])] == [
        dumped(item) for item in saved.next_actions
    ]
    assert [item for piece in carried for item in piece.get("artifacts", [])] == [
        dumped(item) for item in saved.artifacts or []
    ]
    stamps = [piece["stamp"] for piece in carried if "stamp" in piece]
    standins = [item.subject for part in parts for item in part.findings if item.code == PART_UNSHOWABLE]
    if name == "stamp replaced":
        assert (stamps, standins) == ([], ["/stamp"])  # no part can hold it: FR-049
    else:
        assert (stamps, standins) == ([dumped(saved.provenance)], [])
    continues = [bool(piece.get("metadata_continues")) for piece in carried]
    ended = continues.index(False)
    assert continues == [True] * ended + [False] * (len(continues) - ended)
    assert ended >= 1
    assert (ended >= 3) == (name == "metadata larger than one part")
    assert all("payload" not in piece for piece in carried[:ended])
    assert joined(sent, parts) == [wire(item) for item in saved.findings]


def test_stamp_unshowable_through_chain(make: Callable[..., Rig], tmp_path: Path) -> None:
    """A saved stamp no part can hold gets the ``/stamp`` stand-in with its size and the sha256 of its RFC 8785 form
    (FR-049, FR-054); every part fits, validates and advances."""
    rig = make(body=reading(stamped_check(), tmp_path, 120), later=LATER)

    sent = rig.call()

    assert_sound(sent)
    assert sent.provenance is None
    assert fallback_own(sent) == [codes.RESULT_OVER_BOUND, codes.PROVENANCE_STAMP_SAVED]
    handle = handle_of(sent)
    assert handle is not None
    saved = rig.saved(handle)
    canonical = rfc8785.dumps(dumped(saved.provenance))
    assert len(canonical) == 34_392
    parts = rig.parts(sent)
    standins = [item for part in parts for item in part.findings if item.code == PART_UNSHOWABLE]
    assert [(item.subject, item.severity, item.synthetic) for item in standins] == [
        ("/stamp", Severity.error, True)
    ]
    assert f"is {len(canonical)} bytes in RFC 8785 form" in standins[0].message
    assert hashlib.sha256(canonical).hexdigest() in standins[0].message
    assert all("stamp" not in (part.payload or {}) for part in parts)
    assert [part.payload.get("lossy") for part in parts if part.payload and part.payload.get("lossy")] == [
        True
    ]
    assert parts[-1].truncated is None
    assert joined(sent, parts) == [wire(item) for item in saved.findings]


# --- the surfaces and the argument bound -------------------------------------------------------------------------


def test_cli_not_cut(make: Callable[..., Rig]) -> None:
    """The command line prints the whole result, and marks what the later steps add."""
    rig = make(failing_check(), later=LATER)

    printed = rig.call(Surface.cli)

    assert printed.truncated is None
    assert size(printed) > RESULT_BOUND_BYTES
    assert len(shown(printed)) == 307
    assert rig.store.session_results(rig.where) == 0
    assert sorted(after_cut(printed)) == sorted(code for name in LATER for code in ADDED[name])
    assert printed.provenance is not None


@pytest.mark.parametrize("tool", [CHECK, RETRIEVE])
def test_arguments_budget_refused(
    make: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    """Arguments over the byte bound are refused before the body runs, with an error that validates."""
    ran: list[str] = []

    def body(call: CallState) -> Envelope:
        ran.append(call.context.call_id)
        return failing_check(errors=1, warnings=0, infos=0)

    def counting(where: CallContext, handle: str, **options: Any) -> Envelope:
        ran.append(handle)
        return failing_check(errors=1, warnings=0, infos=0)

    rig = make(body=body)
    monkeypatch.setattr("benchhand_core.tools.result_retrieve.retrieve", counting)
    raw = json.dumps({"handle": "a" * (MAX_ARGUMENTS_BYTES + 1)}).encode()

    sent = rig.chain.call(tool, raw, rig.where)

    assert ran == []
    assert sent.status is EnvelopeStatus.error
    assert [item.code for item in sent.findings] == [codes.VALIDATION_ARGUMENTS_TOO_LARGE]
    assert_sound(sent, tool)
    assert sent.provenance is not None


# --- the audit and the stamp --------------------------------------------------------------------------------------


def audit_entries(project: Path) -> list[dict[str, Any]]:
    folder = project / AUDIT_PATH
    lines = [line for path in sorted(folder.iterdir()) for line in path.read_text("utf-8").splitlines()]
    return [json.loads(line) for line in lines]


def test_audit_and_stamp_both_outcomes(make: Callable[..., Rig], tmp_path: Path) -> None:
    """A retrieved part and an ``envelope.handle_unknown`` refusal each get one audit entry and a stamp."""
    rig = make(failing_check())
    sent = rig.call()
    assert sent.truncated is not None
    assert len(audit_entries(tmp_path)) == 1

    part = rig.retrieve(str(sent.truncated.handle))

    assert part.status is EnvelopeStatus.ok
    assert part.provenance is not None
    assert part.provenance.tool == RETRIEVE
    entries = audit_entries(tmp_path)
    assert [(entry["tool"], entry["status"]) for entry in entries] == [(CHECK, "ok"), (RETRIEVE, "ok")]

    refused = rig.retrieve("0" * 32)

    assert refused.status is EnvelopeStatus.refused
    assert [item.code for item in refused.findings][:1] == ["envelope.handle_unknown"]
    assert refused.provenance is not None
    assert refused.provenance.tool == RETRIEVE
    assert_sound(refused, RETRIEVE)
    entries = audit_entries(tmp_path)
    assert [(entry["tool"], entry["status"]) for entry in entries] == [
        (CHECK, "ok"),
        (RETRIEVE, "ok"),
        (RETRIEVE, "refused"),
    ]
    assert entries[2]["reason_code"] == "envelope.handle_unknown"
