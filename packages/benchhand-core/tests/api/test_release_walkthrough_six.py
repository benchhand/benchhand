# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.prepare`` over the shipped chain on the ``mcp`` surface, on a built lamp whose decisions record a review
(the owner's rc.11 walkthrough, observer pass 6).

- bhn-q0dy6: findings were marked accepted as open without the owner, and others had no disposition, and the release
  was prepared all the same. ``release.approve`` refuses it now with ``release.findings_open``, naming each finding
  with no disposition the user accepted, and ``release.prepare`` shows the same as a warning beside the gate view.
  PR #1820's review named the holes: a proposed disposition, an unrelated accepted decision, a conflicting answer and
  a proposed supersession each cleared a finding.
- bhn-i7kb7: the stage stayed at ``concept`` through the release. A prepare before the ``release`` stage warns with
  ``project.stage_behind`` and names ``flow.advance``.

The decisions are written through ``record.write_decision`` and approved through ``record.approve_decision``, then
saved and built on the stand-in kernel, once: the one build carries every case, the owner's confirmation of one
disposition the positive control. Each branch of the check is a committed-tree case in
``release/test_release_findings.py``, with no build."""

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
    """Write a decision, then read it through ``record.read``, as the user reads it before an approval: over MCP an
    approval takes only a digest that a read delivered (bead bhn-dkzc5)."""
    written = _ok(
        server, "record.write_decision", {"op_id": new_ulid(), "title": title, "body": "Why.\n", **lists}
    )
    _ok(server, "record.read", {"path": written["payload"]["path"]})
    return written


def _approve(server: Server, written: dict[str, Any], quote: str) -> None:
    _ok(
        server,
        "record.approve_decision",
        {
            "op_id": new_ulid(),
            "id": written["payload"]["decision"],
            "decision_sha256": written["payload"]["decision_sha256"],
            "status": "accepted",
            "by": "The owner",
            "channel": "chat",
            "quote": quote,
        },
    )


def _review(server: Server) -> None:
    """DR-001, the mechanical review with six findings, DR-002, a second review that a proposed DR-003 supersedes,
    and the dispositions: M-01 accepted as a risk by the owner, the positive control; M-02 resolved and M-03
    declined in proposed decisions; M-04 a proposed risk beside an unrelated decision the owner accepted; M-05
    resolved with the owner and accepted as a risk without; M-06 left out; M-07 in the superseded review."""
    _decision(server, "Mechanical review", findings=["M-01", "M-02", "M-03", "M-04", "M-05", "M-06"])
    _decision(server, "Second review", findings=["M-07"])
    _decision(server, "Drop the second review", supersedes=["DR-002"])
    risk = _decision(
        server, "Accept the grip risk", dispositions=[{"finding": "M-01", "disposition": "accepted_risk"}]
    )
    _approve(server, risk, "Yes, accept the grip risk until the printed test")
    _decision(
        server,
        "Dispositions the agent wrote",
        dispositions=[
            {"finding": "M-02", "disposition": "resolved"},
            {"finding": "M-03", "disposition": "declined"},
            {"finding": "M-04", "disposition": "accepted_risk"},
            {"finding": "M-05", "disposition": "accepted_risk"},
        ],
    )
    unrelated = _decision(server, "Use PETG for the shade")
    _approve(server, unrelated, "Yes, PETG")
    fixed = _decision(
        server, "The wall is fixed", dispositions=[{"finding": "M-05", "disposition": "resolved"}]
    )
    _approve(server, fixed, "Yes, the wall is fixed in this version")


def _built(tmp_path: Path, project: World) -> str:
    version = saved(project.save("the reviewed lamp")).version
    _attached(project, _build(project, version, Launching(tamper=_volume)))
    return version


def _codes(answer: dict[str, Any]) -> list[str]:
    return [each["code"] for each in answer.get("findings", [])]


def test_a_finding_without_an_answer_the_user_accepted_shows_on_prepare_and_refuses_the_approval(
    tmp_path: Path,
) -> None:
    project = world(tmp_path, lamp=True)
    with _served(tmp_path, project) as server:
        _review(server)
    version = _built(tmp_path, project)

    with _served(tmp_path, project) as server:
        prepared = server.call("release.prepare", {"version": version})
        approved = server.call(
            "release.approve",
            {
                "version": version,
                "view_sha256": prepared["payload"]["view_sha256"],
                "by": "The owner",
                "channel": "chat",
                "quote": "Release it",
                "waivers": [],
            },
        )

    assert prepared["status"] == "ok", prepared
    [shown] = [each for each in prepared["findings"] if each["code"] == FINDINGS_OPEN]
    assert shown["severity"] == "warning"
    assert (approved["status"], _codes(approved)) == ("refused", [FINDINGS_OPEN]), approved
    for message in (shown["message"], approved["findings"][0]["message"]):
        assert "M-01" not in message  # the owner confirmed that exact disposition
        assert "M-02 (DR-001) is resolved in DR-005, which the user hasn't accepted" in message
        assert "M-03 (DR-001) is declined in DR-005, which the user hasn't accepted" in message
        assert "M-04 (DR-001) is accepted as a risk in DR-005, which the user hasn't accepted" in message
        assert "M-05 (DR-001) has dispositions that differ" in message
        assert "M-06 (DR-001) has no disposition" in message
        assert "M-07 (DR-002) has no disposition" in message
    # bhn-i7kb7: the lamp is still at its first stage, so the release is ahead of the flow record.
    [behind] = [each for each in prepared["findings"] if each["code"] == STAGE_BEHIND]
    assert behind["severity"] == "warning"
    assert "no restart" in behind["message"]
    assert "flow.advance" in behind["action"]
    assert "flow.advance" in [action["tool"] for action in prepared["next_actions"]]
