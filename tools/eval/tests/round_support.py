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
from release_eval.report import REQUIRED_FUZZ_TARGETS, REQUIRED_JOURNEYS
from release_eval.results import DIGEST_VARIABLE, bound_document, manifest_digest, result_line

TAG = "rc/v0.3.0-rc.10"
SCOPE = ("record-store", "job-service")
CELL = {"unspent": 0, "incomplete": 0, "replay_incomplete": 0, "budget": 1000, "counted": 1000, "failed": 0}
CELLS = {f"{target}/cell": CELL for target in REQUIRED_FUZZ_TARGETS}
"""A spent cell of every fuzz target with a budget."""
SIMPLE_CASE = "tests/test_cli_wide.py::test_a"
FUZZ_CASE = "tests/fuzz/test_f01.py::test_a"
FROZEN = {
    "scope": list(SCOPE),
    "simple": [SIMPLE_CASE],
    "fuzz": [FUZZ_CASE],
    "cells": {name: cell["budget"] for name, cell in CELLS.items()},
    "flags": ["jobs-start"],
}
"""The plan the cut froze, which the round writes into its manifest."""
FOUND = {"freecad": "1.0.2", "kernels": {"cadquery": "2.8.0"}, "hosts": {"claude": "2.0"}}


def a_failure(**changes: object) -> Failure:
    fields: dict[str, object] = {
        "oracle": "O1",
        "case_id": "F2-part-0007",
        "target": "F2",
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
    simple: dict[str, str] = field(default_factory=lambda: {SIMPLE_CASE: "pass"})
    fuzz: dict[str, str] = field(default_factory=lambda: {FUZZ_CASE: "pass"})
    agents: dict[str, str] = field(default_factory=lambda: {"A01": "pass", "A02": "pass"})
    journeys: dict[str, str] = field(
        default_factory=lambda: {f"journey:{name}": "pass" for name in REQUIRED_JOURNEYS}
    )
    steps: dict[str, str] = field(
        default_factory=lambda: {"simple": "complete", "fuzz": "complete", "agents": "complete"}
    )
    capabilities: dict[str, str] = field(default_factory=lambda: dict.fromkeys(SCOPE, "ok"))
    scope: tuple[str, ...] | None = None
    """The frozen scope, when it isn't the capabilities' own names."""
    flags_planned: list[str] = field(default_factory=lambda: ["jobs-start"])
    flags_seen: dict[str, str] = field(default_factory=lambda: {"jobs-start": "on"})
    budget: dict[str, Any] | None = field(default_factory=lambda: dict(CELLS))
    found: dict[str, Any] = field(default_factory=lambda: dict(FOUND))
    failures: list[Failure] = field(default_factory=list)
    frozen: dict[str, Any] | None = field(default_factory=lambda: json.loads(json.dumps(FROZEN)))
    """The manifest's frozen plan; None for a manifest without one."""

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
            benchhand=str(self.benchhand),
            frozen=self.frozen,
        )

    @property
    def benchhand(self) -> Path:
        """The candidate's executable the manifest names: the one ``Installation(root / "venv", ...)`` gives."""
        return (self.root / "venv" / "bin" / "benchhand").resolve()

    def write(self) -> Round:
        path = write_manifest(self.root, self.manifest())
        digest = manifest_digest(path)
        environ = {DIGEST_VARIABLE: digest}
        self.folder.joinpath("prerequisites.json").write_text(
            bound_document(
                environ,
                {
                    "scope": list(self.scope if self.scope is not None else self.capabilities),
                    "capabilities": {k: {"state": v, "reason": ""} for k, v in self.capabilities.items()},
                    "flags_planned": self.flags_planned,
                },
            )
        )
        self.lines(
            "steps.jsonl", [{"step": step, "state": state} for step, state in self.steps.items()], digest
        )
        suites = (
            ("simple", "simple", self.simple, "simple"),
            ("fuzz", "fuzz", self.fuzz, "fuzz"),
            ("agents", "agent-plan", self.agents, "agent"),
            ("journeys", "journeys", self.journeys, "journey"),
        )
        for folder, plan, cases, kind in suites:
            self.lines(f"{folder}/results.jsonl", self._results(cases, kind), digest)
            self.lines(f"{plan}/plan.jsonl", [{"case": case, "kind": kind} for case in cases], None)
        for flag, state in self.flags_seen.items():
            self.folder.joinpath(f"f9-{flag}-flags.json").write_text(bound_document(environ, {flag: state}))
        if self.budget is not None:
            self.folder.joinpath("budget.json").write_text(bound_document(environ, {"cells": self.budget}))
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
            write_finding_draft(self.folder, reproducer, "F2/part", "an oracle failed")
