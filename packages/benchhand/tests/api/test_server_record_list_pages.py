# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.list`` pages a listing through the served ``benchhand mcp`` (bead bhn-1xgs0).

Before, a listing past the bound, about 300 files, came back cut to ``envelope.part_unshowable`` stand-ins that
``result.retrieve`` couldn't split. One test runs the server on a record grown past the bound; the rest page a small
record with a ``limit``, which cuts it the same way the bound does. The record is the lamp-fdm fixture's own files,
named here from the fixture folder, plus the files a test adds."""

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

GROWN_FILES = 400
"""More decisions files than one reply holds, so the listing must page."""
PAGE = 5
MAX_PAGES = 100
NOT_SOURCE = {"MAPPING.md", "README.md"}
FIXTURE_FILES = sorted(
    str(path.relative_to(LAMP_FDM))
    for path in LAMP_FDM.rglob("*")
    if path.is_file() and path.name not in NOT_SOURCE
)
"""The record of the fixture, from its folder: all of its files but its two notes, which no source rule names."""


def grown_name(number: int) -> str:
    return f"decisions/DR-{number:04d}-{'n' * 40}.md"


def copied(tmp_path: Path, extra: int) -> Path:
    """A copy of lamp-fdm with ``extra`` more decisions files."""
    copy = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, copy)
    (copy / "decisions").mkdir(exist_ok=True)
    for number in range(extra):
        (copy / grown_name(number)).write_bytes(f"note {number}\n".encode())
    return copy.resolve()


def served(tmp_path: Path, project: Path) -> Iterator[Client]:
    client = Client(build_edge(None, host(project, tmp_path), server=True))
    assert client.call("project.open", {"init": True})["status"] == "ok"
    yield client
    client.end_input()


@pytest.fixture
def plain(tmp_path: Path) -> Iterator[tuple[Client, Path]]:
    """The server in a copy of lamp-fdm, as it is."""
    project = copied(tmp_path, 0)
    yield from ((client, project) for client in served(tmp_path, project))


@pytest.fixture
def grown(tmp_path: Path) -> Iterator[Client]:
    """The server in a copy of lamp-fdm grown past the reply bound."""
    yield from served(tmp_path, copied(tmp_path, GROWN_FILES))


def codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope["findings"]]


def paths(reply: dict[str, Any]) -> list[str]:
    return [entry["path"] for entry in reply["payload"]["files"]]


def pages(client: Client, arguments: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every reply of listing the record from its start, following ``next_cursor`` until it is absent."""
    replies = [client.call("record.list", dict(arguments or {}))]
    while "next_cursor" in replies[-1]["payload"]:
        assert len(replies) < MAX_PAGES, "the pages never reached the end of the listing"
        cursor = replies[-1]["payload"]["next_cursor"]
        replies.append(client.call("record.list", {**(arguments or {}), "cursor": cursor}))
    return replies


def wire(reply: dict[str, Any]) -> int:
    return len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode())


def test_a_record_past_the_bound_lists_in_pages_whose_union_is_the_record_and_none_claims_all_of_it(
    grown: Client,
) -> None:
    replies = pages(grown)

    known = sorted([*FIXTURE_FILES, *(grown_name(number) for number in range(GROWN_FILES))])
    assert len(replies) > 1, "the listing must be past the bound for the test to hold"
    assert [path for reply in replies for path in paths(reply)] == known  # no gap, no repeat, in path order
    payloads = [reply["payload"] for reply in replies]
    assert {payload["total"] for payload in payloads} == {len(known)}
    assert [payload["complete"] for payload in payloads] == [False] * len(
        payloads
    )  # no page is the whole record
    assert all(payload["inventory_complete"] is True for payload in payloads)
    first, *_, last = replies
    assert codes(first) == ["record.list_paged"]
    cursor = first["payload"]["next_cursor"]
    assert cursor == paths(first)[-1]
    assert cursor in first["findings"][0]["message"]
    assert [(a["tool"], a["arguments"]) for a in first["next_actions"]] == [
        ("record.list", {"cursor": cursor})
    ]
    assert (codes(last), last["next_actions"], "next_cursor" in last["payload"]) == ([], [], False)
    for reply in replies:  # every page fits the bound whole: no cut, no stand-in
        assert reply["status"] == "ok"
        assert "truncated" not in reply
        assert wire(reply) <= RESULT_BOUND_BYTES


def test_a_page_of_a_longer_listing_is_never_complete_and_the_whole_listing_is(
    plain: tuple[Client, Path],
) -> None:
    client, _project = plain

    whole = client.call("record.list", {})
    first = client.call("record.list", {"limit": 1})
    second = client.call("record.list", {"limit": 1, "cursor": first["payload"]["next_cursor"]})
    tail = client.call("record.list", {"cursor": FIXTURE_FILES[-2]})

    assert len(FIXTURE_FILES) > 2
    assert (paths(whole), whole["payload"]["complete"], whole["payload"]["inventory_complete"]) == (
        FIXTURE_FILES,
        True,
        True,
    )
    for page in (first, second):
        assert (len(paths(page)), page["payload"]["complete"], page["payload"]["inventory_complete"]) == (
            1,
            False,
            True,
        )
    assert paths(first) + paths(second) == FIXTURE_FILES[:2]
    assert paths(tail) == FIXTURE_FILES[-1:]  # the rest of the listing is not all of it either
    assert (tail["payload"]["complete"], tail["payload"]["inventory_complete"]) == (False, True)


def test_a_limit_pages_the_record_in_path_order_with_no_warning_and_a_cursor_on_all_but_the_last(
    plain: tuple[Client, Path],
) -> None:
    client, _project = plain

    replies = pages(client, {"limit": PAGE})

    assert len(replies) == -(-len(FIXTURE_FILES) // PAGE)  # the ceiling
    assert [path for reply in replies for path in paths(reply)] == FIXTURE_FILES
    assert all(codes(reply) == [] and reply["next_actions"] == [] for reply in replies)  # the limit cut them
    assert [reply["payload"]["next_cursor"] for reply in replies[:-1]] == [
        paths(reply)[-1] for reply in replies[:-1]
    ]
    assert "next_cursor" not in replies[-1]["payload"]


def test_a_file_added_between_pages_moves_no_other_file_into_a_gap_or_a_repeat(
    plain: tuple[Client, Path],
) -> None:
    client, project = plain
    first = client.call("record.list", {"limit": 3 * PAGE})
    cursor = first["payload"]["next_cursor"]
    before, after = "decisions/DR-0001-before-the-cursor.md", "parts/LMP-0011/part.toml"
    assert before < cursor < after
    (project / "decisions").mkdir(exist_ok=True)
    (project / before).write_bytes(b"new\n")
    (project / after).parent.mkdir()
    (project / after).write_bytes(b'pn = "LMP-0011"\ntitle = "Added"\n')

    rest = pages(client, {"limit": PAGE, "cursor": cursor})

    listed = [*paths(first), *(path for reply in rest for path in paths(reply))]
    assert listed == sorted([*FIXTURE_FILES, after])  # the file before the cursor is not revisited
