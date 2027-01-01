# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A reply over the MCP result bound, followed through `result.retrieve` (spec 008, FR-036 to FR-039; #1629).

A reply over the bound comes cut, or as `chain.result.over_bound` with no payload, and names a handle under
`truncated`. `result.retrieve` gives the rest in parts, each naming the next handle. `retrieve_parts` follows them,
for a gate test that asserts on a whole reply, not on the first part of one. `whole_read` joins them for a reply whose
payload has no list to slice, such as `record.read`: a string past the bound can't be split, so the parts name it with
an `envelope.part_unshowable` finding and `Read.unshown` says which fields no part showed."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

MAX_PARTS = 64
"""More parts than any gate view here needs: a retrieve loop that never ends fails instead."""
UNSHOWABLE = "envelope.part_unshowable"
"""The code of the finding that stands in for an item no part can hold (FR-049)."""


class Caller(Protocol):
    """What `retrieve_parts` calls a tool on: a served `benchhand mcp` session, or a test's stand-in."""

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


def retrieve_parts(
    served: Caller, reply: Mapping[str, Any], *, what: str = "the reply"
) -> list[dict[str, Any]]:
    """Every part `result.retrieve` gives after `reply`, in order: none when `reply` isn't cut. Each part is `ok`;
    a cut that never ends, past `MAX_PARTS`, fails."""
    handle = (reply.get("truncated") or {}).get("handle")
    parts: list[dict[str, Any]] = []
    while handle is not None:
        assert len(parts) < MAX_PARTS, f"{what} takes more than {MAX_PARTS} parts"
        part = served.call("result.retrieve", {"handle": handle})
        assert part["status"] == "ok", part
        parts.append(part)
        handle = (part.get("truncated") or {}).get("handle")
    return parts


@dataclass(frozen=True)
class Read:
    """A reply joined from its parts."""

    envelope: dict[str, Any]
    """The reply, with the payload the parts show, and no `truncated` or `chain.result.over_bound` finding."""
    unshown: list[str]
    """The JSON pointers of the payload fields no part could show, empty when the payload is whole."""
    parts: int
    """1 for the reply itself, and one for each part retrieved."""


def whole_read(served: Caller, reply: Mapping[str, Any]) -> Read:
    """`reply` with its payload assembled through `result.retrieve`. A reply that isn't cut comes back as it is. A
    part that is lossy adds the fields its `envelope.part_unshowable` findings name to `unshown`, and an `ok` reply
    whose payload was left out and isn't named there fails: a cut reply is never read as whole."""
    whole = json.loads(json.dumps(reply))
    retrieved = retrieve_parts(
        served, whole, what=f"the {whole.get('provenance', {}).get('tool', 'tool')} reply"
    )
    unshown: list[str] = []
    shown: dict[str, Any] = {}
    for part in retrieved:
        body = part["payload"]
        assert body["whole_status"] == whole["status"], body
        shown.update(body.get("payload") or {})
        unshown += [f["subject"] for f in part.get("findings", []) if f["code"] == UNSHOWABLE]
        assert bool(body.get("lossy")) == bool(unshown) or body.get("lossy") is None, body
    if retrieved:
        whole.pop("truncated")
        whole["findings"] = [f for f in whole.get("findings", []) if f["code"] != "chain.result.over_bound"]
        if shown:
            whole["payload"] = {**(whole.get("payload") or {}), **shown}
        assert whole.get("payload") or unshown, "the parts show no payload and name none left out"
    return Read(whole, unshown, 1 + len(retrieved))
