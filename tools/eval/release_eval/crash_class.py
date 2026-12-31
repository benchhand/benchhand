# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Crash classes (spec 017 FR-031, research R5) and their reproducer files.

A class is the triple of the broken oracle, the exception type or finding code (the case id for a failure with
neither), and the innermost ``benchhand*`` frame (the tool name for a stdio failure), hashed with SHA-256 to 12
hex digits. Failures of one class merge into one reproducer file, ``<target>/<class>.json``: the round keeps it
under its own scratch, and only a reviewed fix promotes it to ``tests/fuzz/corpus/<target>/`` (FR-030).

A saved input is rerun up to 10 times. The rerun count is recorded beside the failure and never lowers its
severity (edge case "A finding the round can't reproduce")."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

RERUN_LIMIT = 10
_PACKAGE = re.compile(r"benchhand(_[a-z0-9_]+)?")
_FRAME = re.compile(r'^\s*File "(?P<file>[^"]+)", line \d+, in (?P<function>\S+)', re.MULTILINE)


@dataclass(frozen=True)
class CrashClass:
    oracle: str
    cause: str
    """The exception type, else the finding code, else the case id."""
    site: str
    """The innermost ``benchhand*`` frame as ``<package path>:<function>``, else the tool name."""

    @property
    def digest(self) -> str:
        return hashlib.sha256(f"{self.oracle}\0{self.cause}\0{self.site}".encode()).hexdigest()[:12]


def benchhand_frame(file: str, function: str) -> str | None:
    """``benchhand_core/record/validate.py:validate`` for a frame in a ``benchhand`` or ``benchhand_*`` package,
    else None. The line is left out, so a moved line keeps its class."""
    parts = Path(file).parts
    for index in range(len(parts) - 2, -1, -1):
        if _PACKAGE.fullmatch(parts[index]):
            return f"{'/'.join(parts[index:])}:{function}"
    return None


def innermost_frame(frames: Iterable[tuple[str, str]]) -> str | None:
    """The innermost ``benchhand*`` frame of ``frames``, outermost first, as ``traceback`` lists them."""
    found = None
    for file, function in frames:
        found = benchhand_frame(file, function) or found
    return found


def traceback_frames(text: str) -> list[tuple[str, str]]:
    """The ``(file, function)`` of each frame of a printed traceback, such as a child's stderr."""
    return [(match["file"], match["function"]) for match in _FRAME.finditer(text)]


@dataclass(frozen=True)
class Failure:
    """One oracle failure of one case, with what it needs for its class and its reproducer."""

    oracle: str
    case_id: str
    target: str
    severity: str
    input: Any
    seed: int | None = None
    exception_type: str | None = None
    finding_code: str | None = None
    frames: tuple[tuple[str, str], ...] = ()
    tool: str | None = None
    twin: bool = False
    """The example ran the O6 twin call too, so its replay and shrink steps run it as well."""

    @property
    def crash_class(self) -> CrashClass:
        cause = self.exception_type or self.finding_code or self.case_id
        site = innermost_frame(self.frames) or self.tool or self.case_id
        return CrashClass(self.oracle, cause, site)


@dataclass(frozen=True)
class Reruns:
    """How a saved input fared on its reruns: the count run and whether one reproduced the failure."""

    count: int
    reproduced: bool


def rerun(replay: Callable[[], bool], limit: int = RERUN_LIMIT) -> Reruns:
    """Run ``replay`` until it reproduces the failure, at most ``limit`` times."""
    for count in range(1, limit + 1):
        if replay():
            return Reruns(count, True)
    return Reruns(limit, False)


@dataclass
class CrashClasses:
    """The failures of a round, merged by class: one entry and one reproducer file per class."""

    failures: dict[str, list[tuple[Failure, Reruns | None]]] = field(default_factory=dict)

    def add(self, failure: Failure, reruns: Reruns | None = None) -> bool:
        """Add ``failure``; True when its class is new to the round."""
        entries = self.failures.setdefault(failure.crash_class.digest, [])
        entries.append((failure, reruns))
        return len(entries) == 1

    def severity(self, digest: str) -> str:
        """The class's severity: the highest of its failures, P0 first. A rerun never lowers it."""
        return min(failure.severity for failure, _ in self.failures[digest])

    def write(self, root: Path) -> list[Path]:
        """Write each class's reproducer file under ``root`` as ``<target>/<class>.json``. A file another cell of the
        round already wrote for the class keeps its reproducers, and this cell's are added after them, each once; the
        file is replaced whole, so a crash mid-write never loses the earlier cell's."""
        written = []
        for digest, entries in sorted(self.failures.items()):
            first = entries[0][0]
            path = root / first.target / f"{digest}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            document = _merged(path, self._document(digest, entries))
            partial = path.with_name(f"{path.name}.partial")
            partial.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
            partial.replace(path)
            written.append(path)
        return written

    def _document(self, digest: str, entries: list[tuple[Failure, Reruns | None]]) -> Mapping[str, Any]:
        crash_class = entries[0][0].crash_class
        return {
            "class": digest,
            "signature": asdict(crash_class),
            "target": entries[0][0].target,
            "severity": self.severity(digest),
            "reproducers": [
                {
                    "case_id": failure.case_id,
                    "input": failure.input,
                    "seed": failure.seed,
                    "twin": failure.twin,
                    "reruns": None if reruns is None else asdict(reruns),
                }
                for failure, reruns in entries
            ],
        }


def _reproducer_key(reproducer: Mapping[str, Any]) -> str:
    return json.dumps([reproducer["case_id"], reproducer["input"], reproducer["seed"]], sort_keys=True)


def _merged(path: Path, document: Mapping[str, Any]) -> Mapping[str, Any]:
    """``document`` after the reproducer file already at ``path``, when there is one: its reproducers first, then
    each of ``document``'s it doesn't hold, at the higher severity of the two."""
    if not path.is_file():
        return document
    earlier = json.loads(path.read_text(encoding="utf-8"))
    reproducers = {_reproducer_key(item): item for item in earlier["reproducers"]}
    for item in document["reproducers"]:
        reproducers.setdefault(_reproducer_key(item), item)
    severity = min(earlier["severity"], document["severity"])
    return {**document, "severity": severity, "reproducers": list(reproducers.values())}
