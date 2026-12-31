# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the M6 gate (tests/test_gate_m6.py) refuses before it credits a step, on synthetic replies made here, so its
checks are held without the owner's private record (review r1 of #1716):

- step 1 binds the read API's bodies to the run: a versions list whose builds are swapped, a compare of another pair
  or build, and the checks of the earlier build each fail it, though each body is valid (`step1_problems`);
- step 2 reads each sheet and field picture from the job directory against its receipt row, and takes its motion
  evidence from `lamp-fdm-motion`'s build: a finite drift in deg, read `unknown` with `motion.mass_estimated`, never
  a pass (`step2_problems`; owner's decision on O-M6R-1, 2026-12-31);
- a release stopped at `release.prepare` calls no `release.approve` and applies no waiver: the matching ones are only
  proposed (`_released`, `step3_problems`)."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from _rc_m3 import Build, Project
from _rc_m4 import Record, Waiver, _released
from _rc_m6 import Additions, M6Run, step1_problems, step2_problems, step3_problems
from benchhand_contracts import violations

SERVE = "https://benchhand.dev/contracts/serve/"
EXAMPLES = files("benchhand_contracts").joinpath("examples/serve")
EARLIER, LATER = ("0.1.0", "2" * 40, "3" * 40), ("0.2.0", "4" * 40, "5" * 40)
"""The two saves of the contract's own examples: version, version commit and kept build."""
COUNTS = {"pass": 1, "fail": 0, "warn": 0, "unknown": 1, "not_applicable": 0}
"""The counts of the checks example's two rows, a pass and an unknown."""
MADE = 'supply = "make"\nprocess = "fdm"\nmodel = "model.py"\n'
PDF = b"%PDF-1.7\n% a sheet\n"
PNG = b"\x89PNG\r\n\x1a\n a field picture"
WAIVER = Waiver("cad.document", "project", "unknown", ("fcstd.freecad_missing",), "this host has no FreeCAD")


def example(stem: str) -> dict[str, Any]:
    """The first valid example of `contracts/serve/<stem>`."""
    document = json.loads(EXAMPLES.joinpath(f"{stem}.examples.json").read_text(encoding="utf-8"))
    return copy.deepcopy(document["cases"][0]["valid"][0])


def record(root: Path, parts: dict[str, str], assembly: str = "") -> Path:
    """A record under `root`: each part's `part.toml` text, by PN, and `assembly.toml`."""
    for pn, text in parts.items():
        (root / "parts" / pn).mkdir(parents=True)
        (root / "parts" / pn / "part.toml").write_text(text, encoding="utf-8")
    (root / "assembly.toml").write_text(assembly, encoding="utf-8")
    return root


def build(
    folder: Path,
    save: tuple[str, str, str],
    rows: list[dict[str, Any]],
    outputs: dict[str, bytes] | None = None,
) -> Build:
    """A build of `save` whose job attached it, with `rows` as its checks and each of `outputs` written in its job
    directory and listed in its receipt."""
    version, commit, kept = save
    folder.mkdir(parents=True)
    receipt_rows, digests = [], {}
    for role, data in (outputs or {}).items():
        (folder / role).parent.mkdir(parents=True, exist_ok=True)
        (folder / role).write_bytes(data)
        digests[role] = hashlib.sha256(data).hexdigest()
        receipt_rows.append({"role": role, "sha256": digests[role], "size": len(data)})
    checks = {"format": "benchhand.checks/1", "version_commit": commit, "checks": rows}
    result = {
        "result": {"status": "ok", "payload": {"attach": {"outcome": "attached", "build_commit": kept}}}
    }
    receipt = {"outputs": receipt_rows}
    return Build(version, commit, "job", result, folder, receipt, json.dumps(checks).encode(), digests)


def m6_run(project: Path) -> M6Run:
    return M6Run(
        project, Project.of(project), None, {}, record=Record.of(project), additions=Additions.of(project)
    )


# Step 1


def served(tmp_path: Path) -> M6Run:
    """A run whose two saves and kept builds are the examples', and whose routes answer with the contract's own
    valid examples, bound to those saves."""
    run = m6_run(record(tmp_path / "project", {"LMP-0001": MADE, "LMP-0004": MADE}))
    rows = example("checks")["checks"]["checks"]
    run.builds = {"earlier": build(tmp_path / "a", EARLIER, rows), "A": build(tmp_path / "b", LATER, rows)}
    versions = example("versions")
    versions["versions"][0]["build"]["counts"] = dict(COUNTS)
    versions["versions"][1]["build"] = {"build_commit": LATER[2], "counts": dict(COUNTS)}
    run.routes = {
        "/": (200, {"title": True, "type": "text/html; charset=utf-8"}),
        "project": (200, example("project")),
        "versions": (200, versions),
        "diff": (200, example("diff")),
        "checks": (200, example("checks")),
        "flow": (200, example("flow")),
    }
    run.replies["serve.stop"] = {"status": "ok", "payload": {"stopped": True}}
    return run


def _swap_builds(run: M6Run) -> None:
    rows = run.routes["versions"][1]["versions"]
    rows[0]["build"], rows[1]["build"] = rows[1]["build"], rows[0]["build"]


def _another_pair(run: M6Run) -> None:
    compare = run.routes["diff"][1]
    compare["a"], compare["b"] = compare["b"], compare["a"]


def _another_build(run: M6Run) -> None:
    run.routes["diff"][1]["b"]["build_commit"] = "6" * 40


def _earlier_checks(run: M6Run) -> None:
    body = run.routes["checks"][1]
    body["version"], body["build_commit"] = EARLIER[0], EARLIER[2]
    body["checks"]["version_commit"] = EARLIER[1]


def test_step1_credits_bodies_bound_to_the_runs_two_saves_and_their_kept_builds(tmp_path: Path) -> None:
    assert step1_problems(served(tmp_path)) == []


@pytest.mark.parametrize(
    ("mutate", "stem"),
    [
        (_swap_builds, "versions"),
        (_another_pair, "compare"),
        (_another_build, "compare"),
        (_earlier_checks, "checks"),
    ],
    ids=[
        "builds swapped",
        "compare of another pair",
        "compare of another build",
        "checks of the earlier build",
    ],
)
def test_step1_refuses_a_valid_body_of_another_save_or_build(
    tmp_path: Path, mutate: Callable[[M6Run], None], stem: str
) -> None:
    run = served(tmp_path)
    mutate(run)
    for route in ("versions", "diff", "checks"):
        assert violations(f"{SERVE}{route}.schema.json", run.routes[route][1]) == [], route

    problems = step1_problems(run)

    assert problems and all(f"step 1: {stem}" in p or f"the {stem}'s" in p for p in problems), problems


# Step 2

DRAWN = 'supply = "make"\nprocess = "fdm"\nmodel = "model.py"\n[drawing]\n[[load_case]]\nid = "drop"\n'
ASSEMBLY = """
[joint.j-001]
type = "revolute"

[[operation]]
id = "s-1"
tool_access = { tool = "GHA-0120" }
"""
SHEET, PICTURE = "drawings/LMP-0004.pdf", "analysis/LMP-0004/drop.png"
SUBJECT = "head-reach/j-003"


def held(
    value: object = 7.5e-14, unit: str = "deg", status: str = "unknown", reason: str | None = None
) -> dict[str, Any]:
    """`lamp-fdm-motion`'s `motion.hold` row: its measured drift, and the `unknown` with `motion.mass_estimated` that a
    drift of an estimated mass reads."""
    measured = {"quantity": "drift", "value": value, "unit": unit}
    row = {"check": "motion.hold", "subject": SUBJECT, "status": status, "measured": measured}
    return row | {"reason": reason or "motion.mass_estimated"}


def built(tmp_path: Path, hold: dict[str, Any] | None = None) -> M6Run:
    """A run of a record with a drawn part with a load case and a step with a tool_access, whose build gives each,
    whose release stopped at `release.prepare`, and with `lamp-fdm-motion`'s build giving `hold` or, with None, no
    `motion.hold`."""
    run = m6_run(record(tmp_path / "project", {"LMP-0004": DRAWN}, ASSEMBLY))
    rows = [
        {"check": "drawing.sheet", "subject": "LMP-0004", "status": "pass"},
        {"check": "assembly.tool_reach", "subject": "s-1", "status": "pass"},
    ]
    run.builds = {"A": build(tmp_path / "job", LATER, rows, {SHEET: PDF, PICTURE: PNG})}
    run.motion = build(tmp_path / "motion", LATER, [] if hold is None else [hold])
    run.release_error = "release pairs that fail, which no waiver can clear: ['no_interference a+b: overlap']"
    return run


def test_step2_credits_files_with_their_receipts_bytes_and_lamp_fdm_motions_unknown_drift(
    tmp_path: Path,
) -> None:
    assert step2_problems(built(tmp_path, held())) == []


@pytest.mark.parametrize("role", [SHEET, PICTURE], ids=["sheet", "picture"])
def test_step2_refuses_an_artifact_the_receipt_lists_and_the_job_directory_lacks(
    tmp_path: Path, role: str
) -> None:
    """Step 3 stops at `release.prepare` here, as on gate-test, so M4's check of the receipt's files never runs."""
    run = built(tmp_path, held())
    (run.builds["A"].folder / role).unlink()

    problems = step2_problems(run)

    assert len(problems) == 1 and f"{role} is in the receipt, and no regular file" in problems[0], problems


def test_step2_refuses_an_artifact_whose_bytes_arent_the_receipts(tmp_path: Path) -> None:
    run = built(tmp_path, held())
    (run.builds["A"].folder / SHEET).write_bytes(PDF.replace(b"sheet", b"other"))

    problems = step2_problems(run)

    assert len(problems) == 1 and f"{SHEET}'s sha256" in problems[0], problems


@pytest.mark.parametrize(
    "hold",
    [
        None,
        held(value=None),
        held(value="0.01"),
        held(value=True),
        held(value=float("nan")),
        held(value=float("inf")),
        held(unit="mm"),
    ],
    ids=["no result", "no value", "a string", "a boolean", "not finite", "infinite", "another unit"],
)
def test_step2_refuses_lamp_fdm_motion_without_a_finite_drift_in_deg(
    tmp_path: Path, hold: dict[str, Any] | None
) -> None:
    problems = step2_problems(built(tmp_path, hold))

    assert problems and all(f"motion.hold {SUBJECT}" in p for p in problems), problems
    assert any("not a finite drift in deg" in p for p in problems), problems


@pytest.mark.parametrize(
    "hold",
    [held(status="pass"), held(status="fail"), held(reason="motion.timeout")],
    ids=["a pass", "a fail", "another reason"],
)
def test_step2_records_the_mass_estimated_unknown_honestly_and_credits_no_other_reading(
    tmp_path: Path, hold: dict[str, Any]
) -> None:
    problems = step2_problems(built(tmp_path, hold))

    assert len(problems) == 1 and "not unknown motion.mass_estimated" in problems[0], problems


def test_step2_refuses_a_motion_build_that_didnt_happen(tmp_path: Path) -> None:
    run = built(tmp_path, held())
    run.motion, run.motion_error = None, "the build of lamp-fdm-motion didn't end within 3600 s"

    problems = step2_problems(run)

    assert problems == [
        "step 2: lamp-fdm-motion gave no build: the build of lamp-fdm-motion didn't end within 3600 s"
    ]


# Step 3


class Server:
    """A server whose `release.prepare` gives `view`, whose `release.approve` with the view's digest and the waivers
    answers `approve`, and which refuses every other call. It records each tool called."""

    def __init__(self, view: dict[str, Any], approve: str = "ok") -> None:
        self.view, self.approve, self.calls = view, approve, []

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(tool)
        if tool == "release.prepare":
            return {"status": "ok", "payload": {"view_sha256": "d1", "view": self.view}}
        if tool == "release.approve" and arguments["view_sha256"] == "d1" and arguments["waivers"]:
            return {"status": self.approve, "findings": [], "payload": {}}
        return {"status": "error", "findings": [{"code": "refused"}], "payload": None}


def waivable(status: str = "unknown") -> dict[str, Any]:
    return {"check": "cad.document", "subject": "project", "status": status, "reasons": list(WAIVER.codes)}


def _stopped_run(tmp_path: Path) -> M6Run:
    run = m6_run(record(tmp_path / "project", {"LMP-0004": MADE}))
    run.builds = {"A": build(tmp_path / "job", LATER, [])}
    return run


def test_a_release_with_a_failed_pair_calls_no_approval_and_applies_no_waiver_that_matched(
    tmp_path: Path,
) -> None:
    run = _stopped_run(tmp_path)
    failed = {
        "check": "no_interference",
        "subject": "a+b",
        "status": "fail",
        "reasons": [],
        "message": "overlap",
    }
    server = Server({"failed": [failed], "waivable": [waivable()]})

    with pytest.raises(AssertionError) as refused:
        _released(server, run, [WAIVER])

    assert run.waivers == []
    assert "release.approve" not in server.calls
    assert run.proposed == [{"check": "cad.document", "subject": "project", "reason": WAIVER.reason}]
    assert "none applied" in str(refused.value) and "['cad.document project']" in str(refused.value)
    run.release_error = str(refused.value)
    problems = step3_problems(run, [WAIVER])
    assert len(problems) == 1 and problems[0].startswith(
        "step 3: no release, no approval and no waiver applied"
    )


@pytest.mark.parametrize(("approve", "applied"), [("ok", 1), ("error", 0)], ids=["accepted", "refused"])
def test_a_proposed_waiver_is_applied_only_once_release_approve_accepts_it(
    tmp_path: Path, approve: str, applied: int
) -> None:
    run = _stopped_run(tmp_path)
    server = Server({"failed": [], "waivable": [waivable()]}, approve)

    _released(server, run, [WAIVER])

    assert server.calls.count("release.approve") == 3
    assert (len(run.proposed), len(run.waivers)) == (1, applied)
