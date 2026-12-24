# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Checkpoints: a long job records each finished unit, and a re-run of the same inputs skips the recorded units
(spec 004 FR-039 to FR-042; research R16).

A checkpoint is valid only under the scope it was recorded in: the inputs digest and the producing code's digest
(FR-040). Under any other scope the unit runs again. A checkpoint is derivable (FR-041): a missing, deleted or
unreadable one costs time and never changes the result. A run reports how many units it resumed (FR-042).

A unit's value is its result as JSON, so a resumed run assembles the same result as a run from scratch (SC-008).

The store is in-process. A command job runs in its own process and can't call it; that gap stays a recorded risk
for the first Phase 4 kind that needs a channel (research R16, Open).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from pydantic import JsonValue


@dataclass(frozen=True)
class CheckpointScope:
    """What a checkpoint is valid for: the digest of the job's inputs and the digest of the code that produces
    the units (FR-040)."""

    inputs_digest: str
    code_digest: str


class CheckpointStore(Protocol):
    """Where checkpoints live. A value is the unit's JSON text; `get` answers `None` for a unit that was never
    recorded under that scope."""

    def get(self, scope: CheckpointScope, unit: str) -> str | None: ...

    def put(self, scope: CheckpointScope, unit: str, value: str) -> None: ...


class MemoryCheckpointStore:
    """A store that lasts as long as the process. It is the store: the fact cache that was to hold checkpoints on
    disk is dropped, and a checkpoint is derivable (FR-041), so a new process runs every unit again."""

    def __init__(self) -> None:
        self._values: dict[tuple[str, str, str], str] = {}

    def get(self, scope: CheckpointScope, unit: str) -> str | None:
        return self._values.get((scope.inputs_digest, scope.code_digest, unit))

    def put(self, scope: CheckpointScope, unit: str, value: str) -> None:
        self._values[(scope.inputs_digest, scope.code_digest, unit)] = value


class Checkpoints:
    """The checkpoints of one run of one long job, under one scope.

    The driver asks `done(unit)` before it computes a unit, computes it only when that answers `False`, and
    calls `record(unit, value)` after. It reads every unit's result back with `value(unit)`, whether the unit
    was resumed or just computed, so the assembled result doesn't depend on which units ran.
    """

    def __init__(self, store: CheckpointStore, scope: CheckpointScope) -> None:
        self._store = store
        self._scope = scope
        self._values: dict[str, JsonValue] = {}
        self._resumed: set[str] = set()

    @property
    def resumed(self) -> int:
        """How many units this run took from the store instead of computing."""
        return len(self._resumed)

    def done(self, unit: str) -> bool:
        """Whether the unit has a checkpoint under this scope. A unit found in the store counts as resumed."""
        if unit in self._values:
            return True
        text = self._store.get(self._scope, unit)
        if text is None:
            return False
        try:
            self._values[unit] = json.loads(text)
        except ValueError:
            return False
        self._resumed.add(unit)
        return True

    def record(self, unit: str, value: JsonValue) -> None:
        """Record a finished unit. The value must be JSON; `value(unit)` then answers its JSON form."""
        text = json.dumps(value, sort_keys=True, separators=(",", ":"))
        self._store.put(self._scope, unit, text)
        self._values[unit] = json.loads(text)

    def value(self, unit: str) -> JsonValue:
        """The result of a unit that is `done` or was just recorded."""
        return self._values[unit]
