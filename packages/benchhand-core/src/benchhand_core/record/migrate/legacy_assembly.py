# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assembly of the test project as its hand edits would leave it, in memory, so that the dry run can judge what
a refusal hides. A bench step with no `sub_build` and a scalar `retained_by` make `assembly.yaml` unreadable to
record version 3, and so the validator never reaches the place rules. This module writes the text a copy needs to
read: the scalar becomes a list of one id, each bench step gets its sub-build, and a step that installs the finished
unit gets that sub-build's id as its part (the membership rule of `assembly-bench-sub-build`,
docs/phases/phase-2-assembly-kinds.md). It never touches a file under the project; the text goes into the
validation copy only, and only its place findings are kept.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from benchhand_core.record.formats import FormatError, parse_yaml

_BENCH_SUFFIX = re.compile(r"-bench$")
_INVALID = re.compile(r"[^a-z0-9_-]")


def _build_id(step: dict[str, Any]) -> str:
    """The id of the sub-build a bench step opens: the step's id without a trailing `-bench`, shaped as a sub-build
    id (`^[a-z][a-z0-9_-]*$`)."""
    ident = _INVALID.sub("-", _BENCH_SUFFIX.sub("", str(step.get("id", "unit")).lower()))
    return ident if ident[:1].isalpha() else f"unit-{ident}"


@dataclass
class _Builds:
    """The sub-builds open at a step: each one's base part, and the build of every part that has joined one."""

    bases: dict[str, str] = field(default_factory=dict)
    members: dict[str, str] = field(default_factory=dict)

    def open(self, step: dict[str, Any]) -> None:
        build = step.setdefault("sub_build", _build_id(step))
        part = step.get("part")
        if isinstance(part, str) and isinstance(build, str):
            self.bases[part] = build
            self.members[part] = build

    def close(self, build: str) -> None:
        self.bases = {part: found for part, found in self.bases.items() if found != build}
        self.members = {part: found for part, found in self.members.items() if found != build}

    def walk(self, step: dict[str, Any]) -> None:
        """The membership rule for one step, in record order."""
        if step.get("kind") == "bench":
            self.open(step)
            return
        part, into = step.get("part"), step.get("into")
        if not isinstance(part, str) or "sub_build" in step:
            return
        unit = self.bases.get(part)
        if unit is not None and isinstance(into, str) and self.members.get(into) != unit:
            step["part"] = unit  # the step installs the finished unit
            self.close(unit)
            return
        build = self.members.get(into) if isinstance(into, str) else self.members.get(part)
        if build is not None:
            step["sub_build"] = build
            self.members[part] = build


def _operations(data: Any) -> list[dict[str, Any]] | None:
    steps = data.get("operations") if isinstance(data, dict) else None
    if not isinstance(steps, list):
        return None
    return (
        [step for step in steps if isinstance(step, dict)]
        if all(isinstance(s, dict) for s in steps)
        else None
    )


def _scalars_to_lists(steps: list[dict[str, Any]]) -> None:
    for step in steps:
        if step.get("kind") == "place" and isinstance(step.get("retained_by"), str):
            step["retained_by"] = [step["retained_by"]]


def _open_benches(steps: list[dict[str, Any]]) -> None:
    if not any(step.get("kind") == "bench" and "sub_build" not in step for step in steps):
        return
    builds = _Builds()
    for step in steps:
        builds.walk(step)


def as_edited(text: str) -> str | None:
    """`text`, the assembly, with the hand edits of the dry run's refusals made: a scalar `retained_by` of a place
    step a list of that id, a bench step with no `sub_build` opening the sub-build of its id, and the steps of its
    unit in it. Step order, and so every pointer, stays. None when the text isn't an assembly whose steps are all
    mappings, or doesn't dump (its text is then left to the validator)."""
    try:
        data = parse_yaml(text)
    except FormatError:
        return None
    steps = _operations(data)
    if steps is None:
        return None
    _scalars_to_lists(steps)
    _open_benches(steps)
    try:
        return json.dumps(data, ensure_ascii=False)
    except (TypeError, ValueError):
        return None
