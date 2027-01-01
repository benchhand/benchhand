# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.list`` pages a listing past the MCP result bound, through the served ``benchhand mcp`` (bead bhn-1xgs0).

Before, a listing past the bound, about 300 files, came back cut to ``envelope.part_unshowable`` stand-ins that
``result.retrieve`` couldn't split. Each test runs the server on a copy of the lamp-fdm record that has grown 1,000
more source files, and follows ``next_cursor`` from the first page to the last."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import build_edge
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from test_server_stdio import LAMP_FDM, Client, host

GROWN_FILES = 1000
MAX_PAGES = 200


def grown_name(number: int) -> str:
    return f"decisions/DR-{number:04d}-{'n' * 40}.md"


@pytest.fixture
def grown(tmp_path: Path) -> Path:
    """A copy of lamp-fdm with 1,000 more decisions files."""
    copy = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, copy)
    (copy / "decisions").mkdir(exist_ok=True)
    for number in range(GROWN_FILES):
        (copy / grown_name(number)).write_bytes(f"note {number}\n".encode())
    return copy.resolve()


@pytest.fixture
def client(tmp_path: Path, grown: Path) -> Iterator[Client]:
    """The server started in the grown record, with the project opened."""
    served = Client(build_edge(None, host(grown, tmp_path), server=True))
    assert served.call("project.open", {"init": True})["status"] == "ok"
    yield served
    served.end_input()


def codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope["findings"]]


def pages(client: Client, arguments: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every reply of listing the record from its start, following ``next_cursor`` until it is absent."""
    replies = [client.call("record.list", dict(arguments or {}))]
    while "next_cursor" in replies[-1]["payload"]:
        assert len(replies) < MAX_PAGES, "the pages never reached the end of the listing"
        cursor = replies[-1]["payload"]["next_cursor"]
        replies.append(client.call("record.list", {**(arguments or {}), "cursor": cursor}))
    return replies


def test_a_thousand_files_list_in_pages_with_an_exact_union_and_no_stand_in(
    client: Client, grown: Path
) -> None:
    replies = pages(client)

    payloads = [reply["payload"] for reply in replies]
    listed = [entry["path"] for payload in payloads for entry in payload["files"]]
    assert len(replies) > 1, "the listing must be past the bound for the test to hold"
    assert len(listed) == len(set(listed)), "a file came twice"
    assert listed == sorted(listed), "the pages are not in path order"
    assert set(listed) >= {grown_name(number) for number in range(GROWN_FILES)}  # no gap
    assert {payload["total"] for payload in payloads} == {len(listed)}
    assert payloads[-1]["complete"] is True
    assert [payload["files"][-1]["path"] for payload in payloads[:-1]] == [
        payload["next_cursor"] for payload in payloads[:-1]
    ]
    for reply in replies:  # every page fits the bound whole: no cut, no stand-in
        assert reply["status"] == "ok"
        assert "truncated" not in reply
        assert (
            len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode()) <= RESULT_BOUND_BYTES
        )


def test_a_page_the_bound_cut_names_the_next_call_and_the_last_page_names_none(client: Client) -> None:
    first, *_, last = pages(client)

    assert codes(first) == ["record.list_paged"]
    assert first["findings"][0]["severity"] == "warning"
    cursor = first["payload"]["next_cursor"]
    assert cursor in first["findings"][0]["message"]
    assert [(a["tool"], a["arguments"]) for a in first["next_actions"]] == [
        ("record.list", {"cursor": cursor})
    ]
    assert (codes(last), last["next_actions"], "next_cursor" in last["payload"]) == ([], [], False)


def test_a_limit_pages_the_same_listing_in_the_same_order(client: Client) -> None:
    by_bound = [entry["path"] for reply in pages(client) for entry in reply["payload"]["files"]]

    by_limit = pages(client, {"limit": 25})

    assert len(by_limit) == len(by_bound) // 25 + 1
    assert [entry["path"] for reply in by_limit for entry in reply["payload"]["files"]] == by_bound
    assert all(codes(reply) == [] for reply in by_limit)  # the limit, not the bound, cut them


def test_a_file_added_between_pages_moves_no_other_file_into_a_gap_or_a_repeat(
    client: Client, grown: Path
) -> None:
    first = client.call("record.list", {})
    cursor = first["payload"]["next_cursor"]
    (grown / "decisions/DR-0000-added-between-pages.md").write_bytes(b"new\n")  # sorts before the cursor
    (grown / "decisions/DR-9999-added-between-pages.md").write_bytes(b"new\n")  # sorts after it

    rest = [client.call("record.list", {"cursor": cursor})]
    while "next_cursor" in rest[-1]["payload"]:
        rest.append(client.call("record.list", {"cursor": rest[-1]["payload"]["next_cursor"]}))

    listed = [entry["path"] for entry in first["payload"]["files"]] + [
        entry["path"] for reply in rest for entry in reply["payload"]["files"]
    ]
    assert len(listed) == len(set(listed))
    assert "decisions/DR-9999-added-between-pages.md" in listed
    assert set(grown_name(number) for number in range(GROWN_FILES)) <= set(listed)
