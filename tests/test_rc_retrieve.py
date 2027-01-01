# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`whole_read` (tests/_rc_retrieve.py) on synthetic over-bound replies, shaped as the chain sends them for
`record.read` (bead bhn-sic2q): the gate's read of a file past the result bound follows `result.retrieve`."""

from __future__ import annotations

from typing import Any

import pytest
from _rc_retrieve import MAX_PARTS, whole_read

OVER = {
    "code": "chain.result.over_bound",
    "severity": "warning",
    "message": "too large",
    "subject": "chain.result",
    "synthetic": True,
}


class Parts:
    def __init__(self, parts: list[dict[str, Any]]) -> None:
        self.parts = parts
        self.calls: list[dict[str, Any]] = []

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert tool == "result.retrieve"
        self.calls.append(arguments)
        return (
            self.parts.pop(0)
            if self.parts
            else {"status": "ok", "payload": _body(), "truncated": {"handle": "h"}}
        )


def _body(**extra: Any) -> dict[str, Any]:
    return {"tool": "record.read", "whole_status": "ok", "part": 2, **extra}


def _cut() -> dict[str, Any]:
    return {
        "status": "ok",
        "findings": [OVER],
        "truncated": {"handle": "h1"},
        "provenance": {"tool": "record.read"},
    }


def test_a_reply_that_isnt_cut_is_read_as_it_is() -> None:
    reply = {"status": "ok", "payload": {"path": "a", "text": "t", "sha256": "s"}}
    served = Parts([])

    read = whole_read(served, reply)

    assert (read.envelope, read.unshown, read.parts, served.calls) == (reply, [], 1, [])


def test_the_payload_the_parts_show_is_the_payload_of_the_read() -> None:
    payload = {"path": "a", "text": "t", "sha256": "s"}
    served = Parts([{"status": "ok", "payload": _body(payload=payload)}])

    read = whole_read(served, _cut())

    assert read.envelope["payload"] == payload and read.unshown == [] and read.parts == 2
    assert "truncated" not in read.envelope and read.envelope["findings"] == []
    assert served.calls == [{"handle": "h1"}]


def test_a_text_no_part_can_hold_is_named_unshown_not_read_as_whole() -> None:
    stand_in = {
        "code": "envelope.part_unshowable",
        "severity": "error",
        "subject": "/payload/text",
        "message": "m",
    }
    served = Parts([{"status": "ok", "payload": _body(lossy=True), "findings": [stand_in]}])

    read = whole_read(served, _cut())

    assert read.unshown == ["/payload/text"] and "payload" not in read.envelope


def test_parts_that_show_nothing_and_name_nothing_fail() -> None:
    with pytest.raises(AssertionError, match="show no payload"):
        whole_read(Parts([{"status": "ok", "payload": _body()}]), _cut())


def test_a_cut_that_never_ends_fails() -> None:
    with pytest.raises(AssertionError, match=f"more than {MAX_PARTS} parts"):
        whole_read(Parts([]), _cut())
