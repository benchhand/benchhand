# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round report and its verdict (spec 017 FR-003, FR-004, FR-012, FR-018, FR-040 to FR-043, FR-050).

``build_report`` reads one round's folder, ``.git/agent-scratch/eval/<round>/``:

- ``manifest.json``, whose digest every result line and every evidence document must carry. The folder, the
  manifest's round and its tag's ``rc.N`` must agree, and the manifest must be no earlier round's: a round copied
  into a later folder is refused, not reported (FR-041);
- ``prerequisites.json``, the prerequisite check's answer for the release scope (FR-003), and ``steps.jsonl``, how
  each step of the round ended;
- every ``plan.jsonl`` (the cases a step meant to run) and ``results.jsonl`` (what it observed): the simple suite
  under ``simple/``, the fuzz targets under ``fuzz/``, the agent suite under ``agents/``, and the journeys, which an
  agent drives on demand (ADR-0031), as ``journey:<id>`` lines under ``journeys/``;
- ``budget.json`` (the fuzz cells' budgets) and each ``*-flags.json``, a fuzz target's observation of the flags it
  ran with (R11);
- the finding drafts, merged by ``release_eval.findings`` with the earlier rounds' ``findings.json`` and with the
  triage the round's own ``findings.json`` already holds, and ``accepted.json`` (the owner's acceptance of a P2
  finding, with the owner's words and date).

Missing or unread evidence is never a pass. A case's status follows its lines (FR-050): a result gives it; a start
with no result is ``incomplete``, and a planned or required case with no line is ``unrun``. The required cases
stand without a plan: the four journeys of FR-018, each scope capability, each flag the round meant to turn on, and
a cell of each fuzz target. ``not-built`` stands only for a capability outside the release scope that the line names
with its phase, else it is ``fail`` (FR-003). An acceptance never changes a case's status (FR-040).

The verdict has the conditions of FR-043 that ADR-0031 left (item 4, the coverage table, is gone), item 1 in two:
``capabilities`` and ``suites_ran``. ``write_report`` replaces ``findings.json`` and ``report.md`` whole, and only
when ``findings.json`` is still what the report read."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from benchhand_core.storage.atomic import write_atomic

from release_eval import findings as findings_module
from release_eval.budget import ROUND_BUDGETS
from release_eval.results import manifest_digest

STATUSES = ("pass", "fail", "blocked", "incomplete", "not-built", "unrun")
EXPECTED_STEPS = ("simple", "fuzz", "agents")
"""The steps whose completion item 1 needs; a step with no line in ``steps.jsonl`` didn't run."""
REQUIRED_KINDS = ("simple", "fuzz", "agent", "journey")
REQUIRED_JOURNEYS = ("migration", "lamp-arm", "assembly", "change-after-freeze")
"""FR-018's journeys, each a ``journey:<id>`` case whatever the round planned."""
REQUIRED_FUZZ_TARGETS = tuple(sorted({target for target, _ in ROUND_BUDGETS}, key=lambda name: int(name[1:])))
"""The targets with a budget in the spec's Fuzz budgets table: each needs a cell, ``<target>/...``, in the
budget report."""
CONDITIONS = ("capabilities", "suites_ran", "no_open_p0_p1", "p2_resolved", "fuzz_budgets", "agent_tasks")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CLASS = re.compile(r"^[0-9a-f]{12}$")
_TAG = re.compile(r"^rc/v\d+\.\d+\.\d+-rc\.(?P<number>[1-9]\d*)$")
_CELL_COUNTS = ("unspent", "incomplete", "replay_incomplete")
SECTIONS = (
    "Manifest",
    "Plan",
    "Results by suite",
    "Fuzz budgets spent",
    "Findings",
    "Accepted findings",
    "Verdict",
)


class ReportRefusedError(ValueError):
    """The round can't be reported: its identity doesn't hold, or a file the report would replace can't be read
    or changed under it."""


@dataclass(frozen=True)
class Rejected:
    """A result line or evidence document the report refused, with why: ``manifest_mismatch``,
    ``earlier_candidate`` or ``unreadable``."""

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


@dataclass(frozen=True)
class Evidence:
    """What the report read besides the result lines: the budget report, the open findings the replay couldn't
    run, and the earlier summaries it couldn't read."""

    budgets: Mapping[str, Any] | None
    unreplayable: Sequence[str] = ()
    earlier_unread: Sequence[str] = ()

    def budget_problems(self) -> list[str]:
        """Why FR-043 item 5's budgets don't hold: no budget report, a required target with no cell, a cell with a
        count that isn't exactly 0, or an open reproducer the replay can't run."""
        if self.budgets is None:
            return ["no budget report of this candidate"]
        problems = [
            f"{target}: no cell"
            for target in REQUIRED_FUZZ_TARGETS
            if not any(name.startswith(f"{target}/") for name in self.budgets)
        ]
        problems += [f"{name}: not spent" for name, cell in sorted(self.budgets.items()) if not _spent(cell)]
        return problems + [f"{digest}: a seed-only reproducer, not replayed" for digest in self.unreplayable]


def _spent(cell: Any) -> bool:
    return isinstance(cell, dict) and all(
        type(cell.get(key)) is int and cell[key] == 0 for key in _CELL_COUNTS
    )


@dataclass
class RoundReport:
    manifest: dict[str, Any]
    prerequisites: dict[str, Any]
    cases: list[Case]
    rejected: list[Rejected]
    steps: dict[str, str]
    evidence: Evidence
    findings: list[dict[str, Any]]
    accepted: dict[str, dict[str, str]]
    verdict: Verdict
    previous: bytes | None = None
    """The bytes of the round's ``findings.json`` as the report read them, None when there was none."""
    sections: list[tuple[str, str]] = field(default_factory=list)

    @property
    def budgets(self) -> Mapping[str, Any]:
        return self.evidence.budgets or {}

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
    key = "step" if name == "steps.jsonl" else "case"
    accepted, rejected = [], []
    for path in sorted(round_dir.rglob(name)):
        relative = path.relative_to(round_dir).as_posix()
        for text, line in _jsonl(path):
            if line is None or not isinstance(line.get(key), str):
                rejected.append(Rejected("unreadable", relative, text))
            elif line.get("manifest") == digest:
                accepted.append(line)
            else:
                reason = "earlier_candidate" if line.get("manifest") in earlier else "manifest_mismatch"
                rejected.append(Rejected(reason, relative, text))
    return accepted, rejected


def _bound(path: Path, digest: str, rejected: list[Rejected]) -> dict[str, Any] | None:
    """The document at ``path`` when it is a JSON object with the manifest's digest; else None, and an absent file
    aside, the refusal in ``rejected``."""
    document = _read_json(path)
    if isinstance(document, dict) and document.get("manifest") == digest:
        return document
    if path.exists():
        reason = "unreadable" if not isinstance(document, dict) else "manifest_mismatch"
        rejected.append(Rejected(reason, path.name, ""))
    return None


def normalised_status(line: Mapping[str, Any], scope: Iterable[str]) -> str:
    """A line's status as the report counts it: an unknown status, and a ``not-built`` that doesn't name a
    capability outside the release scope with its phase, are ``fail`` (FR-003, FR-014)."""
    status = line.get("status")
    if status not in STATUSES:
        return "fail"
    capability = line.get("capability")
    outside = isinstance(capability, str) and bool(capability) and capability not in set(scope)
    if status == "not-built" and not (outside and line.get("phase")):
        return "fail"
    return str(status)


def case_statuses(
    plan: Iterable[Mapping[str, Any]], lines: Iterable[Mapping[str, Any]], scope: Iterable[str] = ()
) -> list[Case]:
    """Each planned case and each case a line names, with its status (FR-050): the last result wins, a start with
    no result is ``incomplete``, and a case with no line is ``unrun``."""
    kinds = {item["case"]: item.get("kind", "suite") for item in plan if isinstance(item.get("case"), str)}
    final: dict[str, str] = dict.fromkeys(kinds, "unrun")
    for line in lines:
        case = line["case"]
        kinds.setdefault(case, line.get("kind", "suite"))
        if line.get("event") == "start":
            final[case] = "incomplete" if final.get(case, "unrun") == "unrun" else final[case]
        else:
            final[case] = normalised_status(line, scope)
    return [Case(case, kinds[case], final[case]) for case in sorted(final)]


def frozen_scope(prerequisites: Mapping[str, Any] | None) -> tuple[list[str], list[str]] | None:
    """The scope and the planned flags of a well-formed prerequisite answer, else None."""
    if prerequisites is None:
        return None
    scope, planned = prerequisites.get("scope"), prerequisites.get("flags_planned")
    if not isinstance(prerequisites.get("capabilities"), dict):
        return None
    if not isinstance(scope, list) or not isinstance(planned, list) or not scope:
        return None
    if not all(isinstance(name, str) and name for name in [*scope, *planned]):
        return None
    return list(dict.fromkeys(scope)), list(dict.fromkeys(planned))


def flags_observed(round_dir: Path, digest: str, rejected: list[Rejected]) -> dict[str, str]:
    """Each flag a fuzz target observed, from the ``*-flags.json`` that carry the digest: ``pass`` when every
    observation of it was ``on``, else ``fail``."""
    seen: dict[str, str] = {}
    for path in sorted(round_dir.glob("*-flags.json")):
        for flag, value in (_bound(path, digest, rejected) or {}).items():
            if flag != "manifest":
                status = "pass" if value == "on" else "fail"
                seen[flag] = "fail" if seen.get(flag) == "fail" else status
    return seen


def _prerequisite_cases(
    prerequisites: Mapping[str, Any] | None, manifest: Mapping[str, Any], flags: Mapping[str, str]
) -> list[Case]:
    """A case per scope capability, ``pass`` only for an ``ok`` row and ``unrun`` without one (FR-003); a case per
    planned flag, ``pass`` only when a target observed it on (R11); a ``prerequisites`` case, ``unrun``, when the
    answer is absent, of another candidate or malformed; and a ``blocked`` case per FreeCAD or kernel the runner
    didn't find."""
    frozen = frozen_scope(prerequisites)
    if frozen is None or prerequisites is None:
        cases = [Case("prerequisites", "prerequisite", "unrun")]
    else:
        rows = prerequisites["capabilities"]
        cases = [
            Case(f"capability:{name}", "prerequisite", _row_status(rows.get(name))) for name in frozen[0]
        ]
        cases += [Case(f"flag:{name}", "prerequisite", flags.get(name, "unrun")) for name in frozen[1]]
    found = manifest["found"]
    missing = [("freecad", found["freecad"])] + [
        (f"kernel:{k}", v) for k, v in sorted(found["kernels"].items())
    ]
    return cases + [
        Case(f"runner:{name}", "prerequisite", "blocked") for name, value in missing if value is None
    ]


def _row_status(row: Any) -> str:
    if not isinstance(row, dict):
        return "unrun"
    return "pass" if row.get("state") == "ok" else "fail"


def _accepted(round_dir: Path) -> dict[str, dict[str, str]]:
    """The owner's acceptances by class. An entry without the owner's words as text, or without a real date, or
    for no crash class, doesn't count (FR-040)."""
    entries = _read_json(round_dir / "accepted.json")
    accepted = {}
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and _acceptance_holds(entry):
            accepted[entry["class"]] = {"words": entry["words"], "date": entry["date"]}
    return accepted


def _acceptance_holds(entry: Mapping[str, Any]) -> bool:
    words, when, digest = entry.get("words"), entry.get("date"), entry.get("class")
    if not (isinstance(words, str) and words.strip() and isinstance(digest, str) and _CLASS.match(digest)):
        return False
    if not (isinstance(when, str) and _DATE.match(when)):
        return False
    try:
        date.fromisoformat(when)
    except ValueError:
        return False
    return True


def compute_verdict(
    cases: Sequence[Case],
    steps: Mapping[str, str],
    evidence: Evidence,
    findings: Sequence[Mapping[str, Any]],
    accepted: Mapping[str, Any],
) -> Verdict:
    """FR-043's conditions. An accepted P2 finding stops blocking, but a failed required case stays failed
    (FR-040). A finding closed without its regression test still blocks, and an earlier summary that couldn't be
    read fails items 2 and 3: what it holds is unknown."""
    status = Counter(case.status for case in cases)
    kinds = {case.kind for case in cases}
    agents = [case for case in cases if case.kind == "agent"]
    pending = [finding for finding in findings if findings_module.unresolved(finding)]
    prerequisites = [c for c in cases if c.kind == "prerequisite" and not c.id.startswith("runner:")]
    conditions = {
        "capabilities": any(c.id.startswith("capability:") for c in prerequisites)
        and all(c.status == "pass" for c in prerequisites),
        "suites_ran": all(steps.get(step) == "complete" for step in EXPECTED_STEPS)
        and set(REQUIRED_KINDS) <= kinds
        and not status["unrun"] + status["incomplete"] + status["blocked"],
        "no_open_p0_p1": not evidence.earlier_unread
        and not any(f["severity"] in ("P0", "P1") for f in pending),
        "p2_resolved": not evidence.earlier_unread
        and not status["fail"]
        and all(f["status"] == "open" and f["class"] in accepted for f in pending if f["severity"] == "P2"),
        "fuzz_budgets": not evidence.budget_problems() and not any(f["new_class"] for f in findings),
        "agent_tasks": bool(agents) and all(case.status == "pass" for case in agents),
    }
    state = (
        "incomplete" if not conditions["suites_ran"] else "clean" if all(conditions.values()) else "not-clean"
    )
    return Verdict(state, conditions)


def _steps(round_dir: Path, digest: str, earlier: Iterable[str]) -> tuple[dict[str, str], list[Rejected]]:
    lines, rejected = read_results(round_dir, digest, earlier, "steps.jsonl")
    return {line["step"]: line["state"] for line in lines if "step" in line and "state" in line}, rejected


def _earlier_manifests(earlier_dirs: Sequence[Path]) -> dict[str, tuple[str, Any]]:
    """Each earlier round's manifest digest with its tag, by folder name."""
    found = {}
    for path in earlier_dirs:
        manifest = path / "manifest.json"
        if manifest.is_file():
            document = _read_json(manifest)
            found[path.name] = (manifest_digest(manifest), (document or {}).get("tag"))
    return found


def check_identity(
    round_dir: Path, manifest: Mapping[str, Any], digest: str, earlier: Mapping[str, Any]
) -> None:
    """Refuse a round whose folder, manifest round and tag disagree, or whose manifest or tag is an earlier
    round's: its results would be another candidate's (FR-041)."""
    name, tag = round_dir.name, manifest.get("tag")
    matched = _TAG.match(tag) if isinstance(tag, str) else None
    if manifest.get("round") != name or matched is None or f"rc{matched['number']}" != name:
        raise ReportRefusedError(
            f"{round_dir}: the folder, the manifest's round {manifest.get('round')!r} and its tag {tag!r} disagree"
        )
    for folder, (earlier_digest, earlier_tag) in earlier.items():
        if digest == earlier_digest or tag == earlier_tag:
            raise ReportRefusedError(
                f"{round_dir}: its manifest is the one of {folder}; a round reuses no result"
            )


def _previous_findings(
    round_dir: Path, manifest: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, bytes | None]:
    """The round's own ``findings.json`` and its bytes. One that can't be read, or is another round's, is refused,
    never replaced: it may hold the only copy of the triage."""
    path = round_dir / "findings.json"
    if not path.exists():
        return None, None
    try:
        data = path.read_bytes()
        document = findings_module.parse_findings(data, path)
    except (findings_module.FindingsError, OSError) as error:
        raise ReportRefusedError(f"{error}; restore it, or move it aside to rebuild it") from error
    if (document["round"], document["tag"]) != (manifest["round"], manifest["tag"]):
        raise ReportRefusedError(f"{path} is the findings of {document['round']}, not of {manifest['round']}")
    return document, data


def _manifest(round_dir: Path) -> tuple[dict[str, Any], str]:
    manifest = _read_json(round_dir / "manifest.json")
    if not isinstance(manifest, dict):
        raise FileNotFoundError(f"{round_dir} has no readable manifest.json")
    return manifest, manifest_digest(round_dir / "manifest.json")


def build_report(round_dir: Path, earlier_dirs: Sequence[Path] = ()) -> RoundReport:
    """The report of the round in ``round_dir``; ``earlier_dirs`` are the earlier rounds' folders, oldest first.
    A round with no readable manifest raises: nothing could be checked against it. One whose identity doesn't
    hold, or whose own ``findings.json`` can't be read, raises ``ReportRefusedError``."""
    manifest, digest = _manifest(round_dir)
    earlier_manifests = _earlier_manifests(earlier_dirs)
    check_identity(round_dir, manifest, digest, earlier_manifests)
    earlier_digests = [value[0] for value in earlier_manifests.values()]
    lines, rejected = read_results(round_dir, digest, earlier_digests)
    steps, refused = _steps(round_dir, digest, earlier_digests)
    rejected += refused
    prerequisites = _bound(round_dir / "prerequisites.json", digest, rejected)
    frozen = frozen_scope(prerequisites)
    plan = [line for path in sorted(round_dir.rglob("plan.jsonl")) for _, line in _jsonl(path) if line]
    plan += [{"case": f"journey:{name}", "kind": "journey"} for name in REQUIRED_JOURNEYS]
    flags = flags_observed(round_dir, digest, rejected)
    cases = case_statuses(plan, lines, frozen[0] if frozen else ()) + _prerequisite_cases(
        prerequisites, manifest, flags
    )
    earlier, unread = findings_module.read_earlier(path / "findings.json" for path in earlier_dirs)
    previous, previous_bytes = _previous_findings(round_dir, manifest)
    findings = findings_module.keep_triage(
        findings_module.build_findings(
            findings_module.read_drafts(round_dir), manifest["tag"], manifest["round"], earlier
        ),
        previous,
    )
    cells = (_bound(round_dir / "budget.json", digest, rejected) or {}).get("cells")
    evidence = Evidence(
        cells if isinstance(cells, dict) else None, findings_module.unreplayable(earlier), unread
    )
    accepted = _accepted(round_dir)
    report = RoundReport(
        manifest,
        prerequisites or {},
        cases,
        rejected,
        steps,
        evidence,
        findings,
        accepted,
        compute_verdict(cases, steps, evidence, findings, accepted),
        previous_bytes,
    )
    report.sections = _sections(report)
    return report


def write_report(round_dir: Path, earlier_dirs: Sequence[Path] = ()) -> RoundReport:
    """``findings.json`` and ``report.md`` in ``round_dir``, from ``build_report``, each replaced whole: a kill
    leaves the earlier file or the new one. ``findings.json`` is replaced only while it still holds what the report
    read, so an edit made meanwhile is refused, not lost."""
    report = build_report(round_dir, earlier_dirs)
    document = findings_module.findings_document(
        report.manifest["round"], report.manifest["tag"], report.findings, report.verdict.clean
    )
    path = round_dir / "findings.json"

    def unchanged() -> None:
        now = path.read_bytes() if path.exists() else None
        if now != report.previous:
            raise ReportRefusedError(f"{path} changed while the report ran; run the report again")

    data = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
    write_atomic(path, data, before_replace=unchanged)
    write_atomic(round_dir / "report.md", report.markdown().encode("utf-8"))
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
        f"- Capability {name}: {fact.get('state')} {fact.get('reason', '')}".rstrip()
        for name, fact in report.prerequisites.get("capabilities", {}).items()
        if isinstance(fact, dict)
    ]
    statuses = {case.id: case.status for case in report.cases}
    rows += [
        f"- Flag to turn on: {flag}, {'observed on' if statuses.get(f'flag:{flag}') == 'pass' else 'not observed on'}"
        for flag in report.prerequisites.get("flags_planned", [])
    ]
    rows += [f"- Step {step}: {report.steps.get(step, 'did not run')}" for step in EXPECTED_STEPS]
    rows += [f"- Journey {name}: {statuses[f'journey:{name}']}" for name in REQUIRED_JOURNEYS]
    rows += [f"- Earlier findings unreadable: {path}" for path in report.evidence.earlier_unread]
    rejected = Counter(item.reason for item in report.rejected)
    rows += [f"- Rejected result lines, {reason}: {count}" for reason, count in sorted(rejected.items())]
    return "\n".join(rows)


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
        if isinstance(cell, dict)
    ]
    rows += [f"- Problem: {problem}" for problem in report.evidence.budget_problems()]
    return "\n".join(rows) or "- No budget report"


def _findings_body(report: RoundReport) -> str:
    rows = [
        f"- {f['class']} {f['severity']} {f['oracle']} {f['status']}"
        + (" reopened" if f["reopened"] else " new class" if f["new_class"] else " carried forward")
        + f", bead {f.get('bead') or 'none'}, regression test {f.get('regression_test') or 'none'}"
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
