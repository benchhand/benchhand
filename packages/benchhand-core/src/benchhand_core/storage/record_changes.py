# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One comparison of the record's sha256 map with a recorded one (spec 003, FR-019; research R5, R6 steps 4 and 7).

`check_record_unchanged(recorded, current)` compares two maps from `storage.hashing.snapshot`, a path below the
record root to its sha256. Any difference raises `RecordChangedError`, whose finding, `version.record_changed`,
names each changed, added and removed path and the record root, with a rebuild as its next action. The staged
build's writer calls it at the end of a build against the inputs it hashed at the start, and the seal calls it
at its steps 4 and 7 against `StagedBuildManifest.inputs`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

RECORD_CHANGED = "version.record_changed"  # spec 003, FR-019
RECORD_ROOT = "design/"
REBUILD_ACTION = "rebuild the version, so its inputs are the record as it is now"


@dataclass(frozen=True)
class RecordChanges:
    """The paths whose sha256 differs between two record maps, each list sorted."""

    changed: tuple[str, ...]
    added: tuple[str, ...]
    removed: tuple[str, ...]

    def __bool__(self) -> bool:
        return bool(self.changed or self.added or self.removed)


def compare_record(recorded: Mapping[str, str], current: Mapping[str, str]) -> RecordChanges:
    """Each path of `current` against `recorded`: changed (in both, other sha256), added (only in `current`)
    and removed (only in `recorded`)."""
    return RecordChanges(
        changed=tuple(sorted(p for p in recorded.keys() & current.keys() if recorded[p] != current[p])),
        added=tuple(sorted(current.keys() - recorded.keys())),
        removed=tuple(sorted(recorded.keys() - current.keys())),
    )


class RecordChangedError(Exception):
    """The record differs from the inputs recorded for a build; `changes` lists how, `root` is the record root."""

    code = RECORD_CHANGED

    def __init__(self, changes: RecordChanges, root: str = RECORD_ROOT) -> None:
        self.changes = changes
        self.root = root
        super().__init__(self._message())

    def _message(self) -> str:
        parts = [
            f"{label}: {', '.join(paths)}"
            for label, paths in (
                ("changed", self.changes.changed),
                ("added", self.changes.added),
                ("removed", self.changes.removed),
            )
            if paths
        ]
        return f"the record under {self.root} changed since its inputs were recorded ({'; '.join(parts)})"

    def finding(self) -> Finding:
        return Finding(
            code=RECORD_CHANGED,
            severity=Severity.error,
            subject=self.root,
            message=str(self),
            action=REBUILD_ACTION,
        )


def check_record_unchanged(
    recorded: Mapping[str, str], current: Mapping[str, str], root: str = RECORD_ROOT
) -> None:
    """Raise `RecordChangedError` when `current` differs from `recorded` in any path or sha256."""
    changes = compare_record(recorded, current)
    if changes:
        raise RecordChangedError(changes, root)
