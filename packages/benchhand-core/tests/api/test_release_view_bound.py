# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.prepare``'s gate view reaches an agent whole on the ``mcp`` surface, through the shipped chain, for the
lamp's assembly and for a one-part project, the sheet bracket, at the default result bound and at the least one a project may set
(design-v8.7 §5 Release; spec 008, FR-037, FR-039, FR-049; bead ``bhn-06otg``).

Journey J04 found the lamp assembly's view at 17,500 bytes: over the budget, the bound less the chain's reserve,
and with no list its contract marked ``x-bounded``, so the cut had nothing to shorten and ``result.retrieve`` gave
``envelope.part_unshowable`` for the whole view. No agent could read or approve that release. Each reply here is
``ok`` and either fits whole within the budget, or comes in parts that join to exactly the view
``prepare`` computes, whose digest is the ``view_sha256`` every part names. The assembly is built with no machine in
the user's library, as J04's host has, and its view at the least bound is over the budget, so its paged form is
what is judged. An approval of that view through the chain is refused as ``release.view_unserved`` while a part is
still to retrieve, and recorded once every part was; one of a view with a row no part holds, which the pager names
with an ``envelope.part_unshowable`` stand-in, is refused after every part was retrieved. So is one over a session
that wasn't served the view, however many parts another session retrieved, and one whose reply lost a finding the
chain added to a refit (bead ``bhn-3vnns``).

About 5 s: two stand-in builds and their calls. PR-justified: it is the one guard that a gate view reaches the
agent who must show it before an approval (O11), and a view that grows past the bound blocks every release of it."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeSettings
from benchhand_contracts.models.release.view_schema import ReleasePair, ReleaseView
from benchhand_core.envelope import delivered as delivered_module
from benchhand_core.envelope.bounded import PART_UNSHOWABLE, process_store
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.envelope.store import PartFound
from benchhand_core.middleware import chain as chain_module
from benchhand_core.middleware.chain import ChainSlots, ChainSteps
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES
from benchhand_core.middleware.step import CallContext, CallState, Envelope, Step, Surface
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.record.finding import Finding as RecordFinding
from benchhand_core.record.finding import Severity
from benchhand_core.release import approve as approve_module
from benchhand_core.release import view as view_module
from benchhand_core.release.approve import VIEW_UNSERVED
from benchhand_core.release.pending import pending_ref
from benchhand_core.release.view import Prepared, prepare, view_digest
from benchhand_core.tools import release_tools
from git_support import CHECKOUT
from kernel.test_attach import _attached, _build
from kernel.test_build_lock import Launching
from project.save_support import World, saved, world
from pydantic_core import to_json
from release.test_release import _volume
from release.test_release_sheet import _bracket

from api.test_build_tools import Server

if TYPE_CHECKING:
    from benchhand_core.middleware.registry import ToolSchemas

MINIMUM_BOUND = next(
    item.ge
    for item in EnvelopeSettings.model_fields["result_bound_bytes"].metadata
    if getattr(item, "ge", None) is not None
)
"""The least bound a project may set, 16,384 bytes."""
MAX_PARTS = 64
"""More parts than any view here needs: a retrieve loop that never ends fails instead."""
OVERSIZED_COVERS = 5
"""Pairs of the longest message the contract allows, 4,000 characters, that make one check row larger than any part
at the least bound."""
LATE_NOTES = 100
"""Warnings a step after the cut adds to a ``release.prepare`` reply: more than the chain's reserve holds at the least
bound, so the reply is cut again."""
FEW_LATE_NOTES = 30
"""Warnings that are too many for the first part of the assembly's view to keep whole, and few enough for its
fallback to show every one."""
STEPS = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-steps"


@dataclass(frozen=True)
class Built:
    project: World
    version: str
    tmp_path: Path


def _at_release(project: World) -> None:
    """Move the project's flow stage to ``release``, as a project whose gate view is read for its approval is: a
    prepare at an earlier stage warns with ``project.stage_behind`` (bead bhn-i7kb7), which isn't this module's
    business."""
    settings = project.folder / "benchhand.toml"
    settings.write_text(
        settings.read_text(encoding="utf-8") + '\n[flow]\nstage = "release"\n', encoding="utf-8"
    )


def _built(tmp_path: Path) -> Built:
    """The lamp's assembly with no machine in the user's library, as J04's host has, saved, built on the stand-in
    kernel and attached, at the release stage."""
    project = world(tmp_path, source=STEPS)
    (project.library / "machines.toml").write_bytes(b"")
    version = saved(project.save("the release")).version
    _attached(project, _build(project, version, Launching(tamper=_volume)))
    _at_release(project)
    return Built(project, version, tmp_path)


@pytest.fixture(scope="module")
def assembly(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _built(tmp_path_factory.mktemp("assembly"))


@pytest.fixture(scope="module")
def single(tmp_path_factory: pytest.TempPathFactory) -> Built:
    tmp_path = tmp_path_factory.mktemp("single")
    project, version, _ = _bracket(tmp_path, "bracket-coupon")
    _at_release(project)
    return Built(project, version, tmp_path)


@contextmanager
def _server(built: Built, bound: int, session: str = "session") -> Iterator[Server]:
    server = Server(
        built.tmp_path, built.project.folder, built.version, result_bound=bound, session_id=session
    ).start()
    try:
        yield server
    finally:
        server.close()


def _codes(answer: dict[str, Any]) -> list[str]:
    return [each["code"] for each in answer.get("findings", [])]


def _join(view: dict[str, Any], sliced: dict[str, Any]) -> None:
    """Add a part's slice of the view to ``view``: each list's items after the ones shown, every other field equal."""
    assert sorted(sliced) == sorted(view)
    for key, value in sliced.items():
        if isinstance(value, list):
            view[key] += value
        else:
            assert value == view[key], key


def _retrieved(server: Server, answer: dict[str, Any]) -> list[dict[str, Any]]:
    """Every part retrieved after the cut ``answer``, in order, until one has no continuation."""
    parts: list[dict[str, Any]] = []
    handle = answer["truncated"]["handle"]
    while len(parts) < MAX_PARTS:
        part = server.call("result.retrieve", {"handle": handle})
        assert part["status"] == "ok", part
        parts.append(part)
        if "truncated" not in part:
            return parts
        handle = part["truncated"]["handle"]
    raise AssertionError(f"more than {MAX_PARTS} parts")


def _served(server: Server, answer: dict[str, Any], budget: int) -> tuple[dict[str, Any], int]:
    """The payload the chain served for the ``release.prepare`` ``answer``, joined from every part, and how many
        parts it took. A whole reply fits the budget, as the chain sends one only then (a view near the bound, such as the
    lamp's since bead bhn-i1lhf added its four insertion pairs, is whole on one host and paged on another whose paths are
    longer, and either form is judged); each part is ok, lossless and names the same digest."""
    assert (answer["status"], _codes(answer)) == ("ok", []), answer
    payload = answer["payload"]
    if "truncated" not in answer:
        assert len(to_json(answer)) <= budget
        return payload, 1
    parts = _retrieved(server, answer)
    for part in parts:
        assert _codes(part) == [], part
        body = part["payload"]
        assert "lossy" not in body and body["whole_status"] == "ok", body
        sliced = body["payload"]
        assert sliced["view_sha256"] == payload["view_sha256"]
        _join(payload["view"], sliced["view"])
    return payload, len(parts) + 1


def _approval(version: str, digest: str, view: ReleaseView) -> dict[str, Any]:
    """The user's approval of the view ``digest`` names, with a waiver of each of ``view``'s waivable pairs."""
    waivers = [
        {"check": each.check, "subject": each.subject, "reason": f"accepted for the prototype: {each.check}"}
        for each in view.waivable
    ]
    return {
        "version": version,
        "view_sha256": digest,
        "by": "Sjors",
        "channel": "chat",
        "quote": "Release it with those waivers",
        "waivers": waivers,
    }


def _pending(built: Built) -> object:
    """The commit the version's pending release ref names, or None when none is pending."""
    opened = built.project.open()
    site = handle_site(opened)
    assert not isinstance(site, Finding), site
    found = site.store.repo.references.get(pending_ref(opened.project_id, built.version))
    return None if found is None else found.target


@pytest.mark.parametrize("bound", [RESULT_BOUND_BYTES, MINIMUM_BOUND], ids=["default-bound", "least-bound"])
@pytest.mark.parametrize("which", ["assembly", "single"])
def test_the_gate_view_reaches_the_agent_whole_and_names_its_own_digest(
    which: str, bound: int, request: pytest.FixtureRequest
) -> None:
    built: Built = request.getfixturevalue(which)
    expected = prepare(built.project.open(), built.version)
    assert isinstance(expected, Prepared), expected.message

    with _server(built, bound) as server:
        answer = server.call("release.prepare", {"version": built.version})
        payload, parts = _served(server, answer, bound - CHAIN_RESERVE_BYTES)

    assert payload["view"] == expected.view.model_dump(mode="json", exclude_none=True)
    digest = view_digest(ReleaseView.model_validate(payload["view"]))
    assert payload["view_sha256"] == expected.view_sha256 == digest
    if (which, bound) == ("assembly", MINIMUM_BOUND):
        assert parts > 1


def test_an_agent_approves_the_assembly_s_paged_view_only_once_every_part_was_served(assembly: Built) -> None:
    """The review's regression: the first part names ``view_sha256``, and with the fixture's complete waivers an
    approval of it before any part is retrieved is refused and writes nothing; the same approval once every part
    was served is recorded."""
    expected = prepare(assembly.project.open(), assembly.version)
    assert isinstance(expected, Prepared), expected.message
    with _server(assembly, MINIMUM_BOUND, session="approve-paged") as server:
        answer = server.call("release.prepare", {"version": assembly.version})
        approval = _approval(assembly.version, answer["payload"]["view_sha256"], expected.view)
        before = _pending(assembly)
        early = server.call("release.approve", approval)
        after_early = _pending(assembly)
        payload, parts = _served(server, answer, MINIMUM_BOUND - CHAIN_RESERVE_BYTES)
        approved = server.call("release.approve", approval)

    assert "truncated" in answer and parts > 1
    assert (early["status"], _codes(early)) == ("refused", [VIEW_UNSERVED]), early
    assert "payload" not in early and after_early == before
    assert payload["view_sha256"] == expected.view_sha256
    assert expected.view.failed == [] and len(expected.view.waivable) > 0
    assert (approved["status"], _codes(approved)) == ("ok", []), approved
    assert approved["payload"]["approval"]["view_sha256"] == expected.view_sha256


def _oversized(prepared: Prepared) -> Prepared:
    """``prepared`` with a first check row that covers ``OVERSIZED_COVERS`` pairs of the longest message, larger
    than any part at the least bound, and the digest of that view."""
    row = prepared.view.checks[0]
    pair = ReleasePair.model_validate(
        {
            "milestone": "build",
            "check": "mass_target",
            "subject": "LMP-0001",
            "status": "warn",
            "reasons": [],
            "message": "m" * 4000,
        }
    )
    big = row.model_copy(update={"covers": [*row.covers, *[pair] * OVERSIZED_COVERS]})
    view = prepared.view.model_copy(update={"checks": [big, *prepared.view.checks[1:]]})
    return replace(prepared, view=view, view_sha256=view_digest(view))


def test_a_view_with_a_row_no_part_holds_is_served_lossy_and_isn_t_approved_over_mcp(
    assembly: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row too large for any part is served as an ``envelope.part_unshowable`` stand-in in a lossy part. Every part
    is retrieved, and the approval of that view's digest is still refused, with nothing written. The row is the
    assembly's first check row with pairs added, so prepare and approve both see it."""
    real = view_module.prepare

    def inflated(opened: Opened, version: str) -> Prepared | Any:
        prepared = real(opened, version)
        return _oversized(prepared) if isinstance(prepared, Prepared) else prepared

    monkeypatch.setattr(release_tools, "prepare", inflated)
    monkeypatch.setattr(approve_module, "prepare", inflated)
    expected = inflated(assembly.project.open(), assembly.version)
    assert isinstance(expected, Prepared)
    with _server(assembly, MINIMUM_BOUND, session="approve-lossy") as server:
        answer = server.call("release.prepare", {"version": assembly.version})
        parts = _retrieved(server, answer)
        before = _pending(assembly)
        refused = server.call(
            "release.approve", _approval(assembly.version, expected.view_sha256, expected.view)
        )

    assert answer["payload"]["view_sha256"] == expected.view_sha256
    lossy = [part for part in parts if part["payload"].get("lossy")]
    assert lossy and all(PART_UNSHOWABLE in _codes(part) for part in lossy)
    assert (refused["status"], _codes(refused)) == ("refused", [VIEW_UNSERVED]), refused
    assert "payload" not in refused and _pending(assembly) == before


def test_a_session_that_wasn_t_served_the_view_isn_t_approved_by_the_digest_another_was(
    assembly: Built,
) -> None:
    """Session A retrieves every part of the paged view. Session B, which was served none of it, names the digest A
    was served and complete waivers: refused with nothing written, while A's own approval is recorded."""
    expected = prepare(assembly.project.open(), assembly.version)
    assert isinstance(expected, Prepared), expected.message
    with _server(assembly, MINIMUM_BOUND, session="cross-a") as server:
        answer = server.call("release.prepare", {"version": assembly.version})
        _, parts = _served(server, answer, MINIMUM_BOUND - CHAIN_RESERVE_BYTES)
        approval = _approval(assembly.version, answer["payload"]["view_sha256"], expected.view)
        before = _pending(assembly)
        server.session_id = "cross-b"
        other = server.call("release.approve", approval)
        after_other = _pending(assembly)
        server.session_id = "cross-a"
        served = server.call("release.approve", approval)

    assert parts > 1
    assert (other["status"], _codes(other)) == ("refused", [VIEW_UNSERVED]), other
    assert "payload" not in other and after_other == before
    assert (served["status"], _codes(served)) == ("ok", []), served
    assert served["payload"]["approval"]["view_sha256"] == expected.view_sha256


def test_an_approval_the_ledger_forgot_is_refused_without_blaming_a_refit(
    assembly: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ledger keeps one digest here. Every part is retrieved losslessly, then another digest is marked served to
    the same project and session, so the first falls out. The saved result was never lossy, so the approval is
    refused, with nothing written, and the message doesn't say a refit dropped findings."""
    monkeypatch.setattr(delivered_module, "DIGESTS_MAX", 1)
    expected = prepare(assembly.project.open(), assembly.version)
    assert isinstance(expected, Prepared), expected.message
    with _server(assembly, MINIMUM_BOUND, session="ledger-forgot") as server:
        answer = server.call("release.prepare", {"version": assembly.version})
        _served(server, answer, MINIMUM_BOUND - CHAIN_RESERVE_BYTES)
        context = CallContext(
            project_root=assembly.project.folder,
            session_id="ledger-forgot",
            call_id="call-other",
            benchhand_version="0.0.0",
            surface=Surface.mcp,
        )
        store = process_store()
        store.delivered.mark(context, "release.prepare", "f" * 64)
        found = store.lookup(context, answer["truncated"]["handle"])
        before = _pending(assembly)
        refused = server.call(
            "release.approve", _approval(assembly.version, expected.view_sha256, expected.view)
        )

    assert "truncated" in answer
    assert isinstance(found, PartFound) and found.lossy is False and found.dropped is False
    assert (refused["status"], _codes(refused)) == ("refused", [VIEW_UNSERVED]), refused
    assert "payload" not in refused and _pending(assembly) == before
    message = refused["findings"][0]["message"]
    assert "dropped" not in message and "refit" not in message
    assert "run release.prepare" in message and "retrieve it again" in message


class LateNotes:
    """The real policy step, which also adds ``count`` warnings to each ``release.prepare`` reply, after the cut
    and before the chain measures the final envelope."""

    def __init__(self, real: Step, count: int) -> None:
        self.real = real
        self.count = count

    def inbound(self, call: CallState) -> Envelope | None:
        return self.real.inbound(call)

    def outbound(self, call: CallState) -> None:
        self.real.outbound(call)
        if call.descriptor is not None and call.descriptor.name == "release.prepare":
            for number in range(self.count):
                call.add_finding(
                    RecordFinding.model_validate(
                        {
                            "code": "policy.late_note",
                            "severity": Severity.warning,
                            "subject": f"note-{number:03d}",
                            "message": f"a later note {number:03d} " + "n" * 150,
                        }
                    )
                )

    def commit(self, call: CallState) -> None:
        self.real.commit(call)


@pytest.fixture
def late_notes(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """``LATE_NOTES`` warnings on each ``release.prepare`` reply, or the count a test parametrizes."""
    count = getattr(request, "param", LATE_NOTES)
    real = chain_module._steps_for  # noqa: SLF001 (the one seam a test has to the chain's steps)

    def noisy(slots: ChainSlots, schemas: Mapping[str, ToolSchemas]) -> ChainSteps:
        steps = real(slots, schemas)
        return steps._replace(policy=LateNotes(steps.policy, count))

    monkeypatch.setattr(chain_module, "_steps_for", noisy)


def _late_notes_shown(answer: dict[str, Any]) -> int:
    return sum(1 for each in answer.get("findings", []) if each["code"] == "policy.late_note")


@pytest.mark.usefixtures("late_notes")
def test_an_approval_after_a_refit_dropped_chain_findings_is_refused(assembly: Built) -> None:
    """The assembly's paged first part is cut again when a step adds more warnings than the reserve holds. The
    fallback shows some and counts the rest, which no part holds. Every part is retrieved, and the approval of the
    digest is refused with nothing written."""
    expected = prepare(assembly.project.open(), assembly.version)
    assert isinstance(expected, Prepared), expected.message
    with _server(assembly, MINIMUM_BOUND, session="refit-lossy") as server:
        answer = server.call("release.prepare", {"version": assembly.version})
        parts = _retrieved(server, answer)
        before = _pending(assembly)
        refused = server.call(
            "release.approve", _approval(assembly.version, expected.view_sha256, expected.view)
        )

    assert answer["status"] == "ok" and "payload" not in answer
    assert 0 < _late_notes_shown(answer) < LATE_NOTES and "chain.result.over_bound" in _codes(answer)
    assert parts[0]["payload"]["payload"]["view_sha256"] == expected.view_sha256
    assert all(_codes(part) == [] and "lossy" not in part["payload"] for part in parts)
    assert (refused["status"], _codes(refused)) == ("refused", [VIEW_UNSERVED]), refused
    assert "payload" not in refused and _pending(assembly) == before
    assert "run release.prepare again" in refused["findings"][0]["message"]


@pytest.mark.usefixtures("late_notes")
def test_an_approval_after_a_refit_that_saved_every_chain_finding_is_recorded(single: Built) -> None:
    """The one-part bracket's view fits whole, so the notes make it over the bound for the first time: the cut saves
    it with every note, each part retrieved holds them, and nothing was dropped, so the approval is recorded."""
    expected = prepare(single.project.open(), single.version)
    assert isinstance(expected, Prepared), expected.message
    with _server(single, MINIMUM_BOUND, session="refit-saved") as server:
        answer = server.call("release.prepare", {"version": single.version})
        parts = _retrieved(server, answer)
        approved = server.call(
            "release.approve", _approval(single.version, expected.view_sha256, expected.view)
        )

    assert "truncated" in answer and "chain.result.over_bound" not in _codes(answer)
    assert sum(_late_notes_shown(part) for part in parts) + _late_notes_shown(answer) == LATE_NOTES
    assert (approved["status"], _codes(approved)) == ("ok", []), approved


@pytest.mark.usefixtures("late_notes")
@pytest.mark.parametrize("late_notes", [FEW_LATE_NOTES], indirect=True)
def test_an_approval_after_a_refit_that_kept_every_chain_finding_is_recorded(assembly: Built) -> None:
    """The assembly's paged first part is cut again, but the fallback has room for every note the step added, so
    none is dropped: no part is lossy, and the approval of the digest is recorded."""
    expected = prepare(assembly.project.open(), assembly.version)
    assert isinstance(expected, Prepared), expected.message
    with _server(assembly, MINIMUM_BOUND, session="refit-kept") as server:
        answer = server.call("release.prepare", {"version": assembly.version})
        parts = _retrieved(server, answer)
        approved = server.call(
            "release.approve", _approval(assembly.version, expected.view_sha256, expected.view)
        )

    assert answer["status"] == "ok" and "payload" not in answer
    assert "chain.result.over_bound" in _codes(answer) and _late_notes_shown(answer) == FEW_LATE_NOTES
    assert parts[0]["payload"]["payload"]["view_sha256"] == expected.view_sha256
    assert all(_codes(part) == [] and "lossy" not in part["payload"] for part in parts)
    assert (approved["status"], _codes(approved)) == ("ok", []), approved
    assert approved["payload"]["approval"]["view_sha256"] == expected.view_sha256
