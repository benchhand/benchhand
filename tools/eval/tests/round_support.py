# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A fixture round for the report, findings and round tests (spec 017): a folder shaped as ``task eval-round``
leaves it, built with the harness's own writers where it has them (``result_line``, ``CrashClasses``,
``write_finding_draft``), so the tests judge what the real round writes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from release_eval.crash_class import CrashClasses, Failure
from release_eval.fuzz import write_finding_draft
from release_eval.install import RoundManifest, write_manifest
from release_eval.results import manifest_digest, result_line

TAG = "rc/v0.3.0-rc.10"
SCOPE = ("record-store", "job-service")
CELL = {"unspent": 0, "incomplete": 0, "replay_incomplete": 0, "budget": 1000, "counted": 1000, "failed": 0}
FOUND = {"freecad": "1.0.2", "kernels": {"cadquery": "2.8.0"}, "hosts": {"claude": "2.0"}}


def a_failure(**changes: object) -> Failure:
    fields: dict[str, object] = {
        "oracle": "O1",
        "case_id": "F2-part-0007",
        "target": "f02_record_files",
        "severity": "P1",
        "input": {"document": "part: ["},
        "seed": 7,
        "exception_type": "KeyError",
        "tool": "record.read",
    }
    return Failure(**(fields | changes))  # type: ignore[arg-type]


@dataclass
class Round:
    """One fixture round's folder and the knobs a test turns before ``write`` finishes it."""

    root: Path
    number: int = 10
    fuzz: dict[str, str] = field(default_factory=lambda: {"tests/fuzz/test_f01.py::test_a": "pass"})
    agents: dict[str, str] = field(default_factory=lambda: {"A01": "pass", "A02": "pass"})
    steps: dict[str, str] = field(default_factory=lambda: {"fuzz": "complete", "agents": "complete"})
    capabilities: dict[str, str] = field(default_factory=lambda: dict.fromkeys(SCOPE, "ok"))
    budget: dict[str, Any] | None = field(default_factory=lambda: {"F1[record.read]": dict(CELL)})
    found: dict[str, Any] = field(default_factory=lambda: dict(FOUND))
    failures: list[Failure] = field(default_factory=list)

    @property
    def folder(self) -> Path:
        return self.root / f"rc{self.number}"

    @property
    def tag(self) -> str:
        return f"rc/v0.3.0-rc.{self.number}"

    def manifest(self) -> RoundManifest:
        return RoundManifest(
            f"rc{self.number}",
            self.tag,
            "a" * 40,
            {"benchhand-0.3.0rc10-py3-none-any.whl": "b" * 64},
            "c" * 40,
            "Linux-x86_64",
            self.found,
        )

    def write(self) -> Round:
        path = write_manifest(self.root, self.manifest())
        digest = manifest_digest(path)
        self.folder.joinpath("prerequisites.json").write_text(
            json.dumps(
                {
                    "scope": list(self.capabilities),
                    "capabilities": {k: {"state": v, "reason": ""} for k, v in self.capabilities.items()},
                    "flags_on": ["jobs-start"],
                }
            )
        )
        self.lines(
            "steps.jsonl", [{"step": step, "state": state} for step, state in self.steps.items()], digest
        )
        self.lines("fuzz/results.jsonl", self._results(self.fuzz, "fuzz"), digest)
        self.lines("agents/results.jsonl", self._results(self.agents, "agent"), digest)
        for name, cases, kind in (("fuzz", self.fuzz, "fuzz"), ("agent-plan", self.agents, "agent")):
            self.lines(f"{name}/plan.jsonl", [{"case": case, "kind": kind} for case in cases], None)
        if self.budget is not None:
            self.folder.joinpath("budget.json").write_text(json.dumps(self.budget))
        self.write_findings()
        return self

    @staticmethod
    def _results(cases: Mapping[str, str], kind: str) -> list[dict[str, Any]]:
        return [{"case": case, "kind": kind, "status": status} for case, status in cases.items()]

    def lines(self, name: str, items: list[dict[str, Any]], digest: str | None) -> None:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = [json.dumps(item) if digest is None else result_line(digest, item) for item in items]
        path.write_text("".join(f"{line}\n" for line in text))

    def append(self, name: str, line: str) -> None:
        with (self.folder / name).open("a") as file:
            file.write(line + "\n")

    def digest(self) -> str:
        return manifest_digest(self.folder / "manifest.json")

    def write_findings(self) -> None:
        classes = CrashClasses()
        for failure in self.failures:
            classes.add(failure)
        for reproducer in classes.write(self.folder / "corpus"):
            write_finding_draft(self.folder, reproducer, "F2[part]", "an oracle failed")
