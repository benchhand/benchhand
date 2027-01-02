# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where the owner's rc.11 walkthrough saw a tool let an agent go wrong, or report a status that misled, through the
server over stdio (beads bhn-2dij7, bhn-4qttp, bhn-dkzc5, bhn-izxe2, bhn-9rd01).

Each case runs on the server ``benchhand mcp`` builds, on a copy of ``tests/fixtures/lamp-fdm``, and reads the
envelope's structured fields: status, finding codes, next actions, payload. A test sends through the client's ``ask``
where it checks a refusal, and through its ``call`` where it stands for an agent whose user said yes to an ``init``."""

from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import build_edge
from benchhand_core.tools import project_open
from test_server_stdio import LAMP_FDM, Client, host

ULID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
TOKEN = re.compile(r"[0-9a-f]{32}")
DECISION = {"title": "Pick PETG", "body": "Why.\n", "status": "proposed"}


def _codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope.get("findings", [])]


@pytest.fixture
def lamp(tmp_path: Path) -> Path:
    """A copy of the lamp, which holds a benchhand.toml with no project id yet."""
    copy = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, copy)
    return copy.resolve()


@pytest.fixture
def unbound(tmp_path: Path) -> Iterator[Client]:
    """A server started in a folder that holds no project."""
    work = tmp_path / "work"
    work.mkdir()
    client = Client(build_edge(None, host(work, tmp_path), server=True))
    yield client
    client.end_input()


@pytest.fixture
def bound(tmp_path: Path, lamp: Path) -> Iterator[Client]:
    """A server started in the lamp, with the project created."""
    client = Client(build_edge(lamp, host(lamp, tmp_path), server=True))
    assert client.call("project.open", {"init": True})["status"] == "ok"
    yield client
    client.end_input()


# bhn-2dij7


def test_project_open_with_no_folder_in_an_unbound_session_is_refused_not_ok(unbound: Client) -> None:
    envelope = unbound.ask("project.open", {})

    assert (envelope["status"], _codes(envelope)) == ("refused", ["project.not_bound"])
    assert "payload" not in envelope
    [action] = envelope["next_actions"]
    assert (action["tool"], action["needs_user"]) == ("project.open", True)


def test_project_open_with_no_folder_in_a_bound_session_reports_the_project(
    bound: Client, lamp: Path
) -> None:
    envelope = bound.ask("project.open", {})

    assert envelope["status"] == "ok"
    assert envelope["payload"]["root"] == str(lamp)


def test_the_served_no_project_guide_names_the_refusal_and_the_confirmation_the_tool_gives(
    unbound: Client,
) -> None:
    """The guide a session with no project is served names the server's own refusal and its confirmation argument,
    as the contracts name them."""
    steps = unbound.call("flow.guide", {})["payload"]["steps"]

    assert "`project.not_bound`" in steps
    assert "`init_confirmation`" in steps


# bhn-4qttp


def test_init_in_a_folder_with_no_project_is_refused_until_the_refusals_token_comes_back(
    unbound: Client, lamp: Path
) -> None:
    refused = unbound.ask("project.open", {"folder": str(lamp), "init": True})

    assert (refused["status"], _codes(refused)) == ("refused", ["project.init_unconfirmed"])
    assert 'id = "' not in (lamp / "benchhand.toml").read_text(encoding="utf-8")
    [action] = refused["next_actions"]
    assert (action["tool"], action["needs_user"]) == ("project.open", True)
    assert action["arguments"]["folder"] == str(lamp)
    assert action["arguments"]["init"] is True
    assert TOKEN.fullmatch(action["arguments"]["init_confirmation"])

    opened = unbound.ask("project.open", action["arguments"])

    assert opened["status"] == "ok"
    assert 'id = "' in (lamp / "benchhand.toml").read_text(encoding="utf-8")


def test_the_not_found_refusal_of_an_open_without_init_carries_the_token_of_its_folder(
    unbound: Client, lamp: Path
) -> None:
    refused = unbound.ask("project.open", {"folder": str(lamp)})

    assert _codes(refused) == ["project.not_found"]
    [action] = refused["next_actions"]
    assert TOKEN.fullmatch(action["arguments"]["init_confirmation"])
    assert unbound.ask("project.open", action["arguments"])["status"] == "ok"


def test_a_guessed_token_and_another_folders_token_create_nothing(
    unbound: Client, lamp: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    [elsewhere] = unbound.ask("project.open", {"folder": str(other), "init": True})["next_actions"]

    guessed = unbound.ask("project.open", {"folder": str(lamp), "init": True, "init_confirmation": "0" * 32})
    borrowed = unbound.ask(
        "project.open",
        {"folder": str(lamp), "init": True, "init_confirmation": elsewhere["arguments"]["init_confirmation"]},
    )

    assert [_codes(guessed), _codes(borrowed)] == [["project.init_unconfirmed"]] * 2
    assert 'id = "' not in (lamp / "benchhand.toml").read_text(encoding="utf-8")


def test_init_in_a_folder_that_holds_a_project_needs_no_token(bound: Client, lamp: Path) -> None:
    again = bound.ask("project.open", {"folder": str(lamp), "init": True})

    assert again["status"] == "ok"


def test_an_init_whose_folder_lost_its_project_after_the_check_creates_nothing_without_the_token(
    unbound: Client, lamp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor removes the project id between the check that the folder holds a project and the open: the open,
    not the check, is where the confirmation counts, so nothing is created."""
    monkeypatch.setattr(
        project_open, "inspect_project", lambda _folder: object()
    )  # held a project when checked

    refused = unbound.ask("project.open", {"folder": str(lamp), "init": True})

    assert (refused["status"], _codes(refused)) == ("refused", ["project.not_found"])
    assert 'id = "' not in (lamp / "benchhand.toml").read_text(encoding="utf-8")
    [action] = refused["next_actions"]
    assert (action["needs_user"], TOKEN.fullmatch(action["arguments"]["init_confirmation"]) is not None) == (
        True,
        True,
    )


# bhn-dkzc5


def test_an_approval_of_the_digest_a_write_returned_is_refused_until_record_read_returned_it(
    bound: Client,
) -> None:
    written = bound.call("record.write_decision", DECISION)["payload"]

    refused = bound.call(
        "record.approve_decision", _approval(written["decision"], written["decision_sha256"])
    )

    assert (refused["status"], _codes(refused)) == ("refused", ["decision.unread"])
    [action] = refused["next_actions"]
    assert action["tool"] == "record.read"
    read = bound.call("record.read", {"path": written["path"]})["payload"]
    accepted = bound.call("record.approve_decision", _approval(written["decision"], read["decision_sha256"]))
    assert (accepted["status"], accepted["payload"]["status"]) == ("ok", "accepted")


def test_an_approval_of_a_decision_read_only_in_pages_is_refused_and_writes_nothing(
    bound: Client, lamp: Path
) -> None:
    """A read past the result bound gives a page of the decision's text, which names the whole file's digest: the
    page delivers no digest to approve, though the write's reply named the same one, and neither does the page
    that ends the file."""
    long = {**DECISION, "body": "x" * (24 * 1024) + "\n"}
    written = bound.call("record.write_decision", long)["payload"]
    first = bound.call("record.read", {"path": written["path"]})["payload"]
    last = bound.call("record.read", {"path": written["path"], "offset": first["next_offset"]})["payload"]
    before = (lamp / written["path"]).read_bytes()

    refused = bound.call(
        "record.approve_decision", _approval(written["decision"], written["decision_sha256"])
    )

    assert "next_offset" in first and "next_offset" not in last, "the read didn't come in pages"
    assert (refused["status"], _codes(refused)) == ("refused", ["decision.unread"])
    assert (lamp / written["path"]).read_bytes() == before


def test_an_approval_of_a_digest_read_before_an_edit_is_stale_and_points_at_record_read(
    bound: Client, lamp: Path
) -> None:
    written = bound.call("record.write_decision", DECISION)["payload"]
    served = bound.call("record.read", {"path": written["path"]})["payload"]["decision_sha256"]
    file = lamp / written["path"]
    file.write_text(file.read_text(encoding="utf-8") + "An edit.\n", encoding="utf-8")
    edited = file.read_bytes()

    refused = bound.call("record.approve_decision", _approval(written["decision"], served))

    assert (refused["status"], _codes(refused)) == ("refused", ["decision.stale"])
    assert [action["tool"] for action in refused["next_actions"]] == ["record.read"]
    assert file.read_bytes() == edited


def test_a_retry_of_an_approval_that_finished_returns_its_reply_on_a_server_that_read_nothing(
    tmp_path: Path, lamp: Path, bound: Client
) -> None:
    """A retry after the server restarted, or in another client, has no read behind it, but the approval it retries
    was committed: the stored reply comes back rather than decision.unread."""
    written = bound.call("record.write_decision", DECISION)["payload"]
    read = bound.call("record.read", {"path": written["path"]})["payload"]
    approval = {
        **_approval(written["decision"], read["decision_sha256"]),
        "op_id": "01JFZ8Q4K2M7N3P5R6S8T9V0WY",
    }
    first = bound.call("record.approve_decision", approval)
    restarted = Client(build_edge(lamp, host(lamp, tmp_path), server=True))
    try:
        again = restarted.call("record.approve_decision", approval)
    finally:
        restarted.end_input()

    assert (first["status"], again["status"]) == ("ok", "ok")
    assert again["payload"] == first["payload"]


def _approval(decision: str, digest: str) -> dict[str, Any]:
    return {
        "id": decision,
        "decision_sha256": digest,
        "status": "accepted",
        "by": "The owner",
        "channel": "chat",
        "quote": "Yes, PETG",
    }


# bhn-izxe2


def test_env_doctor_lists_the_fea_solver_as_an_unassessed_optional_check_not_a_required_skip(
    unbound: Client,
) -> None:
    envelope = unbound.call("env.doctor", {})

    [fea] = [check for check in envelope["payload"]["checks"] if check["id"] == "fea.solver"]
    assert (fea["status"], fea["required"]) == ("skip", False)
    assert "a pass doesn't say a strength simulation can run" in fea["reason"]


# bhn-9rd01


def test_a_retry_with_the_op_id_the_server_made_returns_the_first_reply(bound: Client) -> None:
    first = bound.call("record.write_decision", DECISION)

    again = bound.call("record.write_decision", {**DECISION, "op_id": first["op_id"]})

    assert (first["status"], ULID.fullmatch(first["op_id"]) is not None) == ("ok", True)
    assert (again["op_id"], again["payload"]) == (first["op_id"], first["payload"])


def test_the_same_write_sent_twice_without_an_op_id_makes_two_decisions(bound: Client) -> None:
    """A call without an op_id isn't safe to retry, which the listed hints say (see below)."""
    first = bound.call("record.write_decision", DECISION)
    second = bound.call("record.write_decision", DECISION)

    assert (first["status"], second["status"]) == ("ok", "ok")
    assert first["op_id"] != second["op_id"]
    assert first["payload"]["decision"] != second["payload"]["decision"]


def test_a_write_with_an_op_id_reports_the_one_it_gave(bound: Client) -> None:
    op_id = "01JFZ8Q4K2M7N3P5R6S8T9V0WX"

    written = bound.call("record.write_decision", {**DECISION, "op_id": op_id})

    assert written["op_id"] == op_id


def test_a_retry_of_an_advance_that_moved_the_stage_returns_its_first_reply(bound: Client) -> None:
    first = bound.call("flow.advance", {"to": "intent"})

    again = bound.call("flow.advance", {"to": "intent", "op_id": first["op_id"]})

    assert (first["status"], first["payload"]["from"], first["payload"]["stage"]) == (
        "ok",
        "ground",
        "intent",
    )
    assert (again["status"], again["op_id"]) == ("ok", first["op_id"])
    assert (again["payload"], _codes(again)) == (first["payload"], _codes(first))


def test_a_refused_advance_reports_the_op_id_it_ran_on_and_stores_no_reply(bound: Client) -> None:
    refused = bound.call("flow.advance", {"to": "specify"})

    assert (refused["status"], _codes(refused)) == ("refused", ["flow.no_transition"])
    assert ULID.fullmatch(refused["op_id"])
    moved = bound.call("flow.advance", {"to": "intent", "op_id": refused["op_id"]})
    assert moved["status"] == "ok"


def test_a_save_without_an_op_id_makes_a_version(bound: Client) -> None:
    saved = bound.call("version.save", {"message": "The lamp"})

    assert (saved["status"], ULID.fullmatch(saved["op_id"]) is not None) == ("ok", True)


OP_ID_TOOLS = frozenset(
    {
        "flow.advance",
        "flow.loop_back",
        "record.approve_decision",
        "record.write_decision",
        "record.write_exploration",
        "version.restore",
        "version.save",
    }
)
"""The write tools that take an op_id, and make one when a call leaves it out."""


def test_every_tool_that_takes_an_op_id_lists_it_optional_and_claims_no_idempotence(unbound: Client) -> None:
    listed = unbound.request("tools/list", {})["result"]["tools"]

    taking = {each["name"]: each for each in listed if "op_id" in each["inputSchema"].get("properties", {})}
    assert set(taking) == OP_ID_TOOLS
    for name, tool in taking.items():
        assert "op_id" not in tool["inputSchema"].get("required", []), name
        assert tool["annotations"]["idempotentHint"] is False, name
