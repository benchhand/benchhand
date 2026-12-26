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

import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import build_edge
from test_server_stdio import LAMP_FDM, Client, host

pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")

PART = "parts/LMP-0001/part.toml"
TOO_LARGE = "chain.validation.arguments_too_large"
OUT_OF_RANGE = "settings.limit_out_of_range"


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
    assert read.get("truncated") is not None


def test_a_project_bound_after_start_rotates_its_audit_at_its_own_size(tmp_path: Path) -> None:
    lamp = _project(tmp_path, "[audit]\nrotate_bytes = 3000\n\n")
    client = _unbound(tmp_path)

    client.call("project.open", {"folder": str(lamp), "init": True})
    for _ in range(8):
        client.call("record.read", {"path": PART})
    client.end_input()

    files = sorted(path.name for path in (lamp / ".benchhand" / "logs" / "audit").glob("*.jsonl"))
    assert len(files) > 1, files


def test_a_project_whose_limit_is_out_of_range_at_the_bind_has_each_call_refused_until_it_is_fixed(
    tmp_path: Path,
) -> None:
    lamp = _project(tmp_path, "")
    client = _unbound(tmp_path)
    opened = client.call("project.open", {"folder": str(lamp), "init": True})
    settings = lamp / "benchhand.toml"
    good = settings.read_text(encoding="utf-8")
    # the file the bound project holds when the first call after the bind resolves its limits
    settings.write_text("[chain]\nmax_arguments_bytes = 0\n\n" + good, encoding="utf-8")

    refused = client.call("record.read", {"path": PART})
    settings.write_text(good, encoding="utf-8")
    fixed = client.call("record.read", {"path": PART})
    client.end_input()

    assert opened["status"] == "ok"
    assert (refused["status"], _codes(refused)) == ("error", [OUT_OF_RANGE])
    assert fixed["status"] == "ok"
