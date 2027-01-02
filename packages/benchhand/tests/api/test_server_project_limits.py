# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The limits a server resolves when ``project.open`` binds its project (spec 009, FR-072; bead bhn-04j49).

A server started in a folder with no project resolves the user's file and ``--limit`` at start. Once ``project.open``
binds a project, the calls on it run under that project's limits too, as those of a server started on the project do:
the argument bound, the result bound and the audit rotation. A project whose file sets a limit to a value that can't
be applied has each call refused with the resolver's own finding until the file is fixed. Each case asserts the
envelope's status and codes, never a message."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import build_edge
from benchhand.server.serve import bound_value
from test_project_session import ROOTS, RootsClient, Script
from test_server_stdio import LAMP_FDM, Client, host, tree

pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")

PART = "parts/LMP-0001/part.toml"
TOO_LARGE = "chain.validation.arguments_too_large"
OUT_OF_RANGE = "settings.limit_out_of_range"
RETIRED_KEY = "settings.retired_key"


def _codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope.get("findings", [])]


def _project(tmp_path: Path, limits: str) -> Path:
    """A copy of the lamp whose benchhand.toml holds ``limits`` first."""
    copy = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, copy)
    settings = copy / "benchhand.toml"
    settings.write_text(limits + settings.read_text(encoding="utf-8"), encoding="utf-8")
    return copy.resolve()


def _unbound(tmp_path: Path, cli: dict[str, int] | None = None) -> Client:
    """A server started in a folder that holds no project, with the user's files and ``--limit`` of the test's own."""
    work = tmp_path / "work"
    work.mkdir()
    return Client(build_edge(None, host(work, tmp_path), cli, server=True))


def _edit(client: Client, size: int) -> dict[str, Any]:
    """``record.edit`` of the lamp's part file to a text of ``size`` characters, with a start that names nothing: the
    chain's argument bound is what is asked, so the call is refused for it or goes on to the tool."""
    return client.call("record.edit", {"path": PART, "start": "0" * 64, "text": "x" * size})


def test_a_project_bound_after_start_holds_the_calls_to_its_argument_bound(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[chain]\nmax_arguments_bytes = 4096\n\n")
    client = _unbound(tmp_path)

    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    edit = _edit(client, 5000)
    client.end_input()

    assert opened["status"] == "ok"
    assert TOO_LARGE in _codes(edit)


def test_the_doctor_of_a_project_bound_after_start_reports_its_limit_and_does_not_say_no_file_was_read(
    tmp_path: Path,
) -> None:
    """PR #1681 review, P0: the config check counted only the files read at start, so a server that started outside a
    project and read the project's ``benchhand.toml`` at ``project.open`` said no file was read, beside the limit the
    file set."""
    lamp = _project(tmp_path, "[chain]\nmax_arguments_bytes = 4096\n\n")
    client = _unbound(tmp_path)

    before = client.call("env.doctor", {})
    client.call("project.open", {"folder": str(lamp), "init": True})
    after = client.call("env.doctor", {})
    client.end_input()

    def config(envelope: dict[str, Any]) -> dict[str, Any]:
        return next(check for check in envelope["payload"]["checks"] if check["id"] == "config")

    facts = {fact["name"]: fact["value"] for fact in config(after)["facts"]}
    assert facts["chain.max_arguments_bytes"].startswith("4096 (project")
    assert config(after).get("reason") is None  # the project's file was read
    assert config(before).get("reason") is not None  # and before it, none was


def test_a_server_started_with_project_holds_the_same_bound(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[chain]\nmax_arguments_bytes = 4096\n\n")
    client = Client(
        build_edge(lamp, host(tmp_path, tmp_path), server=True)
    )  # started on the project: --project

    client.call("project.open", {"init": True})
    edit = _edit(client, 5000)
    client.end_input()

    assert TOO_LARGE in _codes(edit)


def test_a_limit_flag_wins_over_the_bound_projects_file(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[chain]\nmax_arguments_bytes = 4096\n\n")
    client = _unbound(tmp_path, {"chain.max_arguments_bytes": 65536})

    client.call("project.open", {"folder": str(lamp), "init": True})
    edit = _edit(client, 5000)
    client.end_input()

    assert TOO_LARGE not in _codes(edit)


def test_a_project_bound_after_start_cuts_a_result_at_its_own_bound(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[envelope]\nresult_bound_bytes = 16384\n\n")
    # 14,400 bytes, 15,300 as JSON: inside the default result bound's 17,952 and over the project's 14,336
    (lamp / "notes.txt").write_text("a line of notes\n" * 900, encoding="utf-8")
    client = _unbound(tmp_path)

    client.call("project.open", {"folder": str(lamp), "init": True})
    read = client.call("record.read", {"path": "notes.txt"})
    client.end_input()

    assert read["status"] == "ok"
    assert "next_offset" in read["payload"]  # record.read pages its text to the project's bound (bhn-j971k)
    assert len(json.dumps(read, ensure_ascii=False, separators=(",", ":")).encode()) <= 16384


def test_a_project_bound_after_start_rotates_its_audit_at_its_own_size(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[audit]\nrotate_bytes = 3000\n\n")
    client = _unbound(tmp_path)

    client.call("project.open", {"folder": str(lamp), "init": True})
    for _ in range(8):
        client.call("record.read", {"path": PART})
    client.end_input()

    files = sorted(path.name for path in (lamp / ".benchhand" / "logs" / "audit").glob("*.jsonl"))
    assert len(files) > 1, files


def test_an_edit_after_the_bind_changes_nothing_the_binding_published(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "")
    client = _unbound(tmp_path)
    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    settings = lamp / "benchhand.toml"
    good = settings.read_text(encoding="utf-8")
    # after the bind, before the next call: neither a value that can't be applied nor a lower bound takes effect
    settings.write_text("[chain]\nmax_arguments_bytes = 0\n\n" + good, encoding="utf-8")
    read = client.call("record.read", {"path": PART})
    settings.write_text("[chain]\nmax_arguments_bytes = 4096\n\n" + good, encoding="utf-8")
    edit = _edit(client, 5000)
    client.end_input()

    assert opened["status"] == "ok"
    assert read["status"] == "ok", _codes(read)
    assert TOO_LARGE not in _codes(edit)


def test_an_open_whose_limit_is_out_of_range_binds_nothing_writes_nothing_and_a_valid_project_then_binds(
    tmp_path: Path,
) -> None:
    bad = _project(tmp_path, "[chain]\nmax_arguments_bytes = 16777217\n\n")
    before = tree(bad)
    good = _project(tmp_path / "b", "")
    client = _unbound(tmp_path)

    refused = client.call("project.open", {"folder": str(bad), "init": True})
    unbound = client.call("project.open", {})
    opened = client.call("project.open", {"folder": str(good), "init": True})
    client.end_input()

    assert (refused["status"], _codes(refused)) == ("error", [OUT_OF_RANGE])
    assert tree(bad) == before
    assert not (bad / ".benchhand").exists()
    assert _codes(unbound) == ["project.not_bound"]
    assert opened["status"] == "ok", _codes(opened)
    assert opened["payload"]["root"] == str(good)


RETIRED = (
    "flow.escalate_after_attempts",
    "flow.max_view_packets",
)
"""The two keys nothing reads, retired with a warning (bead bhn-04j49)."""


def _retired(tmp_path: Path, key: str) -> Path:
    """A lamp whose benchhand.toml sets ``key`` and, beside it, a lower argument bound that still applies."""
    table, name = key.split(".")
    return _project(tmp_path, f"[chain]\nmax_arguments_bytes = 4096\n\n[{table}]\n{name} = 1\n\n")


def _retired_finding(envelope: dict[str, Any], key: str) -> list[dict[str, Any]]:
    pointer = "/" + key.replace(".", "/")
    return [
        each
        for each in envelope.get("findings", [])
        if each["code"] == RETIRED_KEY and each.get("pointer") == pointer
    ]


@pytest.mark.parametrize("key", RETIRED)
def test_an_open_of_a_project_with_a_retired_key_binds_with_its_warning_and_keeps_the_other_limits(
    tmp_path: Path, key: str
) -> None:
    lamp = _retired(tmp_path, key)
    client = _unbound(tmp_path)

    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    edit = _edit(client, 5000)
    client.end_input()

    assert opened["status"] == "ok", _codes(opened)
    assert _retired_finding(opened, key)
    assert TOO_LARGE in _codes(edit)


@pytest.mark.parametrize("key", RETIRED)
def test_env_doctor_of_a_root_bound_server_reports_the_retired_key_of_the_bound_projects_file(
    tmp_path: Path, key: str
) -> None:
    lamp = _retired(tmp_path, key)
    work = tmp_path / "work"
    work.mkdir()
    edge = build_edge(None, host(work, tmp_path), server=True)
    client = RootsClient(edge, Script(capabilities=ROOTS, answers=[[lamp.as_uri()]]))
    try:
        doctor = client.call("env.doctor", {})
        edit = client.call("record.edit", {"path": PART, "start": "0" * 64, "text": "x" * 5000})
    finally:
        client.end_input()
        edge.close()

    config = next(check for check in doctor["payload"]["checks"] if check["id"] == "config")
    facts = {fact["name"]: fact["value"] for fact in config.get("facts", [])}
    assert config["status"] == "warn"
    assert (facts.get("code"), facts.get("pointer")) == (RETIRED_KEY, "/" + key.replace(".", "/"))
    assert facts.get("chain.max_arguments_bytes") == "4096 (project, benchhand.toml)"
    assert TOO_LARGE in _codes(edit)


def test_a_client_root_whose_limit_is_out_of_range_leaves_the_session_unbound(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[chain]\nmax_arguments_bytes = 16777217\n\n")
    work = tmp_path / "work"
    work.mkdir()
    edge = build_edge(None, host(work, tmp_path), server=True)
    client = RootsClient(edge, Script(capabilities=ROOTS, answers=[[lamp.as_uri()]]))
    try:
        reported = client.call("project.open", {})
        refused = client.call("project.open", {"folder": str(lamp), "init": True})
    finally:
        client.end_input()
        edge.close()

    assert _codes(reported) == ["project.not_bound"]
    assert (refused["status"], _codes(refused)) == ("error", [OUT_OF_RANGE])


def _edit_request(client: Client, size: int) -> dict[str, Any]:
    """The JSON-RPC reply to a ``record.edit`` of ``size`` characters, refused at the transport or answered."""
    arguments = {"path": PART, "start": "0" * 64, "text": "x" * size}
    return client.request("tools/call", {"name": "record.edit", "arguments": arguments})


def test_a_bound_project_that_lowers_the_request_bound_has_a_larger_request_refused_at_the_transport(
    tmp_path: Path,
) -> None:
    lamp = _project(
        tmp_path, "[server]\nmax_request_bytes = 1048576\n\n[chain]\nmax_arguments_bytes = 524288\n\n"
    )
    client = _unbound(tmp_path)

    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    over = _edit_request(client, 1_500_000)
    under = client.call("record.edit", {"path": PART, "start": "0" * 64, "text": "x" * 600_000})
    client.end_input()

    assert opened["status"] == "ok", _codes(opened)
    assert over["error"]["data"]["code"] == "server.request_too_large"
    assert TOO_LARGE in _codes(under)  # between the two bounds: the chain's audited refusal


def test_a_bound_project_never_raises_the_request_bound_above_the_start(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[server]\nmax_request_bytes = 4194304\n\n")
    client = _unbound(tmp_path)

    client.call("project.open", {"folder": str(lamp), "init": True})
    over = _edit_request(client, 3_000_000)
    client.end_input()

    assert over["error"]["data"]["code"] == "server.request_too_large"


def test_a_bound_argument_bound_that_fails_the_cross_check_is_ignored_with_a_warning(tmp_path: Path) -> None:
    # 2 MiB arguments against the start's 2 MiB request bound: the project value is ignored, the start's 1 MiB kept
    lamp = _project(tmp_path, "[chain]\nmax_arguments_bytes = 2097152\n\n")
    client = _unbound(tmp_path)

    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    doctor = client.call("env.doctor", {})
    edit = _edit(client, 1_100_000)
    client.end_input()

    config = next(check for check in doctor["payload"]["checks"] if check["id"] == "config")
    facts = {fact["name"]: fact["value"] for fact in config.get("facts", [])}
    assert opened["status"] == "ok", _codes(opened)
    assert (facts.get("code"), facts.get("pointer")) == (OUT_OF_RANGE, "/chain/max_arguments_bytes")
    assert TOO_LARGE in _codes(edit)


def test_two_incompatible_overrides_are_both_ignored_and_the_chain_refuses_what_the_transport_carries(
    tmp_path: Path,
) -> None:
    # 1 MiB requests and 3 MiB arguments: the start's 2 MiB request bound can't carry 3 MiB either, so both go
    lamp = _project(
        tmp_path, "[server]\nmax_request_bytes = 1048576\n\n[chain]\nmax_arguments_bytes = 3145728\n\n"
    )
    client = _unbound(tmp_path)

    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    doctor = client.call("env.doctor", {})
    edit = _edit(client, 1_100_000)
    client.end_input()

    config = next(check for check in doctor["payload"]["checks"] if check["id"] == "config")
    facts = {fact["name"]: fact["value"] for fact in config.get("facts", [])}
    ignored = sorted(fact["value"] for fact in config["facts"] if fact["name"] == "pointer")
    assert opened["status"] == "ok", _codes(opened)
    assert ignored == ["/chain/max_arguments_bytes", "/server/max_request_bytes"]
    assert "chain.max_arguments_bytes" not in facts  # the start's 1 MiB, not the project's 3 MiB, is in force
    assert TOO_LARGE in _codes(edit)


def test_env_doctor_reports_the_discovery_refusal_of_a_root_and_the_session_stays_unbound(
    tmp_path: Path,
) -> None:
    lamp = _project(tmp_path, "[chain]\nmax_arguments_bytes = 16777217\n\n")
    work = tmp_path / "work"
    work.mkdir()
    edge = build_edge(None, host(work, tmp_path), server=True)
    client = RootsClient(edge, Script(capabilities=ROOTS, answers=[[lamp.as_uri()]]))
    try:
        doctor = client.call("env.doctor", {})
        reported = client.call("project.open", {})
    finally:
        client.end_input()
        edge.close()

    config = next(check for check in doctor["payload"]["checks"] if check["id"] == "config")
    facts = {fact["name"]: fact["value"] for fact in config.get("facts", [])}
    assert config["status"] != "pass"
    assert (facts.get("code"), facts.get("pointer")) == (OUT_OF_RANGE, "/chain/max_arguments_bytes")
    assert _codes(reported) == ["project.not_bound"]


def test_a_discovery_refusal_is_cleared_when_a_valid_project_binds(tmp_path: Path) -> None:
    bad = _project(tmp_path, "[chain]\nmax_arguments_bytes = 16777217\n\n")
    good = _project(tmp_path / "b", "")
    work = tmp_path / "work"
    work.mkdir()
    edge = build_edge(None, host(work, tmp_path), server=True)
    client = RootsClient(edge, Script(capabilities=ROOTS, answers=[[bad.as_uri()]]))
    try:
        refused = client.call("env.doctor", {})
        opened = client.call("project.open", {"folder": str(good), "init": True})
        bound = client.call("env.doctor", {})
    finally:
        client.end_input()
        edge.close()

    def status(doctor: dict[str, Any]) -> str:
        return next(check for check in doctor["payload"]["checks"] if check["id"] == "config")["status"]

    assert status(refused) != "pass"
    assert opened["status"] == "ok", _codes(opened)
    assert status(bound) == "pass"


def test_the_shutdown_grace_is_the_bound_projects_once_it_binds(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[server]\nshutdown_grace_s = 3\n\n")
    work = tmp_path / "work"
    work.mkdir()
    edge = build_edge(None, host(work, tmp_path), server=True)
    grace = bound_value(edge, "server.shutdown_grace_s")
    client = Client(edge)

    before = grace()
    client.call("project.open", {"folder": str(lamp), "init": True})
    after = grace()
    client.end_input()

    assert (before, after) == (10, 3)
