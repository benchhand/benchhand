# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round report and its verdict (spec 017 FR-003, FR-004, FR-012, FR-018, FR-040 to FR-043, FR-050).

``build_report`` reads one round's folder, ``.git/agent-scratch/eval/<round>/``:

- ``manifest.json``, checked against its schema, whose digest every result line and every evidence document must
  carry. The folder, the manifest's round and its tag's ``rc.N`` must agree, and the manifest must be no earlier
  round's: a round copied into a later folder is refused, not reported (FR-041). Its ``frozen`` plan, which the
  round read from the tag's tree before any step ran, is what the results are reconciled against: the release
  scope, the simple and fuzz cases, and each fuzz cell with its budget. What a step collected never narrows it;
- ``prerequisites.json``, the prerequisite check's answer (FR-003), and ``steps.jsonl``, how each step ended;
- each suite's ``plan.jsonl`` (the cases a step meant to run) and ``results.jsonl`` (what it observed), from its
  own folder alone, which gives the case its kind (``SUITES``): the simple suite under ``simple/``, the fuzz
  targets under ``fuzz/``, the agent suite under ``agents/`` (its plan under ``agent-plan/``), and the journeys,
  which an agent drives on demand (ADR-0031), as ``journey:<id>`` lines under ``journeys/``;
- ``budget.json`` (the fuzz cells' budgets) and each ``*-flags.json``, a fuzz target's observation of the flags it
  ran with (R11);
- the finding drafts, merged by ``release_eval.findings`` with the earlier rounds' summaries and with the lead's
  ``triage.json``, and ``accepted.json`` (the owner's acceptance of a P2 finding, with the owner's words and date).

Missing or unread evidence is never a pass. A case's status follows its lines (FR-050): a result gives it; a start
with no result is ``incomplete``, and a planned or required case with no line is ``unrun``. The required cases are
the frozen plan's simple and fuzz cases, the four journeys of FR-018, each frozen scope capability and each flag the
manifest froze as planned, and each agent task a release requires that has no v8 port yet, or that the round's
harness holds no task file for, which is ``not-covered`` and never a pass (``agent_tasks.PORTING_TASKS``,
``agent_tasks.REQUIRED_TASKS``); a required case needs ``pass``, and ``not-built``
is ``fail`` there. Elsewhere
``not-built`` stands only for a capability outside the frozen scope that the line names with its phase, else it is
``fail`` (FR-003). An acceptance never changes a case's status (FR-040).

The verdict has the conditions of FR-043 that ADR-0031 left (item 4, the coverage table, is gone), item 1 in two:
``capabilities`` and ``suites_ran``. ``write_report`` replaces ``findings.json`` and ``report.md`` whole, and only
when ``findings.json`` is still what the report generated and read; it never writes ``triage.json``."""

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
from jsonschema import Draft202012Validator

from release_eval import findings as findings_module
from release_eval.agent_tasks import PORTING_BEAD, PORTING_TASKS, RETIRED_TASKS
from release_eval.budget import ROUND_BUDGETS
from release_eval.coverage import RETIRED_TARGETS, not_covered, retired_cell, uncovered
from release_eval.install import MANIFEST_SCHEMA
from release_eval.results import manifest_digest

STATUSES = ("pass", "fail", "blocked", "incomplete", "not-built", "unrun", "retired", "not-covered")
"""A case's status. ``retired`` is a case the round plugin saw skipped for the cell that its suite and case id name
and ``coverage.uncovered`` retires (``coverage.retired_cell``): it is named not covered, never a pass, and is not
``unrun``, a case that never ran. A ``retired`` line for any other case reads as ``unrun``. ``not-covered`` is an
agent task a release requires that has no v8 port yet (``agent_tasks.PORTING_TASKS``): whatever a line says, it
is never a pass, so the agent tasks' condition fails; a ``not-covered`` line for any other case reads as
``unrun``."""
EXPECTED_STEPS = ("simple", "fuzz", "agents")
"""The steps whose completion item 1 needs; a step with no line in ``steps.jsonl`` didn't run."""
REQUIRED_KINDS = ("simple", "fuzz", "agent", "journey")
REQUIRED_JOURNEYS = ("migration", "lamp-arm", "assembly", "change-after-freeze")
"""FR-018's journeys, each a ``journey:<id>`` case whatever the round planned."""
REQUIRED_FUZZ_TARGETS = tuple(
    sorted({target for target, _ in ROUND_BUDGETS} - set(RETIRED_TARGETS), key=lambda name: int(name[1:]))
)
"""The targets with a budget in the spec's Fuzz budgets table, but the retired ones (``coverage.RETIRED_TARGETS``),
which the report names not covered: the frozen plan needs a cell, ``<target>/...``, of each."""
SUITES = (
    ("simple", "simple/plan.jsonl", "simple/results.jsonl"),
    ("fuzz", "fuzz/plan.jsonl", "fuzz/results.jsonl"),
    ("agent", "agent-plan/plan.jsonl", "agents/results.jsonl"),
    ("journey", None, "journeys/results.jsonl"),
)
"""Each suite's kind with the files its plan and its results come from, and no other: a line elsewhere in the
round's folder, a run's own output under ``agents/`` say, is never a result."""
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
    """What the report read besides the result lines: the budget report, the frozen plan's cells and budgets, the
    open findings the replay couldn't run, and the earlier summaries it couldn't read."""

    budgets: Mapping[str, Any] | None
    unreplayable: Sequence[str] = ()
    earlier_unread: Sequence[str] = ()
    planned: Mapping[str, int] | None = None
    """Each cell of the frozen plan with its budget; None when the manifest has no frozen plan."""

    def budget_problems(self) -> list[str]:
        """Why FR-043 item 5's budgets don't hold: no frozen plan or budget report, a required target the plan has
        no cell of, a planned cell the report lacks, has another budget for, or didn't spend to exactly 0, a cell
        outside the plan, a cell ``coverage.uncovered`` retires, whatever its line says, or an open reproducer the
        replay can't run."""
        if self.planned is None:
            return ["no frozen plan of the cells"]
        if self.budgets is None:
            return ["no budget report of this candidate"]
        problems = [
            f"{target}: no cell in the frozen plan"
            for target in REQUIRED_FUZZ_TARGETS
            if not any(name.startswith(f"{target}/") for name in self.planned)
        ]
        problems += [
            _cell_problem(name, budget, self.budgets.get(name))
            for name, budget in sorted(self.planned.items())
        ]
        problems += [
            f"{name}: not in the frozen plan" for name in sorted(self.budgets) if name not in self.planned
        ]
        problems += [
            f"{name}: not covered: {not_covered(name)}"
            for name in sorted(self.budgets)
            if name not in self.planned and not_covered(name) is not None
        ]
        problems = [problem for problem in problems if problem]
        return problems + [f"{digest}: a seed-only reproducer, not replayed" for digest in self.unreplayable]


def _cell_problem(name: str, budget: int, cell: Any) -> str:
    if (why := not_covered(name)) is not None:
        return f"{name}: not covered: {why}"
    if cell is None:
        return f"{name}: no result"
    if not _spent(cell):
        return f"{name}: not spent"
    if type(cell.get("budget")) is not int or cell["budget"] != budget:
        return f"{name}: a budget of {cell.get('budget')!r}, not the frozen {budget}"
    return ""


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
    missing: dict[str, str] = field(default_factory=dict)
    """The agent tasks a release requires that the round's harness held no task file for, with why."""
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


def read_lines(
    path: Path, round_dir: Path, digest: str, earlier_digests: Iterable[str] = (), key: str = "case"
) -> tuple[list[dict[str, Any]], list[Rejected]]:
    """The lines of ``path`` that carry ``digest`` and name their ``key``, and the lines refused (FR-004,
    FR-041). A file that isn't there gives nothing."""
    if not path.is_file():
        return [], []
    earlier = set(earlier_digests)
    relative = path.relative_to(round_dir).as_posix()
    accepted, rejected = [], []
    for text, line in _jsonl(path):
        if line is None or not isinstance(line.get(key), str):
            rejected.append(Rejected("unreadable", relative, text))
        elif line.get("manifest") == digest:
            accepted.append(line)
        else:
            reason = "earlier_candidate" if line.get("manifest") in earlier else "manifest_mismatch"
            rejected.append(Rejected(reason, relative, text))
    return accepted, rejected


def read_results(
    round_dir: Path, digest: str, earlier_digests: Iterable[str] = ()
) -> tuple[list[dict[str, Any]], list[Rejected]]:
    """Each suite's result lines that carry ``digest``, each with its suite's kind, and the lines refused."""
    lines, rejected = [], []
    for kind, _, name in SUITES:
        found, refused = read_lines(round_dir / name, round_dir, digest, earlier_digests)
        lines += [{**line, "kind": kind} for line in found]
        rejected += refused
    return lines, rejected


def required_agent_tasks(round_dir: Path) -> dict[str, str]:
    """The agent tasks the round's plan holds required but with no task file to run, each with why: the round's
    harness held no file for one a release requires (``round.write_plan``). Each is ``not-covered``."""
    path = round_dir / "agent-plan" / "plan.jsonl"
    lines = [line for _, line in _jsonl(path)] if path.is_file() else []
    return {
        line["case"]: str(line["missing"])
        for line in lines
        if line is not None
        and isinstance(line.get("case"), str)
        and line.get("required") is True
        and isinstance(line.get("missing"), str)
    }


def read_plan(round_dir: Path) -> list[dict[str, str]]:
    """The case each suite's ``plan.jsonl`` names, with its suite's kind."""
    return [
        {"case": line["case"], "kind": kind}
        for kind, name, _ in SUITES
        if name is not None and (round_dir / name).is_file()
        for _, line in _jsonl(round_dir / name)
        if line is not None and isinstance(line.get("case"), str)
    ]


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
    if status == "retired" and retired_cell(line.get("kind"), line.get("case")) is None:
        return "unrun"
    if status == "not-covered":
        return "unrun"
    capability = line.get("capability")
    outside = isinstance(capability, str) and bool(capability) and capability not in set(scope)
    if status == "not-built" and not (outside and line.get("phase")):
        return "fail"
    return str(status)


def case_statuses(
    plan: Iterable[Mapping[str, Any]],
    lines: Iterable[Mapping[str, Any]],
    scope: Iterable[str] = (),
    required: Iterable[tuple[str, str]] = (),
    uncovered: Iterable[tuple[str, str]] = (),
) -> list[Case]:
    """Each planned case, each ``required`` one (a kind and a case), each ``uncovered`` one and each case a line
    names, with its status (FR-050): the last result wins, a start with no result is ``incomplete``, and a case
    with no line is ``unrun``. A required case is never ``not-built``: that is ``fail``. An ``uncovered`` case,
    required with no port to run, is ``not-covered`` whatever its lines say."""
    needed = set(required)
    final: dict[tuple[str, str], str] = dict.fromkeys(needed, "unrun")
    final |= {(item["kind"], item["case"]): "unrun" for item in plan}
    for line in lines:
        key = (line["kind"], line["case"])
        if line.get("event") == "start":
            final[key] = "incomplete" if final.get(key, "unrun") == "unrun" else final[key]
        else:
            final[key] = normalised_status(line, scope)
    final |= dict.fromkeys(uncovered, "not-covered")
    return [
        Case(case, kind, "fail" if (kind, case) in needed and status == "not-built" else status)
        for (kind, case), status in sorted(final.items(), key=lambda item: (item[0][1], item[0][0]))
    ]


def answer_of(prerequisites: Mapping[str, Any] | None) -> tuple[list[str], dict[str, Any], list[str]] | None:
    """The scope, the rows and the planned flags of a well-formed prerequisite answer, else None."""
    if prerequisites is None:
        return None
    scope, rows, planned = (prerequisites.get(key) for key in ("scope", "capabilities", "flags_planned"))
    if not isinstance(rows, dict) or not isinstance(scope, list) or not isinstance(planned, list):
        return None
    if not all(isinstance(name, str) and name for name in [*scope, *planned]):
        return None
    return list(scope), rows, list(dict.fromkeys(planned))


def frozen_of(manifest: Mapping[str, Any]) -> dict[str, Any] | None:
    """The manifest's frozen plan, which its schema checked; None when it has none."""
    frozen = manifest.get("frozen")
    return dict(frozen) if isinstance(frozen, dict) else None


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
    prerequisites: Mapping[str, Any] | None,
    frozen: Mapping[str, Any] | None,
    manifest: Mapping[str, Any],
    flags: Mapping[str, str],
) -> list[Case]:
    """A case per capability of the frozen scope, ``pass`` only for an ``ok`` row of the answer and ``unrun``
    without one (FR-003); a case per flag the manifest froze as planned, whatever the answer says, ``pass`` only when
    a target observed it on (R11); a ``plan`` case, ``unrun``, when the manifest has no frozen plan; a
    ``prerequisites`` case, ``unrun`` when the answer is absent, of another candidate or malformed, and ``fail``
    when it answers another scope or other planned flags than the frozen ones; and a ``blocked`` case per FreeCAD
    or kernel the runner didn't find."""
    if frozen is None:
        cases = [Case("plan", "prerequisite", "unrun")]
    else:
        cases = _frozen_cases(answer_of(prerequisites), frozen)
        cases += [Case(f"flag:{name}", "prerequisite", flags.get(name, "unrun")) for name in frozen["flags"]]
    found = manifest["found"]
    missing = [("freecad", found["freecad"])] + [
        (f"kernel:{k}", v) for k, v in sorted(found["kernels"].items())
    ]
    return cases + [
        Case(f"runner:{name}", "prerequisite", "blocked") for name, value in missing if value is None
    ]


def _frozen_cases(
    answer: tuple[list[str], dict[str, Any], list[str]] | None, frozen: Mapping[str, Any]
) -> list[Case]:
    """The capability cases and the ``prerequisites`` case of the answer against the frozen scope and flags."""
    if answer is None:
        return [Case("prerequisites", "prerequisite", "unrun")]
    answered, rows, planned = answer
    scope = frozen["scope"]
    cases = [Case(f"capability:{name}", "prerequisite", _row_status(rows.get(name))) for name in scope]
    same = answered == list(scope) and sorted(planned) == sorted(frozen["flags"])
    return cases if same else [*cases, Case("prerequisites", "prerequisite", "fail")]


def _row_text(prerequisites: Mapping[str, Any], case: str) -> str:
    rows = prerequisites.get("capabilities")
    row = rows.get(case.removeprefix("capability:")) if isinstance(rows, dict) else None
    if not isinstance(row, dict):
        return "no row in the prerequisite answer"
    return f"{row.get('state')} {row.get('reason', '')}".rstrip()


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
    kinds = {case.kind for case in cases if case.status != "not-covered"}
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
    lines, rejected = read_lines(round_dir / "steps.jsonl", round_dir, digest, earlier, "step")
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
    if document["digest"] != findings_module.content_digest(document):
        raise ReportRefusedError(
            f"{path} was edited by hand, and the report would replace it: move the edit to "
            f"{findings_module.TRIAGE_FILE}, then move {path.name} aside"
        )
    return document, data


def _triage(round_dir: Path) -> dict[str, dict[str, Any]]:
    try:
        return findings_module.read_triage(round_dir)
    except findings_module.FindingsError as error:
        raise ReportRefusedError(f"{error}; it holds the lead's triage, so fix it by hand") from error


def _manifest(round_dir: Path) -> tuple[dict[str, Any], str]:
    manifest = _read_json(round_dir / "manifest.json")
    if not isinstance(manifest, dict):
        raise FileNotFoundError(f"{round_dir} has no readable manifest.json")
    errors = sorted(
        Draft202012Validator(findings_module.load_json(MANIFEST_SCHEMA)).iter_errors(manifest), key=str
    )
    if errors:
        raise ReportRefusedError(
            f"{round_dir / 'manifest.json'} doesn't match its schema: {errors[0].message}; a round written by an"
            " older runner can't be reported: move its folder aside and run the round again"
        )
    return manifest, manifest_digest(round_dir / "manifest.json")


def build_report(
    round_dir: Path, earlier_dirs: Sequence[Path] = (), porting: Mapping[str, str] = PORTING_TASKS
) -> RoundReport:
    """The report of the round in ``round_dir``; ``earlier_dirs`` are the earlier rounds' folders, oldest first.
    ``porting`` holds the agent tasks a release requires that have no v8 port yet, each a ``not-covered`` case.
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
    frozen = frozen_of(manifest)
    required = [("journey", f"journey:{name}") for name in REQUIRED_JOURNEYS]
    required += [(kind, case) for kind in ("simple", "fuzz") for case in (frozen or {}).get(kind, [])]
    scope = frozen["scope"] if frozen else None
    flags = flags_observed(round_dir, digest, rejected)
    missing = required_agent_tasks(round_dir)
    uncovered = [("agent", task) for task in porting] + [("agent", task) for task in missing]
    cases = case_statuses(
        read_plan(round_dir), lines, scope or (), required, uncovered
    ) + _prerequisite_cases(prerequisites, frozen, manifest, flags)
    earlier, unread = findings_module.read_earlier_rounds(earlier_dirs)
    previous, previous_bytes = _previous_findings(round_dir, manifest)
    drafts = findings_module.read_drafts(round_dir)
    findings = findings_module.keep_triage(
        findings_module.build_findings(drafts, manifest["tag"], manifest["round"], earlier),
        previous,
        _triage(round_dir),
    )
    cells = (_bound(round_dir / "budget.json", digest, rejected) or {}).get("cells")
    evidence = Evidence(
        cells if isinstance(cells, dict) else None,
        findings_module.unreplayable(earlier),
        unread,
        frozen["cells"] if frozen else None,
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
        missing=missing,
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
    frozen = frozen_of(manifest)
    plan = (
        f"{len(frozen['scope'])} capabilities, {len(frozen['simple'])} simple cases, {len(frozen['fuzz'])} fuzz "
        f"cases, {len(frozen['cells'])} cells"
        if frozen
        else "none"
    )
    return (
        f"- Tag: {manifest['tag']} at {manifest['commit']}\n- Harness: {manifest['harness_revision']}\n"
        f"- Candidate benchhand: {manifest.get('benchhand', 'not named')}\n- Frozen plan: {plan}\n"
        f"- Platform: {manifest['platform']}\n- Found: {json.dumps(manifest['found'], sort_keys=True)}\n- Wheels:\n{wheels}"
    )


def _plan_body(report: RoundReport) -> str:
    statuses = {case.id: case.status for case in report.cases}
    rows = [
        f"- Capability {case.id.removeprefix('capability:')}: {_row_text(report.prerequisites, case.id)}"
        for case in report.cases
        if case.id.startswith("capability:")
    ]
    rows += [
        f"- Flag to turn on: {flag}, {'observed on' if statuses.get(f'flag:{flag}') == 'pass' else 'not observed on'}"
        for flag in (frozen_of(report.manifest) or {}).get("flags", [])
    ]
    rows += [f"- Step {step}: {report.steps.get(step, 'did not run')}" for step in EXPECTED_STEPS]
    rows += [f"- Journey {name}: {statuses[f'journey:{name}']}" for name in REQUIRED_JOURNEYS]
    rows += [
        f"- Agent task {case.id} required but not covered (porting: {PORTING_BEAD}): {PORTING_TASKS.get(case.id, '')}"
        for case in report.cases
        if case.kind == "agent" and case.status == "not-covered" and case.id not in report.missing
    ]
    rows += [
        f"- Agent task {task} required but not covered: {why}" for task, why in sorted(report.missing.items())
    ]
    rows += [f"- Agent task {task} not covered: {why}" for task, why in sorted(RETIRED_TASKS.items())]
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
        if isinstance(cell, dict) and not_covered(name) is None
    ]
    rows += [f"- Problem: {problem}" for problem in report.evidence.budget_problems()]
    rows += [
        f"- Retired target, not covered: {target}: {why}" for target, why in sorted(RETIRED_TARGETS.items())
    ]
    rows += [f"- Not covered: {name}: {why}" for name, why in sorted(uncovered().items())]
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
