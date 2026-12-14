# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The saved metadata a retrieve call returns first after a fallback (spec 008, FR-054, FR-049).

A fallback keeps the saved whole's guidance, reason, next actions, artifacts and stamp out of the result it sends.
``next_metadata`` slices them, in that fixed order, into as much as one part's budget holds. Guidance and reason split
into consecutive pieces at character boundaries, next actions and artifacts split between items, and the stamp stays
whole. An item no empty part can hold gets FR-049's stand-in, so every part advances by at least one piece or item
and the retrieval always ends. Sizes are the bytes of compact UTF-8 JSON, as ``bounded`` counts them."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts import Envelope
from benchhand_contracts.models.common.finding_schema import Finding as GeneratedFinding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from pydantic_core import to_json

from benchhand_core.envelope.bounded import canonical_size, standin, standin_cost
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.record.finding import Severity

FIELDS = ("guidance", "reason", "next_actions", "artifacts", "stamp")
"""The saved metadata in the order the parts return it (FR-054)."""

_STAMP_NOTE = (
    " The command line prints its own stamp for a new run, not the saved one: the saved stamp's sha256 over its "
    "RFC 8785 form is {digest}, to compare with the new run's."
)
_STAMP = "/stamp"


@dataclass
class MetaPart:
    """The saved metadata one part carries."""

    fields: dict[str, Any] = field(default_factory=dict)
    """The ``RetrievedPart`` fields of this part, by name, as plain JSON."""
    standins: list[GeneratedFinding] = field(default_factory=list)
    """A stand-in for each item or stamp the part can't hold."""
    used: int = 0
    """The bytes the fields and stand-ins take, counting each field's name and a comma."""
    cursor: tuple[int, int] | None = None
    """Where the next part's metadata starts, or None when the metadata ends with this part."""


def _wire(model: Any) -> Any:
    return model.model_dump(mode="json", by_alias=True, exclude_unset=True)


def _values(whole: Envelope) -> list[Any]:
    """The saved whole's metadata by ``FIELDS``: a string, a list, the stamp, or None when it has none. A reason
    belongs to a ``refused`` result only."""
    reason = whole.reason if whole.status is EnvelopeStatus.refused else None
    return [
        whole.guidance,
        reason,
        [_wire(item) for item in whole.next_actions],
        [_wire(item) for item in whole.artifacts or []],
        None if whole.provenance is None else _wire(whole.provenance),
    ]


def _char_bytes(char: str) -> int:
    """The most bytes ``char`` takes inside a JSON string."""
    code = ord(char)
    if code < 0x20:
        return 6
    if char in '"\\':
        return 2
    return 1 if code < 0x80 else 2 if code < 0x800 else 3 if code < 0x10000 else 4


class _MetaCut:
    """The state of one part while ``next_metadata`` fills it."""

    def __init__(self, values: list[Any], cursor: tuple[int, int], budget: int) -> None:
        self.values = values
        self.index, self.offset = cursor
        self.budget = budget
        self.part = MetaPart()
        self.stopped = False

    def empty(self) -> bool:
        """Whether the part holds nothing yet, so that an item that doesn't fit is unshowable."""
        return self.part.used == 0

    def room(self, name: str) -> int:
        """The bytes left for the value of ``name``, after its name and comma when the part hasn't one yet."""
        key = 0 if name in self.part.fields else len(name) + 4
        return self.budget - self.part.used - key

    def charge(self, name: str, size: int) -> None:
        self.part.used += size + (0 if name in self.part.fields else len(name) + 4)

    def next_field(self) -> None:
        self.index += 1
        self.offset = 0

    def run(self) -> MetaPart:
        while self.index < len(FIELDS) and not self.stopped:
            name, value = FIELDS[self.index], self.values[self.index]
            if not value:
                self.next_field()
            elif isinstance(value, str):
                self.take_text(name, value)
            elif isinstance(value, list):
                self.take_items(name, value)
            else:
                self.take_stamp(value)
        if self.index < len(FIELDS):
            self.part.cursor = (self.index, self.offset)
        return self.part

    def take_text(self, name: str, value: str) -> None:
        """The longest run of characters of ``value`` from the offset that fits, at least one in an empty part."""
        room = self.room(name) - 2
        end = self.offset
        while end < len(value) and (room := room - _char_bytes(value[end])) >= 0:
            end += 1
        if end == self.offset and self.empty():
            end += 1
        if end == self.offset:
            self.stopped = True
            return
        piece = value[self.offset : end]
        self.charge(name, len(to_json(piece)))
        self.part.fields[name] = (self.part.fields.get(name) or "") + piece
        self.offset = end
        if end >= len(value):
            self.next_field()
        else:
            self.stopped = True

    def take_items(self, name: str, items: list[Any]) -> None:
        """The items from the offset that fit; the first one that doesn't fit an empty part gets a stand-in."""
        while self.offset < len(items) and not self.stopped:
            item = items[self.offset]
            size = (
                len(to_json(item)) + 1 + (0 if name in self.part.fields else 2)
            )  # a comma, and the brackets
            if size <= self.room(name):
                self.charge(name, size)
                self.part.fields.setdefault(name, []).append(item)
            elif self.empty():
                self.unshowable(f"/{name}/{self.offset}", item)
            else:
                self.stopped = True
                return
            self.offset += 1
        if not self.stopped:
            self.next_field()

    def take_stamp(self, stamp: Any) -> None:
        """The stamp whole when it fits, else, in an empty part, the ``/stamp`` stand-in."""
        size = len(to_json(stamp))
        if size <= self.room("stamp"):
            self.charge("stamp", size)
            self.part.fields["stamp"] = stamp
            self.next_field()
        elif self.empty():
            self.unshowable(_STAMP, stamp)
            self.next_field()
        else:
            self.stopped = True

    def unshowable(self, pointer: str, item: Any) -> None:
        note = _STAMP_NOTE.format(digest=_sha256(item)) if pointer == _STAMP else ""
        finding = standin(pointer, canonical_size(item), Severity.error, note=note)
        self.part.standins.append(finding)
        self.part.used += standin_cost(finding)


def _sha256(item: Any) -> str:
    try:
        return hashlib.sha256(canonical_json(item)).hexdigest()
    except ValueError:  # outside I-JSON: the compact form is all there is
        return hashlib.sha256(to_json(item)).hexdigest()


def next_metadata(whole: Envelope, cursor: tuple[int, int], budget: int) -> MetaPart:
    """The part of the saved whole's metadata that starts at ``cursor`` (a field index of ``FIELDS`` and an offset
    in it: characters for guidance and reason, items for next actions and artifacts), in at most ``budget`` bytes,
    or one piece or item when that is more. ``MetaPart.cursor`` is None when the metadata ends with this part."""
    return _MetaCut(_values(whole), cursor, budget).run()
