# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.prepare`` over the shipped chain on the ``mcp`` surface, on a built lamp whose decisions record a review
(the owner's rc.11 walkthrough, observer pass 6).

- bhn-q0dy6: findings were marked accepted as open without the owner, and others had no disposition, and the release
  was prepared all the same. It is refused now with ``release.findings_open``, naming each, until every finding has
  a disposition and each accepted risk names the user's acceptance.
- bhn-i7kb7: the stage stayed at ``concept`` through the release. A prepare before the ``release`` stage warns with
  ``project.stage_behind`` and names ``flow.advance``.

The decisions are written through ``record.write_decision`` and approved through ``record.approve_decision``, then
saved and built on the stand-in kernel. About 5 s a build."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from benchhand_core.project.ulid import new_ulid
from kernel.test_attach import _attached, _build
from kernel.test_build_lock import Launching
from project.save_support import World, saved, world
from release.test_release import _volume

from api.test_build_tools import Server

FINDINGS_OPEN = "release.findings_open"
STAGE_BEHIND = "project.stage_behind"


@contextmanager
def _served(tmp_path: Path, project: World) -> Iterator[Server]:
    server = Server(tmp_path, project.folder, "").start()
    try:
        yield server
    finally:
        server.close()


def _ok(server: Server, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    answer = server.call(tool, arguments)
    assert answer["status"] == "ok", answer
    return answer


def _decision(server: Server, title: str, **lists: Any) -> dict[str, Any]:
    return _ok(
        server, "record.write_decision", {"op_id": new_ulid(), "title": title, "body": "Why.\n", **lists}
    )


def _review(server: Server) -> None:
    """DR-001, the mechanical review with three findings, and DR-002, the dispositions the walkthrough's agent wrote:
    one resolved, one accepted as a risk without asking, and one left out."""
    _decision(server, "Mechanical review", findings=["M0100-01", "M0100-02", "M0100-03"])
    _decision(
        server,
        "Dispositions of the mechanical review",
        dispositions=[
            {"finding": "M0100-01", "disposition": "accepted_risk"},
            {"finding": "M0100-02", "disposition": "resolved"},
        ],
    )


def _built(tmp_path: Path, project: World) -> str:
    version = saved(project.save("the reviewed lamp")).version
    _attached(project, _build(project, version, Launching(tamper=_volume)))
    return version


def _codes(answer: dict[str, Any]) -> list[str]:
    return [each["code"] for each in answer.get("findings", [])]


def test_a_finding_with_no_disposition_or_an_acceptance_without_the_user_refuses_the_release(
    tmp_path: Path,
) -> None:
    project = world(tmp_path, lamp=True)
    with _served(tmp_path, project) as server:
        _review(server)
    version = _built(tmp_path, project)

    with _served(tmp_path, project) as server:
        prepared = server.call("release.prepare", {"version": version})

    assert (prepared["status"], _codes(prepared)) == ("refused", [FINDINGS_OPEN]), prepared
    message = prepared["findings"][0]["message"]
    assert "M0100-03 (DR-001) has no disposition" in message
    assert "M0100-01 (DR-001) is accepted as a risk in DR-002, which the user hasn't accepted" in message
    assert "M0100-02" not in message
    assert [action["tool"] for action in prepared["next_actions"]] == ["release.prepare"]


def test_every_finding_answered_and_the_risk_accepted_by_the_user_lets_the_release_be_prepared(
    tmp_path: Path,
) -> None:
    project = world(tmp_path, lamp=True)
    with _served(tmp_path, project) as server:
        _review(server)
        accepted = _decision(
            server,
            "Accept the grip risk until a printed test",
            dispositions=[{"finding": "M0100-01", "disposition": "accepted_risk"}],
        )
        _decision(
            server,
            "Decline the third finding",
            dispositions=[{"finding": "M0100-03", "disposition": "declined"}],
        )
        _ok(
            server,
            "record.approve_decision",
            {
                "op_id": new_ulid(),
                "id": accepted["payload"]["decision"],
                "decision_sha256": accepted["payload"]["decision_sha256"],
                "status": "accepted",
                "by": "The owner",
                "channel": "chat",
                "quote": "Yes, accept the grip risk until the printed test",
            },
        )
    version = _built(tmp_path, project)

    with _served(tmp_path, project) as server:
        prepared = server.call("release.prepare", {"version": version})

    assert prepared["status"] == "ok", prepared
    assert FINDINGS_OPEN not in _codes(prepared)
    # bhn-i7kb7: the lamp is still at its first stage, so the release is ahead of the flow record.
    [behind] = [each for each in prepared["findings"] if each["code"] == STAGE_BEHIND]
    assert behind["severity"] == "warning"
    assert "no restart" in behind["message"]
    assert "flow.advance" in behind["action"]
    assert "flow.advance" in [action["tool"] for action in prepared["next_actions"]]
