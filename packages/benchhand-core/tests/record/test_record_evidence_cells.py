# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""rules/evidence_cells.py: each filled-in evidence cell of verification.csv names a current file the record
holds (FR-010 to FR-013, FR-039, FR-040). The location cases port the prototype's
test_evidence_paths.py `test_each_location_outside_the_record_is_refused` (reference_commit 412b5d9), judged
here by validate as well as by the assessment's PathJudge through the one shared rule."""

from __future__ import annotations

import csv
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import validate as validate_contract
from benchhand_core.record.evidence.path_judge import GitView, PathJudge, judge_all
from benchhand_core.record.evidence.paths import HOME, OUTSIDE, SCRATCH, PathQuery, Verdict
from benchhand_core.record.finding import Finding
from benchhand_core.record.validate import validate

FINDING_ID = "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json"
MATRIX = "design/verification.csv"
HEADER = ["requirement", "method", "criteria", "result", "evidence"]
SWEEP = "design/checks/sweep.json"
EVIDENCE_CODES = frozenset(
    {
        "verification.evidence_form",
        "verification.evidence_empty",
        "verification.evidence_location",
        "verification.evidence_not_regular",
        "verification.evidence_missing",
        "verification.evidence_unreadable",
    }
)


@pytest.fixture
def root(lamp_arm: Path) -> Path:
    """The lamp-arm project with one current evidence file, design/checks/sweep.json."""
    (lamp_arm / "design/checks").mkdir()
    (lamp_arm / SWEEP).write_text("{}\n", encoding="utf-8")
    return lamp_arm


def set_cells(root: Path, cells: dict[int, tuple[str, str]], header: list[str] = HEADER) -> None:
    """Give the data rows at the keys of `cells` their (result, evidence), the matrix written with `header`."""
    with (root / MATRIX).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for index, (result, evidence) in cells.items():
        rows[index] |= {"result": result, "evidence": evidence}
    with (root / MATRIX).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows([[row[name] for name in header] for row in rows])


def evidence_findings(root: Path) -> list[Finding]:
    return [finding for finding in validate(root) if finding.code in EVIDENCE_CODES]


def shown(findings: list[Finding]) -> list[tuple[str, str | None]]:
    return [(finding.code, finding.pointer) for finding in findings]


# --- form (FR-010) ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cell",
    ["TBD", "todo", "N/A", "None", "-", "  tbd  ", "<path to the sweep result>", f"{SWEEP}:"],
    ids=["TBD", "todo", "N/A", "None", "dash", "padded", "angle-brackets", "trailing-colon"],
)
def test_each_placeholder_form_gives_one_form_finding_on_a_row_that_is_not_pass(
    root: Path, cell: str
) -> None:
    set_cells(root, {0: ("planned", cell)})
    findings = evidence_findings(root)
    # a form fault is the cell's one finding: no location or existence finding follows it (FR-026)
    assert shown(findings) == [("verification.evidence_form", "/0/evidence")]
    validate_contract(FINDING_ID, findings[0].model_dump(mode="json", exclude_unset=True))


def test_a_path_that_only_contains_a_placeholder_word_is_no_placeholder(root: Path) -> None:
    (root / "design/checks/none").mkdir()
    (root / "design/checks/none/todo.json").write_text("{}\n", encoding="utf-8")
    set_cells(root, {0: ("pass", "design/checks/none/todo.json"), 1: ("pass", "design/checks/<draft>.json")})
    assert shown(evidence_findings(root)) == [("verification.evidence_missing", "/1/evidence")]


# --- an empty cell (FR-012) ------------------------------------------------------------------------------


def test_a_pass_row_with_an_empty_cell_gives_one_empty_finding_and_a_planned_one_none(root: Path) -> None:
    set_cells(root, {0: ("pass", ""), 1: ("pass", "   "), 2: ("planned", "")})
    findings = evidence_findings(root)
    assert shown(findings) == [
        ("verification.evidence_empty", "/0/evidence"),
        ("verification.evidence_empty", "/1/evidence"),
    ]
    assert findings[0].message == "row 0 (line 2) states pass with no evidence: name the file that shows it"


def test_a_row_whose_result_breaks_its_contract_gets_no_empty_finding(root: Path) -> None:
    set_cells(root, {0: ("PASSED", "")})
    findings = validate(root)
    assert ("record.schema", "/0/result") in shown(findings)
    assert evidence_findings(root) == []


# --- location (FR-013, FR-040) ---------------------------------------------------------------------------

# evidence_paths.py's cases: each location outside the record, as a structured path (the cell is one path)
LOCATIONS = {
    "dotdot escape": ("../outside/result.json", OUTSIDE),
    "absolute outside": ("/etc/hosts.json", OUTSIDE),
    "home": ("~/measurements/result.csv", HOME),
    "tmp": ("/tmp/result.json", OUTSIDE),
    "var folders": ("/var/folders/ab/cd/result.json", OUTSIDE),
    "design/.cad scratch": ("design/.cad/builds.json", SCRATCH),
    "dotdot into scratch": ("design/../.cad-work/layout/regional_v1.py", SCRATCH),
    ".cad-work scratch": (".cad-work/layout/regional_v1.py", SCRATCH),
    "staged result": (".benchhand/staging/job-1/results/checks/LMP-0001/report.json", SCRATCH),
    "work scratch": (".benchhand/work/notes.txt", SCRATCH),
    "logs scratch": (".benchhand/logs/run.log", SCRATCH),
}


@pytest.mark.parametrize(("cell", "problem"), LOCATIONS.values(), ids=LOCATIONS.keys())
def test_each_location_outside_the_record_gives_one_location_finding_before_existence(
    root: Path, cell: str, problem: str
) -> None:
    # the in-project files exist, so only location refuses them
    for scratch in (
        "design/.cad/builds.json",
        ".cad-work/layout/regional_v1.py",
        ".benchhand/staging/job-1/results/checks/LMP-0001/report.json",
        ".benchhand/work/notes.txt",
        ".benchhand/logs/run.log",
    ):
        (root / scratch).parent.mkdir(parents=True, exist_ok=True)
        (root / scratch).write_text("scratch\n", encoding="utf-8")
    (root.parent / "outside").mkdir()
    (root.parent / "outside/result.json").write_text("outside\n", encoding="utf-8")
    set_cells(root, {0: ("planned", cell)})
    findings = evidence_findings(root)
    assert shown(findings) == [("verification.evidence_location", "/0/evidence")]
    assert findings[0].message.endswith(problem)


@pytest.mark.parametrize("cell", ["../outside/result.json", "~/measurements/result.csv", "OUTSIDE"])
def test_a_path_outside_the_project_is_named_as_outside_and_never_echoed(root: Path, cell: str) -> None:
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "result.json").write_text("outside\n", encoding="utf-8")
    cell = str(outside / "result.json") if cell == "OUTSIDE" else cell
    set_cells(root, {0: ("pass", cell)})
    [finding] = evidence_findings(root)
    text = finding.model_dump_json()
    assert finding.message.startswith("row 0 (line 2): the evidence path is ")
    for echoed in ("result.json", "measurements", str(root.parent), "outside/"):
        assert echoed not in text, text


def test_scratch_inside_the_project_is_named_by_its_project_path(root: Path) -> None:
    set_cells(root, {0: ("planned", "design/../.cad-work/layout/regional_v1.py")})
    [finding] = evidence_findings(root)
    assert finding.message == f"row 0 (line 2): evidence .cad-work/layout/regional_v1.py {SCRATCH}"


@pytest.mark.parametrize(
    "cell",
    [
        "design/../design/checks/sweep.json",
        "design//checks/sweep.json",
        "design/checks/..",
        "ABSOLUTE/design/../design/checks/sweep.json",
    ],
    ids=["dotdot-inside", "empty-part", "final-dotdot", "absolute-dotdot-inside"],
)
def test_a_path_inside_the_project_with_a_dotdot_or_empty_part_is_a_location_finding(
    root: Path, cell: str
) -> None:
    cell = cell.replace("ABSOLUTE", str(root.resolve()))
    set_cells(root, {0: ("pass", cell)})
    [finding] = evidence_findings(root)
    assert (finding.code, finding.pointer) == ("verification.evidence_location", "/0/evidence")
    assert finding.message == (
        "row 0 (line 2): the evidence path is not a plain path: name the file with no .. or empty part"
    )
    assert str(root.resolve()) not in finding.model_dump_json()


@pytest.mark.parametrize(
    "cell",
    [f"{SWEEP}/.", "design/checks/", "design/checks/.", ".", f"{SWEEP}/"],
    ids=["file-slash-dot", "trailing-slash", "folder-slash-dot", "dot", "file-trailing-slash"],
)
def test_a_cell_ending_in_a_dot_part_or_a_slash_is_a_form_finding_even_below_a_current_file(
    root: Path, cell: str
) -> None:
    set_cells(root, {0: ("pass", cell)})
    findings = evidence_findings(root)
    assert shown(findings) == [("verification.evidence_form", "/0/evidence")]
    assert findings[0].message.endswith("ends in a . part or a slash, not a file name")


def test_a_regular_file_whose_name_ends_in_a_period_is_a_current_file(root: Path) -> None:
    (root / f"{SWEEP}.").write_text("{}\n", encoding="utf-8")
    set_cells(root, {0: ("pass", f"{SWEEP}."), 1: ("pass", "design/checks/absent.json.")})
    findings = evidence_findings(root)
    assert shown(findings) == [("verification.evidence_missing", "/1/evidence")]
    assert findings[0].message == "row 1 (line 3): evidence design/checks/absent.json. does not exist"


@pytest.mark.parametrize("cell", [f"./{SWEEP}", "design/./checks/sweep.json", f"././{SWEEP}"])
def test_a_dot_part_before_the_file_name_names_the_current_file(root: Path, cell: str) -> None:
    set_cells(root, {0: ("pass", cell)})
    assert evidence_findings(root) == []


def test_an_absolute_path_inside_the_project_is_judged_as_the_project_path_it_names_and_never_echoed(
    root: Path,
) -> None:
    """evidence_paths.py:134-149: an absolute citation that lies inside the root is judged by the usual rules."""
    (root / "design/.cad").mkdir()
    (root / "design/.cad/builds.json").write_text("scratch\n", encoding="utf-8")
    absolute = root.resolve()
    cells = [
        SWEEP,
        "design/checks/absent.json",
        "design/.cad/builds.json",
        "design/checks",
    ]
    set_cells(root, {index: ("pass", f"{absolute}/{cell}") for index, cell in enumerate(cells)})
    findings = evidence_findings(root)

    assert shown(findings) == [
        ("verification.evidence_missing", "/1/evidence"),
        ("verification.evidence_location", "/2/evidence"),
        ("verification.evidence_not_regular", "/3/evidence"),
    ]
    assert findings[0].message == "row 1 (line 3): evidence design/checks/absent.json does not exist"
    assert findings[1].message == f"row 2 (line 4): evidence design/.cad/builds.json {SCRATCH}"
    for finding in findings:
        assert str(absolute) not in finding.model_dump_json()


def test_an_absolute_path_through_another_spelling_of_the_project_folder_is_outside(
    root: Path, tmp_path: Path
) -> None:
    """Only the resolved project folder is the inside prefix: a cell spelled through the alias validate was given
    is outside, as a link the cell would follow."""
    alias = tmp_path / "alias"
    alias.symlink_to(root)
    set_cells(root, {0: ("pass", str(alias / SWEEP)), 1: ("pass", str(root.resolve() / SWEEP))})
    findings = [f for f in validate(alias) if f.code in EVIDENCE_CODES]
    assert shown(findings) == [("verification.evidence_location", "/0/evidence")]
    assert findings[0].message == f"row 0 (line 2): the evidence path {OUTSIDE}"


def test_a_project_folder_named_through_a_link_and_dotdot_has_only_its_resolved_spelling_inside(
    root: Path, tmp_path: Path
) -> None:
    """`elsewhere/link/../lamp-arm` resolves through the link to the project, but read as text it names
    `elsewhere/lamp-arm`, an unrelated folder. A cell under that lexical spelling, or written with the `..`, is
    outside; it is never walked as if it named the project's file."""
    base = tmp_path.resolve()
    (base / "x").mkdir()
    (base / "elsewhere").mkdir()
    (base / "elsewhere/link").symlink_to(base / "x")
    given = base / "elsewhere/link/../lamp-arm"
    assert given.resolve() == root.resolve()
    (base / "elsewhere/lamp-arm/design/checks").mkdir(parents=True)  # the lexical spelling: no sweep.json
    cells = [str(base / "elsewhere/lamp-arm" / SWEEP), f"{given}/{SWEEP}", str(root.resolve() / SWEEP)]
    set_cells(root, {index: ("pass", cell) for index, cell in enumerate(cells)})
    findings = [f for f in validate(given) if f.code in EVIDENCE_CODES]
    assert shown(findings) == [
        ("verification.evidence_location", "/0/evidence"),
        ("verification.evidence_location", "/1/evidence"),
    ]
    assert [f.message for f in findings] == [
        f"row 0 (line 2): the evidence path {OUTSIDE}",
        f"row 1 (line 3): the evidence path {OUTSIDE}",
    ]


def test_an_absolute_path_outside_the_project_is_outside_even_beside_it_or_under_its_prefix(
    root: Path,
) -> None:
    beside = root.parent / f"{root.name}-other"
    (beside / "design/checks").mkdir(parents=True)
    (beside / SWEEP).write_text("{}\n", encoding="utf-8")
    set_cells(root, {0: ("pass", str(beside / SWEEP)), 1: ("pass", f"{root.resolve()}/../{root.name}-other")})
    findings = evidence_findings(root)
    assert shown(findings) == [
        ("verification.evidence_location", "/0/evidence"),
        ("verification.evidence_location", "/1/evidence"),
    ]
    assert [finding.message for finding in findings] == [
        f"row 0 (line 2): the evidence path {OUTSIDE}",
        f"row 1 (line 3): the evidence path {OUTSIDE}",
    ]


TABLE = [
    *(cell for cell, _ in LOCATIONS.values()),
    ".benchhand/sealed/checks/v1/cad/result.json",
    SWEEP,
    "design/checks/absent.json",
    "design/checks",
]


@pytest.mark.parametrize("cell", TABLE)
def test_validate_and_the_path_judge_give_each_path_the_same_location_verdict(root: Path, cell: str) -> None:
    """FR-013: one location rule. PathJudge refuses a path by location (home, outside, scratch) exactly when
    validate gives it a location finding, with the same reason; its git step is not reached here."""
    set_cells(root, {0: ("planned", cell)})
    located = [
        finding for finding in evidence_findings(root) if finding.code == "verification.evidence_location"
    ]
    verdict = PathJudge(root, GitView(not_worktree=True)).judge(PathQuery(cell, True))
    if verdict.problem in (HOME, OUTSIDE, SCRATCH):
        assert [finding.message.endswith(verdict.problem) for finding in located] == [True]
    else:
        assert (verdict.problem, located) == (None, [])


def test_a_file_of_a_sealed_bundle_is_a_current_file(root: Path) -> None:
    """FR-012: a file below .benchhand/sealed/ is the record, so the evidence cell names a current file."""
    sealed = root / ".benchhand/sealed/checks/v1/cad/result.json"
    sealed.parent.mkdir(parents=True)
    sealed.write_text("{}\n", encoding="utf-8")
    set_cells(root, {0: ("pass", ".benchhand/sealed/checks/v1/cad/result.json")})
    assert shown(evidence_findings(root)) == []


# --- links and files that are not regular (FR-039) --------------------------------------------------------


def test_a_directory_and_a_fifo_give_a_not_regular_finding_without_blocking(root: Path) -> None:
    os.mkfifo(root / "design/checks/pipe.json")
    set_cells(root, {0: ("pass", "design/checks/pipe.json"), 1: ("pass", "design/checks")})
    findings = evidence_findings(root)
    assert shown(findings) == [
        ("verification.evidence_not_regular", "/0/evidence"),
        ("verification.evidence_not_regular", "/1/evidence"),
    ]
    assert findings[1].message == "row 1 (line 3): evidence design/checks is not a regular file"


def test_a_link_inside_the_project_is_followed_and_a_link_out_of_it_is_outside(root: Path) -> None:
    """ADR-0026: containment, not link identity. A link that resolves inside the project reads as the file it
    leads to; one that leads out is refused as outside the project."""
    checks = root / "design/checks"
    (checks / "to-sweep.json").symlink_to("sweep.json")
    outside = root.parent / "outside-target.json"
    outside.write_text("outside\n", encoding="utf-8")
    (checks / "to-outside.json").symlink_to(outside)
    set_cells(
        root, {0: ("pass", "design/checks/to-sweep.json"), 1: ("pass", "design/checks/to-outside.json")}
    )
    findings = evidence_findings(root)
    assert shown(findings) == [("verification.evidence_location", "/1/evidence")]
    assert findings[0].message == (
        "row 1 (line 3): evidence design/checks/to-outside.json resolves outside the project: cite a file "
        "inside it"
    )


def test_an_in_project_link_into_scratch_is_a_location_finding_and_an_alias_elsewhere_is_not(
    root: Path,
) -> None:
    """FR-013: the scratch rule applies to where a link leads as well as to the path the cell writes."""
    scratch = root / "design/.cad"
    scratch.mkdir()
    (scratch / "sweep.json").write_text("{}\n", encoding="utf-8")
    checks = root / "design/checks"
    (checks / "to-scratch.json").symlink_to("../.cad/sweep.json")
    (checks / "alias.json").symlink_to("sweep.json")
    set_cells(root, {0: ("pass", "design/checks/to-scratch.json"), 1: ("pass", "design/checks/alias.json")})
    findings = evidence_findings(root)
    assert shown(findings) == [("verification.evidence_location", "/0/evidence")]
    assert "resolves to scratch space" in findings[0].message


def test_a_link_loop_cited_as_evidence_is_an_unreadable_finding_and_no_exception(root: Path) -> None:
    """Python 3.12 raises RuntimeError resolving a link loop; the cell reads as one that cannot be opened."""
    checks = root / "design/checks"
    (checks / "loop-a.json").symlink_to("loop-b.json")
    (checks / "loop-b.json").symlink_to("loop-a.json")
    set_cells(root, {0: ("pass", "design/checks/loop-a.json")})
    assert shown(evidence_findings(root)) == [("verification.evidence_unreadable", "/0/evidence")]


def test_a_file_past_the_text_cap_is_a_regular_file(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("benchhand_core.record.rules.evidence_cells.MAX_TEXT_BYTES", 4)
    (root / "design/checks/big.json").write_text("longer than four bytes\n", encoding="utf-8")
    set_cells(root, {0: ("pass", "design/checks/big.json")})
    assert evidence_findings(root) == []


# --- existence (FR-011) ----------------------------------------------------------------------------------


def test_a_missing_file_below_a_file_or_with_a_long_name_is_missing_and_a_long_name_is_not_echoed(
    root: Path,
) -> None:
    long = f"design/checks/{'x' * 130}.json"
    set_cells(root, {0: ("planned", f"{SWEEP}/inner.json"), 1: ("pass", long)})
    findings = evidence_findings(root)
    assert shown(findings) == [
        ("verification.evidence_missing", "/0/evidence"),
        ("verification.evidence_missing", "/1/evidence"),
    ]
    assert findings[0].message == f"row 0 (line 2): evidence {SWEEP}/inner.json does not exist"
    assert findings[1].message == "row 1 (line 3): the evidence path does not exist"


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens a folder whatever its mode")
def test_a_folder_that_cannot_be_opened_is_unreadable_and_never_passes(root: Path) -> None:
    locked = root / "evidence/locked"
    locked.mkdir(parents=True)
    (locked / "result.json").write_text("{}\n", encoding="utf-8")
    set_cells(root, {0: ("pass", "evidence/locked/result.json"), 1: ("pass", SWEEP)})
    os.chmod(locked, 0)  # EACCES on its open
    try:
        findings = evidence_findings(root)
    finally:
        os.chmod(locked, 0o755)
    assert shown(findings) == [("verification.evidence_unreadable", "/0/evidence")]
    assert findings[0].message == (
        "row 0 (line 2): evidence evidence/locked/result.json cannot be checked: the file cannot be opened"
    )
    validate_contract(FINDING_ID, findings[0].model_dump(mode="json", exclude_unset=True))


# --- skips (FR-027) ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "why"),
    [
        (["requirement", "method", "criteria", "result"], "missing"),
        (["requirement", "method", "criteria", "result", "evidence", "evidence"], "named more than once"),
    ],
    ids=["missing", "duplicated"],
)
def test_an_unusable_evidence_column_names_the_evidence_check_skipped_once(
    root: Path, header: list[str], why: str
) -> None:
    with (root / MATRIX).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    with (root / MATRIX).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows([[row.get(name) or "TBD" for name in header] for row in rows])
    skips = [
        f for f in validate(root) if f.code == "record.check_skipped" and "verification evidence" in f.message
    ]
    assert [(f.subject, f.message) for f in skips] == [
        ("evidence", f"the verification evidence check is skipped: the column evidence is {why}")
    ]
    assert evidence_findings(root) == []


def test_without_result_a_bad_filled_cell_keeps_its_finding_and_a_blank_cell_is_named_skipped(
    root: Path,
) -> None:
    """A filled cell is judged whatever the row's result; only a blank one needs result to know whether its row
    is pass."""
    set_cells(
        root, {0: ("pass", "TBD"), 1: ("pass", ""), 2: ("pass", SWEEP)}, header=[*HEADER[:3], "evidence"]
    )
    findings = validate(root)
    evidence = [f for f in findings if f.code in EVIDENCE_CODES or "verification evidence" in f.message]
    assert [(f.code, f.pointer, f.subject) for f in evidence] == [
        ("verification.evidence_form", "/0/evidence", None),
        ("record.check_skipped", None, "result"),
    ]
    assert evidence[1].message == "the verification evidence check is skipped: the column result is missing"


# --- no git, no subprocess (FR-013) ------------------------------------------------------------------------


def test_the_path_judge_refuses_a_home_citation_before_any_filesystem_lookup(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """evidence_paths.py:137: a `~` citation is the home directory, decided before the root is searched."""
    judge = PathJudge(root, GitView(not_worktree=True))
    project = str(judge.root)
    looked_up: list[str] = []

    def refusing(real: Any) -> Any:
        def lookup(self: Path, *args: Any, **kwargs: Any) -> Any:
            if str(self).startswith(project):
                looked_up.append(str(self))
                raise OSError("a home citation reached a filesystem lookup")
            return real(self, *args, **kwargs)

        return lookup

    for name in ("resolve", "exists", "stat", "lstat"):
        monkeypatch.setattr(Path, name, refusing(getattr(Path, name)))
    verdicts = [
        judge.judge(PathQuery(cited, structured))
        for cited in ("~/measurements/result.csv", "~", "~other/x.json")
        for structured in (True, False)
    ]
    monkeypatch.undo()
    assert (looked_up, verdicts) == ([], [Verdict(None, HOME)] * 6)


def test_validate_starts_no_subprocess(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class NoProcess(Exception):
        pass

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise NoProcess(args)

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    for name in ("system", "posix_spawn", "posix_spawnp", "fork", "execv", "execve"):
        monkeypatch.setattr(os, name, refuse, raising=False)
    set_cells(
        root, {0: ("pass", SWEEP), 1: ("pass", "../outside.json"), 2: ("pass", "design/checks/absent.json")}
    )

    assert shown(evidence_findings(root)) == [
        ("verification.evidence_location", "/1/evidence"),
        ("verification.evidence_missing", "/2/evidence"),
    ]
    # the assessment's path judge does run git, so the same refusal stops it
    with pytest.raises(NoProcess):
        judge_all(root, [PathQuery(SWEEP, True)])


def test_the_path_judge_stops_calling_git_after_its_first_timeout(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One git timeout makes git unavailable for the rest of the observation: each later unmanaged citation is
    refused without another git call."""
    (root / "design/checks/other.json").write_text("{}\n", encoding="utf-8")
    calls: list[list[str]] = []

    def timing_out(argv: list[str], **kwargs: Any) -> Any:
        calls.append(argv)
        raise subprocess.TimeoutExpired(argv, kwargs.get("timeout") or 0)

    judge = PathJudge(root, GitView())
    monkeypatch.setattr(subprocess, "run", timing_out)
    verdicts = [judge.judge(PathQuery(cited, True)) for cited in (SWEEP, "design/checks/other.json")]
    assert len(calls) == 1 and "ls-files" in calls[0]
    assert all(
        verdict.problem is not None and "cannot be checked against git" in verdict.problem
        for verdict in verdicts
    )
