# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.read`` pages a file past the MCP result bound, through the served ``benchhand mcp`` (bead bhn-j971k).

Before, a record file past the bound couldn't be read on the MCP surface at all: ``result.retrieve`` doesn't split one
string, so the text came back as an ``envelope.part_unshowable`` stand-in. Each test runs the server on a copy of the
lamp-fdm record whose ``parts/LMP-0001/part.toml`` has grown a large block, as the owner's ring part grew its
drawing block, of text with characters of one to four UTF-8 bytes."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import build_edge
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from test_server_stdio import LAMP_FDM, Client, host

PART = "parts/LMP-0001/part.toml"
LINE = "# drawing note: Ø 12 ±0.05 mm, 90° bend, €3 — ✓ 🔩 fastened\n"
"""One line of the grown block: ASCII beside characters of two (Ø, ±, °), three (€, —, ✓) and four (🔩) bytes."""
GROWN_BYTES = 100 * 1024
MAX_PAGES = 64


@pytest.fixture
def grown(tmp_path: Path) -> Path:
    """A copy of lamp-fdm whose LMP-0001 part.toml is past 100 KB."""
    copy = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, copy)
    part = copy / PART
    text = part.read_text(encoding="utf-8")
    lines = -(-(GROWN_BYTES - len(text.encode("utf-8"))) // len(LINE.encode("utf-8")))
    part.write_bytes((text + LINE * lines).encode("utf-8"))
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


def pages(client: Client, path: str) -> list[dict[str, Any]]:
    """Every reply of reading ``path`` from its start, following ``next_offset`` until it is absent."""
    replies = [client.call("record.read", {"path": path})]
    while "next_offset" in replies[-1]["payload"]:
        assert len(replies) < MAX_PAGES, "the pages never reached the end of the file"
        offset = replies[-1]["payload"]["next_offset"]
        replies.append(client.call("record.read", {"path": path, "offset": offset}))
    return replies


def test_a_file_past_the_bound_reads_in_pages_that_join_to_its_exact_bytes(
    client: Client, grown: Path
) -> None:
    data = (grown / PART).read_bytes()

    replies = pages(client, PART)

    assert len(data) >= GROWN_BYTES and len(replies) > 1, (
        "the file must be past the bound for the test to hold"
    )
    payloads = [reply["payload"] for reply in replies]
    joined = "".join(payload["text"] for payload in payloads).encode("utf-8")
    assert joined == data
    assert hashlib.sha256(joined).hexdigest() == payloads[0]["sha256"] == hashlib.sha256(data).hexdigest()
    assert {payload["sha256"] for payload in payloads} == {payloads[0]["sha256"]}
    assert {payload["total_size"] for payload in payloads} == {len(data)}
    starts = [payload["offset"] for payload in payloads]
    assert starts == [0, *(payload["next_offset"] for payload in payloads[:-1])]
    last = replies[-1]
    assert (codes(last), last["next_actions"], "next_offset" in last["payload"]) == ([], [], False)
    assert [len(p["text"].encode("utf-8")) for p in payloads] == [p["length"] for p in payloads]
    for reply in replies:  # every page fits the bound whole: no cut, no stand-in
        assert reply["status"] == "ok"
        assert "truncated" not in reply
        assert (
            len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode()) <= RESULT_BOUND_BYTES
        )


def test_the_first_page_of_a_whole_file_read_names_the_next_call(client: Client) -> None:
    first = client.call("record.read", {"path": PART})

    assert codes(first) == ["record.read_paged"]
    assert first["findings"][0]["severity"] == "warning"
    next_offset = first["payload"]["next_offset"]
    assert str(next_offset) in first["findings"][0]["message"]
    assert [(a["tool"], a["arguments"]) for a in first["next_actions"]] == [
        ("record.read", {"path": PART, "offset": next_offset})
    ]


def test_a_page_boundary_inside_a_character_ends_the_page_before_it(client: Client, grown: Path) -> None:
    data = (grown / PART).read_bytes()
    euro = data.index("€".encode())
    bolt = data.index("🔩".encode())

    before_euro = client.call("record.read", {"path": PART, "offset": 0, "length": euro + 2})
    inside = client.call("record.read", {"path": PART, "offset": bolt + 1})

    assert before_euro["payload"]["text"].encode("utf-8") == data[:euro]
    assert (before_euro["payload"]["length"], before_euro["payload"]["next_offset"]) == (euro, euro)
    assert (inside["status"], codes(inside)) == ("error", ["record.read_range"])
    assert "payload" not in inside


def test_a_length_under_a_character_is_refused_and_the_length_that_holds_it_gives_exactly_it(
    client: Client, grown: Path
) -> None:
    (grown / "bolt.txt").write_text("A🔩B", encoding="utf-8")

    short = client.call("record.read", {"path": "bolt.txt", "offset": 1, "length": 1})
    exact = client.call("record.read", {"path": "bolt.txt", "offset": 1, "length": 4})

    assert (short["status"], codes(short)) == ("error", ["record.read_range"])
    assert "payload" not in short
    assert "length 4 or more" in short["findings"][0]["message"]
    payload = exact["payload"]
    assert (exact["status"], payload["text"], payload["length"], payload["next_offset"]) == ("ok", "🔩", 4, 5)


def test_an_edit_between_pages_is_seen_as_a_new_sha256_and_the_page_is_the_disk_text(
    client: Client, grown: Path
) -> None:
    first = client.call("record.read", {"path": PART})
    part = grown / PART
    start = first["payload"]["next_offset"]
    data = part.read_bytes()
    at = data.index(b"90\xc2\xb0 bend", start)  # an edit inside the second page
    part.write_bytes(data[:at] + b"45\xc2\xb0 bend" + data[at + len(b"90\xc2\xb0 bend") :])
    edited = part.read_bytes()

    second = client.call("record.read", {"path": PART, "offset": start})

    payload = second["payload"]
    assert second["status"] == "ok"
    assert payload["sha256"] != first["payload"]["sha256"]
    assert payload["sha256"] == hashlib.sha256(edited).hexdigest()
    assert payload["total_size"] == len(edited)
    assert "45° bend" in payload["text"]
    assert payload["text"].encode("utf-8") == edited[start : start + payload["length"]]


def test_an_offset_past_the_end_is_an_error(client: Client, grown: Path) -> None:
    size = (grown / PART).stat().st_size

    at_end = client.call("record.read", {"path": PART, "offset": size})
    past = client.call("record.read", {"path": PART, "offset": size + 1})

    assert (at_end["payload"]["text"], at_end["payload"]["length"], "next_offset" in at_end["payload"]) == (
        "",
        0,
        False,
    )
    assert (past["status"], codes(past)) == ("error", ["record.read_range"])
