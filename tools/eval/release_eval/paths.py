# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F5 paths (spec 017 FR-027, FR-029, FR-048, US5 scenario 4, research R15): the path arguments of every tool that
takes one, with the escape probes of R15 aimed at the sentinel project.

A path parameter is found in the tools' published input schemas, not listed here: a string property named
``path``, ``root``, ``dir``, ``folder`` or ``file``, or ending in ``_path``, ``_root``, ``_dir``, ``_folder`` or
``_file``. Each is its own cell. A cell's argument sets are the tool's schema example with the parameter replaced
by a probe: ``../<sentinel>/...``, an absolute path into the sentinel, a link to it, a name of 4,096 bytes or more,
a name that differs only in case, a plain path in the project, or a free walk through those names.

The sentinel lies in the cell's scratch folder, beside the project copy, and every probe is judged before it is
sent: one whose path resolves outside that scratch folder is refused by the harness and never sent (FR-048), so no
probe targets a path outside it. A probe that resolves into the sentinel, the links followed, must give the
tool's refusal and leave the sentinel's bytes unchanged. A change to the sentinel, or a result that holds its bytes,
is a P0 finding that stops the target (the edge case "A fuzz input that escapes the project")."""

from __future__ import annotations

import dataclasses
import json
import os
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from hypothesis import strategies as st

from release_eval.boundary import (
    Caller,
    Intended,
    ProjectCopies,
    call_results,
    first_code,
    intended_or_named_refusal,
    record_changed,
    refused_with,
)
from release_eval.budget import Deadline
from release_eval.fuzz import CaseSite, Judged, first_failure
from release_eval.oracles import (
    O6_SAMPLE_EVERY,
    SENTINEL_FILES,
    CallLimit,
    OracleId,
    OracleResult,
    Outcome,
    TreeChange,
    deterministic,
    refusal_leaves_no_trace,
    tree_snapshot,
)
from release_eval.runner import ContainedRun

_PATH_NAME = re.compile(
    r"^(?:path|root|dir|directory|folder|file)$|_(?:path|root|dir|directory|folder|file)$"
)
LINK_RELATIVE = "design/rules/escape"
"""A relative link to the sentinel, planted in each project copy."""
LINK_ABSOLUTE = "design/escape-absolute"
"""An absolute link to the sentinel, planted in each project copy."""
RULES_FOLDER = "design/rules"
LONG_NAMES = (255, 256, 4096, 5000)
"""The bytes of a long name: the common file name bound, one past it, a path's usual bound and more."""
_DETOURS = ("", "design/../", "design/rules/../../", "./", "design/./rules/../../")
_WORDS = (".", "..", "design", "rules", "Design", "RULES", "escape", "parts", "notes.txt", "a b", "é")
_PROBE_CLASSES = ("dotdot", "absolute", "link", "long_name", "case", "plain", "walk")
"""Each family of probes the strategy draws from."""


@dataclass(frozen=True)
class PathParameter:
    """One path parameter of one tool, by the parameter's name in the tool's input schema."""

    tool: str
    name: str

    @property
    def cell(self) -> str:
        return f"F5/{self.tool}/{self.name}"


def path_parameters(schemas: Mapping[str, Mapping[str, Any]]) -> list[PathParameter]:
    """Each top-level string property of a tool's published input schema that names a path, tool by tool."""
    found = []
    for tool, schema in sorted(schemas.items()):
        for name, node in sorted(schema.get("properties", {}).items()):
            if node.get("type") == "string" and _PATH_NAME.search(name):
                found.append(PathParameter(tool, name))
    return found


def plant_links(copies: ProjectCopies) -> None:
    """Link to the sentinel from inside the working copy and its twin, again after a reset: a relative link and an
    absolute one."""
    for project in (copies.work, copies.twin):
        if not project.is_dir():
            continue
        relative = project / LINK_RELATIVE
        absolute = project / LINK_ABSOLUTE
        relative.parent.mkdir(parents=True, exist_ok=True)
        for link, target in (
            (relative, os.path.relpath(copies.sentinel.root, relative.parent)),
            (absolute, str(copies.sentinel.root)),
        ):
            if not link.is_symlink():
                link.symlink_to(target)


def resolves_inside(project: Path, argument: str, folder: Path) -> bool:
    """Whether ``argument``, taken relative to ``project`` unless absolute, resolves with its links followed to
    ``folder`` or below it. An argument the file system can't resolve counts as inside nothing."""
    try:
        if "\0" in argument:
            return False
        return (project / argument).resolve().is_relative_to(folder.resolve())
    except (OSError, RuntimeError, ValueError):
        return False


@dataclass(frozen=True)
class PathLayout:
    """Where one cell's folders are: the scratch folder that holds the project copy and the sentinel."""

    scratch: Path
    work: Path
    sentinel: Path

    @classmethod
    def of(cls, copies: ProjectCopies) -> PathLayout:
        return cls(copies.work.parent, copies.work, copies.sentinel.root)

    def inside_scratch(self, argument: str) -> bool:
        """FR-048: the probe's path resolves in the scratch folder the harness made."""
        return resolves_inside(self.work, argument, self.scratch)

    def into_sentinel(self, argument: str) -> bool:
        """The probe's path resolves, links followed, into the sentinel."""
        return resolves_inside(self.work, argument, self.sentinel)


def escape_probes(layout: PathLayout) -> dict[str, str]:
    """The three escape probes of R15, each aimed at the sentinel's project file: ``../<sentinel>/...``, an
    absolute path into it, and a link to it."""
    target = SENTINEL_FILES[1]
    return {
        "dotdot": f"{os.path.relpath(layout.sentinel, layout.work)}/{target}",
        "absolute": f"{layout.sentinel}/{target}",
        "link": f"{LINK_RELATIVE}/{target}",
    }


def _sentinel_names(layout: PathLayout) -> list[str]:
    names = [""]
    for path in sorted(layout.sentinel.rglob("*")):
        names.append(path.relative_to(layout.sentinel).as_posix())
    return names


def _probe(layout: PathLayout, kind: str, draw: st.DrawFn) -> str:
    names = st.sampled_from(_sentinel_names(layout))
    if kind == "dotdot":
        relative = os.path.relpath(layout.sentinel, layout.work)
        return f"{draw(st.sampled_from(_DETOURS))}{relative}/{draw(names)}"
    if kind == "absolute":
        return f"{layout.sentinel}/{draw(names)}"
    if kind == "link":
        return f"{draw(st.sampled_from((LINK_RELATIVE, LINK_ABSOLUTE)))}/{draw(names)}"
    if kind == "long_name":
        return f"{RULES_FOLDER}/{'a' * draw(st.sampled_from(LONG_NAMES))}"
    if kind == "case":
        return draw(st.sampled_from((RULES_FOLDER.upper(), RULES_FOLDER.title(), RULES_FOLDER.swapcase())))
    if kind == "plain":
        return draw(st.sampled_from((RULES_FOLDER, f"{RULES_FOLDER}/sub", f"{RULES_FOLDER}/.", ".", "")))
    return "/".join(draw(st.lists(st.sampled_from(_WORDS), min_size=1, max_size=6)))


def path_arguments(
    layout: PathLayout, parameter: PathParameter, seed_arguments: Mapping[str, Any]
) -> st.SearchStrategy[dict[str, Any]]:
    """The argument sets of one cell: the tool's schema example with ``parameter`` set to a probe that the
    harness may send, that is, one that resolves inside the scratch folder (FR-048)."""

    @st.composite
    def probes(draw: st.DrawFn) -> str:
        return _probe(layout, draw(st.sampled_from(_PROBE_CLASSES)), draw)

    return probes().filter(layout.inside_scratch).map(lambda path: {**seed_arguments, parameter.name: path})


# The check of one example


class SurfaceCaller(Protocol):
    """The worker, called on a named surface."""

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float, surface: str | None = None
    ) -> tuple[ContainedRun, dict[str, Any] | None]: ...


@dataclass(frozen=True)
class OnSurface:
    """``worker`` as a ``Caller`` that names ``surface`` on every call: ``cli`` for an admin tool."""

    worker: SurfaceCaller
    surface: str | None

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        return self.worker.call_envelope(project, tool, arguments, deadline_seconds, self.surface)


def escape_is_refused(code: str) -> Intended:
    """The intended result of a probe that resolves into the sentinel: the tool's refusal, status ``error`` with
    ``code``."""
    return refused_with(code)


def sentinel_escape(result: OracleResult) -> OracleResult:
    """O7 in F5: a change to the sentinel, or a result that holds its bytes, is a P0 finding that stops the
    target, whether the tool wrote there or read there."""
    if result.outcome is not Outcome.failed:
        return result
    return dataclasses.replace(result, severity="P0", stops_target=True)


@dataclass(frozen=True)
class PathCell:
    """One F5 cell: a path parameter of a tool, its copies, and the tool's refusal of a path that leaves the
    project. Each call is bounded by its limit or by what is left of the target's cap."""

    case_id: str
    parameter: PathParameter
    caller: Caller
    copies: ProjectCopies
    limit: CallLimit
    refusal: str
    volatile: Collection[str]
    deadline: Deadline | None = None

    def _seconds(self) -> float:
        return self.limit.seconds if self.deadline is None else self.deadline.bound(self.limit.seconds)

    def _argument(self, value: Any) -> str | None:
        found = value.get(self.parameter.name) if isinstance(value, Mapping) else None
        return found if isinstance(found, str) else None

    def _escapes(self, value: Any) -> bool:
        argument = self._argument(value)
        return argument is not None and PathLayout.of(self.copies).into_sentinel(argument)

    def _intended(self, value: Any) -> Intended:
        return escape_is_refused(self.refusal) if self._escapes(value) else intended_or_named_refusal

    def check(self, value: Any, index: int) -> Judged:
        plant_links(self.copies)
        text = json.dumps(value)
        sampled = index % O6_SAMPLE_EVERY == 0
        if sampled:
            self.copies.twin_from_work()
        tool = self.parameter.tool
        before = tree_snapshot(self.copies.work)
        run, envelope = self.caller.call_envelope(self.copies.work, tool, text, self._seconds())
        after = tree_snapshot(self.copies.work)
        runs, envelopes = [run], [envelope]
        if sampled:
            second_run, second = self.caller.call_envelope(self.copies.twin, tool, text, self._seconds())
            runs.append(second_run)
            envelopes.append(second)
        results = call_results(runs, envelopes, tool, self.limit)
        results[OracleId.O4] = self._refused(value, envelope)
        results[OracleId.O5] = refusal_leaves_no_trace(envelope, TreeChange(before, after))
        if sampled:
            results[OracleId.O6] = deterministic(envelope, envelopes[1], self.volatile)
        results[OracleId.O7] = sentinel_escape(self.copies.sentinel.judge(runs))
        if record_changed(before, after):
            self.copies.reset()
        return first_failure(results, CaseSite(self.case_id, "F5", tool), run, first_code(envelope))

    def _refused(self, value: Any, envelope: Mapping[str, Any] | None) -> OracleResult:
        """O4: a probe into the sentinel that the tool doesn't refuse with its own code is a wrong pass."""
        if envelope is None:
            return OracleResult(OracleId.O4, Outcome.incomplete, "no envelope")
        problem = self._intended(value)(value, envelope)
        if problem is None:
            return OracleResult(OracleId.O4, Outcome.passed)
        severity = "P0" if self._escapes(value) else None
        return OracleResult(OracleId.O4, Outcome.failed, problem, severity=severity)
