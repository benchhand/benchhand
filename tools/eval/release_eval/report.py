# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round report and its verdict (spec 017 FR-003, FR-004, FR-012, FR-040 to FR-043, FR-050).

``build_report`` reads one round's folder, ``.git/agent-scratch/eval/<round>/``:

- ``manifest.json``, whose digest every result line must carry. A line with another digest is rejected, and one that
  carries the digest of an earlier round's manifest is rejected as a result of an earlier candidate (FR-004, FR-041);
- ``prerequisites.json``, the prerequisite check's answer for the release scope (FR-003), and ``steps.jsonl``, how
  each step of the round ended;
- every ``plan.jsonl`` (the cases a step meant to run) and ``results.jsonl`` (what it observed), and ``budget.json``
  (the fuzz cells' budgets);
- the finding drafts, merged by ``release_eval.findings`` with the earlier rounds' ``findings.json``, and
  ``accepted.json`` (the owner's acceptance of a P2 finding, with the owner's words and date).

A case's status follows its lines (FR-050): a result gives it; a start with no result is ``incomplete``, and a
planned case with no line is ``unrun``. ``not-built`` stands only for a capability outside the release scope that
names its phase, else it is ``fail`` (FR-003). An acceptance never changes a case's status (FR-040).

The verdict has the conditions of FR-043 that ADR-0031 left (item 4, the coverage table, is gone), item 1 in two:
``capabilities`` and ``suites_ran``."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from release_eval import findings as findings_module
from release_eval.results import manifest_digest

STATUSES = ("pass", "fail", "blocked", "incomplete", "not-built", "unrun")
EXPECTED_STEPS = ("fuzz", "agents")
"""The steps whose completion item 1 needs; a step with no line in ``steps.jsonl`` didn't run."""
REQUIRED_KINDS = ("fuzz", "agent")
CONDITIONS = ("capabilities", "suites_ran", "no_open_p0_p1", "p2_resolved", "fuzz_budgets", "agent_tasks")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SECTIONS = (
    "Manifest",
    "Plan",
    "Results by suite",
    "Fuzz budgets spent",
    "Findings",
    "Accepted findings",
    "Verdict",
)


@dataclass(frozen=True)
class Rejected:
    """A result line the report refused, with why: ``manifest_mismatch``, ``earlier_candidate`` or ``unreadable``."""

    reason: str
    path: str
    line: str


@dataclass(frozen=True)
class Case:
    id: str
    kind: str
    status: str


@dataclass(frozen=True)
class Verdict:
    state: str
    """``clean``, ``not-clean``, or ``incomplete`` when a step or a case didn't run to its end (SC-009)."""
    conditions: Mapping[str, bool]

    @property
    def clean(self) -> bool:
        return self.state == "clean"


@dataclass
class RoundReport:
    manifest: dict[str, Any]
    prerequisites: dict[str, Any]
    cases: list[Case]
    rejected: list[Rejected]
    steps: dict[str, str]
    budgets: dict[str, Any]
    findings: list[dict[str, Any]]
    accepted: dict[str, dict[str, str]]
    verdict: Verdict
    sections: list[tuple[str, str]] = field(default_factory=list)

    def markdown(self) -> str:
        """The report: one ``##`` section each of ``SECTIONS``."""
        return f"# Release eval, round {self.manifest['round']}\n\n" + "\n".join(
            f"## {title}\n\n{body}\n" for title, body in self.sections
        )


def _read_json(path: Path) -> Any:
    """``path``'s JSON, or None when it is missing or unreadable: every caller treats that as absent evidence."""
    try:
        return findings_module.load_json(path)
    except findings_module.FindingsError:
        return None


def _jsonl(path: Path) -> Iterable[tuple[str, dict[str, Any] | None]]:
    """Each non-blank line of ``path`` with its parsed object, or None for a line that isn't a JSON object."""
    for text in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if text.strip():
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            yield text, parsed if isinstance(parsed, dict) else None


def read_results(
    round_dir: Path, digest: str, earlier_digests: Iterable[str] = (), name: str = "results.jsonl"
) -> tuple[list[dict[str, Any]], list[Rejected]]:
    """The ``name`` lines under ``round_dir`` that carry ``digest``, and the lines refused (FR-004, FR-041)."""
    earlier = set(earlier_digests)
    accepted, rejected = [], []
    for path in sorted(round_dir.rglob(name)):
        relative = path.relative_to(round_dir).as_posix()
        for text, line in _jsonl(path):
            if line is None:
                rejected.append(Rejected("unreadable", relative, text))
            elif line.get("manifest") == digest:
                accepted.append(line)
            else:
                reason = "earlier_candidate" if line.get("manifest") in earlier else "manifest_mismatch"
                rejected.append(Rejected(reason, relative, text))
    return accepted, rejected


def normalised_status(line: Mapping[str, Any], scope: Iterable[str]) -> str:
    """A line's status as the report counts it: an unknown status and a ``not-built`` that isn't outside the
    release scope with its phase are ``fail`` (FR-003, FR-014)."""
    status = line.get("status")
    if status not in STATUSES:
        return "fail"
    if status == "not-built" and (line.get("capability") in set(scope) or not line.get("phase")):
        return "fail"
    return str(status)


def case_statuses(
    plan: Iterable[Mapping[str, Any]], lines: Iterable[Mapping[str, Any]], scope: Iterable[str] = ()
) -> list[Case]:
    """Each planned case and each case a line names, with its status (FR-050): the last result wins, a start with
    no result is ``incomplete``, and a case with no line is ``unrun``."""
    kinds = {item["case"]: item.get("kind", "suite") for item in plan}
    final: dict[str, str] = {case: "unrun" for case in kinds}
    for line in lines:
        case = line["case"]
        kinds.setdefault(case, line.get("kind", "suite"))
        if line.get("event") == "start":
            final[case] = "incomplete" if final.get(case, "unrun") == "unrun" else final[case]
        else:
            final[case] = normalised_status(line, scope)
    return [Case(case, kinds[case], final[case]) for case in sorted(final)]


def _prerequisite_cases(prerequisites: Mapping[str, Any], manifest: Mapping[str, Any]) -> list[Case]:
    """A case per scope capability (``fail`` unless ok, FR-003) and per FreeCAD or kernel the runner didn't find
    (``blocked``)."""
    found = manifest["found"]
    cases = [
        Case(f"capability:{name}", "prerequisite", "pass" if fact["state"] == "ok" else "fail")
        for name, fact in prerequisites.get("capabilities", {}).items()
    ]
    missing = [("freecad", found["freecad"])] + [
        (f"kernel:{k}", v) for k, v in sorted(found["kernels"].items())
    ]
    return cases + [
        Case(f"runner:{name}", "prerequisite", "blocked") for name, value in missing if value is None
    ]


def _accepted(round_dir: Path) -> dict[str, dict[str, str]]:
    """The owner's acceptances by class. An entry with no words or no date doesn't count (FR-040)."""
    entries = _read_json(round_dir / "accepted.json")
    accepted = {}
    for entry in entries if isinstance(entries, list) else []:
        if (
            isinstance(entry, dict)
            and str(entry.get("words", "")).strip()
            and _DATE.match(str(entry.get("date")))
        ):
            accepted[str(entry.get("class"))] = {"words": entry["words"], "date": entry["date"]}
    return accepted


def _budgets_spent(budgets: Mapping[str, Any]) -> bool:
    """At least one cell, each with its budget spent and no incomplete example or replay (FR-043 item 5)."""
    return bool(budgets) and all(
        cell.get("unspent", 1) == 0
        and cell.get("incomplete", 1) == 0
        and cell.get("replay_incomplete", 1) == 0
        for cell in budgets.values()
    )


def compute_verdict(
    cases: Sequence[Case],
    steps: Mapping[str, str],
    budgets: Mapping[str, Any],
    findings: Sequence[Mapping[str, Any]],
    accepted: Mapping[str, Any],
) -> Verdict:
    """FR-043's conditions. An accepted P2 finding stops blocking, but a failed required case stays failed
    (FR-040)."""
    status = Counter(case.status for case in cases)
    kinds = {case.kind for case in cases}
    agents = [case for case in cases if case.kind == "agent"]
    open_findings = [finding for finding in findings if finding["status"] == "open"]
    conditions = {
        "capabilities": all(
            c.status == "pass" for c in cases if c.kind == "prerequisite" and c.id.startswith("capability:")
        ),
        "suites_ran": all(steps.get(step) == "complete" for step in EXPECTED_STEPS)
        and set(REQUIRED_KINDS) <= kinds
        and not status["unrun"] + status["incomplete"] + status["blocked"],
        "no_open_p0_p1": not any(f["severity"] in ("P0", "P1") for f in open_findings),
        "p2_resolved": not status["fail"]
        and all(f["class"] in accepted for f in open_findings if f["severity"] == "P2"),
        "fuzz_budgets": _budgets_spent(budgets) and not any(f["new_class"] for f in findings),
        "agent_tasks": bool(agents) and all(case.status == "pass" for case in agents),
    }
    state = (
        "incomplete" if not conditions["suites_ran"] else "clean" if all(conditions.values()) else "not-clean"
    )
    return Verdict(state, conditions)


def _steps(round_dir: Path, digest: str, earlier: Iterable[str]) -> tuple[dict[str, str], list[Rejected]]:
    lines, rejected = read_results(round_dir, digest, earlier, "steps.jsonl")
    return {line["step"]: line["state"] for line in lines if "step" in line and "state" in line}, rejected


def build_report(round_dir: Path, earlier_dirs: Sequence[Path] = ()) -> RoundReport:
    """The report of the round in ``round_dir``; ``earlier_dirs`` are the earlier rounds' folders, oldest first.
    A round with no readable manifest raises: nothing could be checked against it."""
    manifest = _read_json(round_dir / "manifest.json")
    if not isinstance(manifest, dict):
        raise FileNotFoundError(f"{round_dir} has no readable manifest.json")
    digest = manifest_digest(round_dir / "manifest.json")
    earlier_digests = [
        manifest_digest(path / "manifest.json") for path in earlier_dirs if (path / "manifest.json").is_file()
    ]
    prerequisites = _read_json(round_dir / "prerequisites.json") or {}
    lines, rejected = read_results(round_dir, digest, earlier_digests)
    steps, refused = _steps(round_dir, digest, earlier_digests)
    plan = [line for path in sorted(round_dir.rglob("plan.jsonl")) for _, line in _jsonl(path) if line]
    cases = case_statuses(plan, lines, prerequisites.get("scope", [])) + _prerequisite_cases(
        prerequisites, manifest
    )
    earlier = [doc for path in earlier_dirs if isinstance(doc := _read_json(path / "findings.json"), dict)]
    findings = findings_module.build_findings(
        findings_module.read_drafts(round_dir), manifest["tag"], manifest["round"], earlier
    )
    budgets = _read_json(round_dir / "budget.json") or {}
    accepted = _accepted(round_dir)
    report = RoundReport(
        manifest,
        prerequisites,
        cases,
        rejected + refused,
        steps,
        budgets,
        findings,
        accepted,
        compute_verdict(cases, steps, budgets, findings, accepted),
    )
    report.sections = _sections(report)
    return report


def write_report(round_dir: Path, earlier_dirs: Sequence[Path] = ()) -> RoundReport:
    """``report.md`` and ``findings.json`` in ``round_dir``, from ``build_report``."""
    report = build_report(round_dir, earlier_dirs)
    document = findings_module.findings_document(
        report.manifest["round"], report.manifest["tag"], report.findings, report.verdict.clean
    )
    (round_dir / "findings.json").write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (round_dir / "report.md").write_text(report.markdown(), encoding="utf-8")
    return report


def _sections(report: RoundReport) -> list[tuple[str, str]]:
    bodies = (
        _manifest_body(report),
        _plan_body(report),
        _results_body(report),
        _budget_body(report),
        _findings_body(report),
        _accepted_body(report),
        _verdict_body(report),
    )
    return list(zip(SECTIONS, bodies, strict=True))


def _manifest_body(report: RoundReport) -> str:
    manifest = report.manifest
    wheels = "\n".join(f"  - {name}: {digest}" for name, digest in sorted(manifest["wheels"].items()))
    return (
        f"- Tag: {manifest['tag']} at {manifest['commit']}\n- Harness: {manifest['harness_revision']}\n"
        f"- Platform: {manifest['platform']}\n- Found: {json.dumps(manifest['found'], sort_keys=True)}\n- Wheels:\n{wheels}"
    )


def _plan_body(report: RoundReport) -> str:
    rows = [
        f"- Capability {name}: {fact['state']} {fact['reason']}".rstrip()
        for name, fact in report.prerequisites.get("capabilities", {}).items()
    ]
    rows += [f"- Flag turned on: {flag}" for flag in report.prerequisites.get("flags_on", [])]
    rows += [f"- Step {step}: {report.steps.get(step, 'did not run')}" for step in EXPECTED_STEPS]
    rejected = Counter(item.reason for item in report.rejected)
    rows += [f"- Rejected result lines, {reason}: {count}" for reason, count in sorted(rejected.items())]
    return "\n".join(rows) or "- Nothing planned"


def _results_body(report: RoundReport) -> str:
    kinds = sorted({case.kind for case in report.cases})
    rows = ["| Suite | " + " | ".join(STATUSES) + " |", "| --- |" + " --- |" * len(STATUSES)]
    for kind in kinds:
        count = Counter(case.status for case in report.cases if case.kind == kind)
        rows.append(f"| {kind} | " + " | ".join(str(count[status]) for status in STATUSES) + " |")
    rows += [f"- {case.status}: {case.id}" for case in report.cases if case.status != "pass"]
    return "\n".join(rows)


def _budget_body(report: RoundReport) -> str:
    rows = [
        f"- {name}: {cell.get('counted')} of {cell.get('budget')} counted, {cell.get('unspent')} unspent, {cell.get('incomplete')} incomplete, {cell.get('failed')} failed"
        for name, cell in sorted(report.budgets.items())
    ]
    return "\n".join(rows) or "- No budget report"


def _findings_body(report: RoundReport) -> str:
    rows = [
        f"- {f['class']} {f['severity']} {f['oracle']} {f['status']}"
        + (" reopened" if f["reopened"] else " new class" if f["new_class"] else " carried forward")
        for f in report.findings
    ]
    return "\n".join(rows) or "- None"


def _accepted_body(report: RoundReport) -> str:
    rows = [
        f"- {f['class']}: {report.accepted[f['class']]['words']} ({report.accepted[f['class']]['date']})"
        for f in report.findings
        if f["class"] in report.accepted
    ]
    return "\n".join(rows) or "- None"


def _verdict_body(report: RoundReport) -> str:
    rows = [f"- {name}: {'holds' if report.verdict.conditions[name] else 'fails'}" for name in CONDITIONS]
    return f"Verdict: {report.verdict.state}\n\n" + "\n".join(rows)
