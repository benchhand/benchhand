# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.prepare``'s gate view reaches an agent whole on the ``mcp`` surface, through the shipped chain, for the
lamp's assembly and for a one-part project, the sheet bracket, at the default result bound and at the least one a project may set
(design-v8.7 §5 Release; spec 008, FR-037, FR-039, FR-049; bead ``bhn-06otg``).

Journey J04 found the lamp assembly's view at 17,500 bytes: over the budget, the bound less the chain's reserve,
and with no list its contract marked ``x-bounded``, so the cut had nothing to shorten and ``result.retrieve`` gave
``envelope.part_unshowable`` for the whole view. No agent could read or approve that release. Each reply here is
``ok`` and either fits whole with ``MARGIN_BYTES`` to spare, or comes in parts that join to exactly the view
``prepare`` computes, whose digest is the ``view_sha256`` every part names. The assembly is built with no machine in
the user's library, as J04's host has, and its view at the least bound is over the budget, so its paged form is
what is judged; an approval of the joined view through the chain is then recorded.

About 4 s: two stand-in builds and their calls. PR-justified: it is the one guard that a gate view reaches the
agent who must show it before an approval (O11), and a view that grows past the bound blocks every release of it."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeSettings
from benchhand_contracts.models.release.view_schema import ReleaseView
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES
from benchhand_core.release.view import Prepared, prepare, view_digest
from git_support import CHECKOUT
from kernel.test_attach import _attached, _build
from kernel.test_build_lock import Launching
from project.save_support import World, saved, world
from pydantic_core import to_json
from release.test_release import _volume
from release.test_release_sheet import _bracket

from api.test_build_tools import Server

MINIMUM_BOUND = next(
    item.ge
    for item in EnvelopeSettings.model_fields["result_bound_bytes"].metadata
    if getattr(item, "ge", None) is not None
)
"""The least bound a project may set, 16,384 bytes."""
MARGIN_BYTES = 1024
"""The room a view sent whole keeps under the budget for a longer version, message or path."""
MAX_PARTS = 64
"""More parts than any view here needs: a retrieve loop that never ends fails instead."""
STEPS = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-steps"


@dataclass(frozen=True)
class Built:
    project: World
    version: str
    tmp_path: Path


def _built(tmp_path: Path) -> Built:
    """The lamp's assembly with no machine in the user's library, as J04's host has, saved, built on the stand-in
    kernel and attached."""
    project = world(tmp_path, source=STEPS)
    (project.library / "machines.toml").write_bytes(b"")
    version = saved(project.save("the release")).version
    _attached(project, _build(project, version, Launching(tamper=_volume)))
    return Built(project, version, tmp_path)


@pytest.fixture(scope="module")
def assembly(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _built(tmp_path_factory.mktemp("assembly"))


@pytest.fixture(scope="module")
def single(tmp_path_factory: pytest.TempPathFactory) -> Built:
    tmp_path = tmp_path_factory.mktemp("single")
    project, version, _ = _bracket(tmp_path, "bracket-coupon")
    return Built(project, version, tmp_path)


@contextmanager
def _server(built: Built, bound: int) -> Iterator[Server]:
    server = Server(built.tmp_path, built.project.folder, built.version, result_bound=bound).start()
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


def _served(server: Server, answer: dict[str, Any], budget: int) -> tuple[dict[str, Any], int]:
    """The payload the chain served for the ``release.prepare`` ``answer``, joined from every part, and how many
    parts it took. A whole reply keeps the margin; each part is ok, lossless and names the same digest."""
    assert (answer["status"], _codes(answer)) == ("ok", []), answer
    payload = answer["payload"]
    if "truncated" not in answer:
        assert len(to_json(answer)) <= budget - MARGIN_BYTES
        return payload, 1
    handle = answer["truncated"]["handle"]
    for parts in range(2, MAX_PARTS):
        part = server.call("result.retrieve", {"handle": handle})
        assert (part["status"], _codes(part)) == ("ok", []), part
        body = part["payload"]
        assert ("lossy", body["whole_status"]) not in body.items() and body["whole_status"] == "ok", body
        sliced = body["payload"]
        assert sliced["view_sha256"] == payload["view_sha256"]
        _join(payload["view"], sliced["view"])
        if "truncated" not in part:
            return payload, parts
        handle = part["truncated"]["handle"]
    raise AssertionError(f"more than {MAX_PARTS} parts")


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


def test_an_agent_approves_the_assembly_s_paged_view_by_the_digest_it_was_served(assembly: Built) -> None:
    with _server(assembly, MINIMUM_BOUND) as server:
        answer = server.call("release.prepare", {"version": assembly.version})
        payload, parts = _served(server, answer, MINIMUM_BOUND - CHAIN_RESERVE_BYTES)
        view = payload["view"]
        waivers = [
            {
                "check": each["check"],
                "subject": each["subject"],
                "reason": f"accepted for the prototype: {each['check']}",
            }
            for each in view["waivable"]
        ]
        approved = server.call(
            "release.approve",
            {
                "version": assembly.version,
                "view_sha256": payload["view_sha256"],
                "by": "Sjors",
                "channel": "chat",
                "quote": "Release it with those waivers",
                "waivers": waivers,
            },
        )

    assert parts > 1
    assert view["failed"] == [] and len(view["waivable"]) > 0
    assert (approved["status"], _codes(approved)) == ("ok", []), approved
    assert approved["payload"]["approval"]["view_sha256"] == payload["view_sha256"]
