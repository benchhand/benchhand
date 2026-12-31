# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M6's gate flow through an installed `benchhand mcp` (design-v8.8-m6 §14, "The M6 gate (rc.12)"; M6.R, bead
bhn-bn3w.9.26), which the M6 gate (tests/test_gate_m6.py) runs on a copy of the owner's gate-test record, extended by
hand in M6.R with one `[drawing]` table, one `tool_access` step and one load case.

It is M4's flow (tests/_rc_m4.py) with a second saved version and the three steps of the M6 gate before step 4, the
owner's look:

1. **See it.** After `version.save` and `model.build` of 0.1.0 (`earlier`) and, after an edit of `spec.md` alone, of
   0.1.1 (`A`, the build M4's checks read), `serve.start` gives a loopback URL. `/` is the companion, and the read API's routes that its workbench, compare,
   Checks tab and flow view read answer 200 with a body that validates against `contracts/serve/`: the project, both
   versions with their kept builds, the compare of the two, whose rows each name a part with a known answer and are
   complete, the checks of 0.1.1 and the flow, with its stages. Each body that names a version is bound to this
   run: `versions` lists exactly its two saves, each with its version commit, the build its job attached and that
   build's counts; the compare's `a` and `b` are those two saves and builds; and the checks are 0.1.1's attached
   build's, row by row as its job's `checks.json` holds them. `serve.stop` stops it. The pictures at 1440 and 375 wide
   are the phase summary's, not this module's: the companion's own Playwright suite holds its layout (M6.2d).
2. **A build gives** the sheet `drawings/<PN>.pdf` with `drawing.sheet` `pass` for each made part with a `[drawing]`
   table; an answer of the kernel, `pass` or `fail`, for `assembly.tool_reach` on each step with a `tool_access`; the
   picture `analysis/<PN>/<case>.png` for each load case; and `motion.hold` with a finite measured `drift` in its
   joint's unit for each joint the record's `[[motion_case]]` tables hold. Each sheet and picture must be a file of
   its kind in the job directory with the receipt's size and sha256, whatever step 3 gives. A record with none of a
   kind gives no credit for it: `step2_problems` names it.
3. **A waived release** of 0.1.1, the latest version, which `benchhand verify` verifies: M4's release flow and recipient (`check_m4`), plus `print/plates/` holding one 3MF and
   one STEP per bed, as the build's own plates are, `okh.toml` in the zip, and `benchhand verify` passing.

`run_m6` keeps every reply; a release that fails at `release.prepare` is kept as its error, so steps 1 and 2 are still
judged and the failure lists every step's problems together (`check_m6`). Such a release called no `release.approve`:
the waivers that matched their pairs were proposed only, and none was applied."""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import shutil
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from _rc_candidate import Candidate, user_of
from _rc_m2 import assert_contained
from _rc_m3 import Build, Project, _append, _build, _machines
from _rc_m4 import GIT_IDENTITY, M4Run, Record, Waivers, _released, check_m4
from _rc_mcp import Served, open_or_init
from _rc_release import benchhand_verify, open_viewer, recipient
from benchhand_contracts import violations

SERVE = "https://benchhand.dev/contracts/serve/"
HTTP_S = 120.0
COMPANION_TITLE = b"benchhand \xc2\xb7 companion"
PLATES = "print/plates/"


@dataclass(frozen=True)
class Additions:
    """What M6.R added to the record by hand, read from the copy before the flow: the made parts with a `[drawing]`
    table, the steps with a `tool_access`, the load cases as `<PN>/<case>`, the motion cases, and each held joint of
    each motion case as `<case>/<joint>`, the subject of its `motion.hold`."""

    drawn: list[str]
    reached: list[str]
    load_cases: list[str]
    motion_cases: list[str]
    held: list[str] = field(default_factory=list)

    @classmethod
    def of(cls, project: Path) -> Additions:
        parts = {
            path.parent.name: tomllib.loads(path.read_text(encoding="utf-8"))
            for path in sorted(project.glob("parts/*/part.toml"))
        }
        assembly_file = project / "assembly.toml"
        assembly = tomllib.loads(assembly_file.read_text(encoding="utf-8")) if assembly_file.is_file() else {}
        cases = assembly.get("motion_case", [])
        return cls(
            [pn for pn, part in parts.items() if part.get("supply") == "make" and "drawing" in part],
            [str(op["id"]) for op in assembly.get("operation", []) if op.get("tool_access")],
            [f"{pn}/{case['id']}" for pn, part in parts.items() for case in part.get("load_case", [])],
            [str(case["id"]) for case in cases],
            [f"{case['id']}/{joint}" for case in cases for joint in case.get("held", [])],
        )


@dataclass
class M6Run(M4Run):
    """M4's replies, with M6's: the record's additions, the URL `serve.start` gave, each route's status and body, and
    the release's error when `release.prepare` refused it."""

    additions: Additions | None = None
    url: str = ""
    routes: dict[str, tuple[int, Any]] = field(default_factory=dict)
    release_error: str | None = None


def _get(url: str, path: str) -> tuple[int, dict[str, str], bytes]:
    """The status, headers and body of `GET path` at `url`, a loopback URL."""
    assert url.startswith("http://127.0.0.1:"), url
    port = int(url.rstrip("/").rsplit(":", 1)[1])
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=HTTP_S)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
    finally:
        connection.close()


def routes(run: M6Run) -> dict[str, str]:
    """The read API's routes of step 1, by the `contracts/serve/` schema stem each body is judged against."""
    a, b = run.builds["earlier"].version, run.builds["A"].version
    return {
        "project": "/api/project",
        "versions": "/api/versions",
        "diff": f"/api/diff/{quote(a)}-{quote(b)}",
        "checks": f"/api/checks/{quote(b)}",
        "flow": "/api/flow",
    }


def _served(served: Served, run: M6Run) -> None:
    """Step 1: `serve.start`, the companion at `/` and each route of `routes`, then `serve.stop`."""
    run.replies["serve.start"] = served.call("serve.start", {})
    run.url = str(run.payload("serve.start")["url"])
    try:
        status, headers, body = _get(run.url, "/")
        run.routes["/"] = (
            status,
            {"title": COMPANION_TITLE in body, "type": headers.get("content-type", "")},
        )
        for stem, path in routes(run).items():
            status, _, body = _get(run.url, path)
            run.routes[stem] = (status, json.loads(body) if body else None)
    finally:
        run.replies["serve.stop"] = served.call("serve.stop", {})


def run_m6(
    candidate: Candidate, root: Path, source: Path, stated: Waivers, extra: Mapping[str, str] | None = None
) -> M6Run:
    """M6's flow on a copy of `source`, as `run_m4` runs M4's, with `extra` such as the host's `FREECADCMD`."""
    project, env, _ = user_of(candidate, root)
    env |= GIT_IDENTITY | dict(extra or {})
    if "FREECADCMD" in env:
        # The static analysis looks for gmsh and ccx in a FreeCAD install under the user's home or on PATH, and the
        # child's own home hides the host's managed install. Its bin folder goes last on PATH, as
        # freecad-qualification.yml puts it on PATH, so its python and pip shadow nothing.
        env["PATH"] = f"{env['PATH']}{os.pathsep}{Path(env['FREECADCMD']).parent}"
    shutil.rmtree(project)
    shutil.copytree(source, project, symlinks=False, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    project = project.resolve()
    assert_contained(project)
    run = M6Run(
        project, Project.of(project), None, env, record=Record.of(project), additions=Additions.of(project)
    )
    home = Path(env["HOME"])
    first = Served(candidate.venv, root, home, env)
    try:
        run.tools = first.request("tools/list", {})["tools"]
        run.replies["project.open"] = open_or_init(first, project)
        _machines(first, run)
        first.close()
    finally:
        first.kill()
    command = [str(candidate.venv / "bin" / "benchhand"), "mcp", "--project", str(project)]
    served = Served(candidate.venv, project, home, env, command=command)
    try:
        _build(served, run, "earlier")
        _append(project, "\nA line of the M6 gate's, which no part key reads.\n")
        _build(served, run, "A")
        _served(served, run)
        try:
            _released(served, run, stated)
        except AssertionError as refused:
            run.release_error = str(refused)
        served.close()
    finally:
        served.kill()
        (root / "replies.json").write_text(json.dumps(run.replies, indent=1), encoding="utf-8")
    if run.release_error is None:
        run.owner = benchhand_verify(candidate, project, env)
        run.recipient = recipient(project / run.payload("compose")["zip"], root)
        run.viewer = open_viewer(Path(run.recipient["folder"]) / "viewer.html")
    return run


# The checks

SAVED = ("earlier", "A")
"""The run's two saved versions, oldest first, by build name."""
STATUSES = ("pass", "fail", "warn", "unknown", "not_applicable")
DRIFT = "drift"
DRIFT_UNITS = {"revolute": "deg", "prismatic": "mm"}
"""The unit of a held joint's drift by its joint type, as `project/assembly`'s `ProjectMotionCase` states it."""
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
"""More than any sheet or field picture a build writes: a larger file is refused unread."""
MAGIC = {".pdf": b"%PDF-", ".png": b"\x89PNG\r\n\x1a\n"}


def kept(build: Build) -> str | None:
    """The commit of the build that `build`'s job attached as its version's kept build, or None when it attached
    none, or kept another one."""
    attach = ((build.result.get("result") or {}).get("payload") or {}).get("attach") or {}
    return attach.get("build_commit") if attach.get("outcome") == "attached" else None


def side(build: Build) -> dict[str, Any]:
    """`build`'s version as a side of the compare: its version, version commit and kept build."""
    return {"version": build.version, "version_commit": build.version_commit, "build_commit": kept(build)}


def counts(build: Build) -> dict[str, int]:
    """The count of each status of `build`'s `checks.json`."""
    return {status: sum(row["status"] == status for row in build.checks) for status in STATUSES}


def _verdicts(document: Mapping[str, Any]) -> list[tuple[Any, ...]]:
    return [(row["check"], row["subject"], row["status"], row.get("reason")) for row in document["checks"]]


def _versions_problems(run: M6Run, body: Mapping[str, Any]) -> list[str]:
    """`/api/versions` must list exactly the run's two saves, oldest first, each with its version commit and the
    build its job attached, with that build's counts, and the later as `previous`."""
    saved = [run.builds[name] for name in SAVED]
    listed = [row["version"] for row in body["versions"]]
    problems = []
    if listed != [build.version for build in saved] or body["previous"] != saved[-1].version:
        problems.append(f"step 1: versions lists {listed}, previous {body['previous']}, not this run's saves")
    rows = {row["version"]: row for row in body["versions"]}
    for build in saved:
        row = rows.get(build.version)
        if row is None:
            continue
        said = row["build"] or {}
        found = (row["version_commit"], said.get("build_commit"), said.get("counts"))
        wanted = (build.version_commit, kept(build), counts(build))
        if found != wanted or wanted[1] is None:
            problems.append(
                f"step 1: versions lists {build.version} as {found}, its save and kept build are {wanted}"
            )
    return problems


def _diff_problems(run: M6Run, body: Mapping[str, Any]) -> list[str]:
    """The compare must be of the run's two saves and their kept builds, complete, with a known row for each made
    part."""
    problems = []
    for name, key in zip(SAVED, ("a", "b"), strict=True):
        if body[key] != side(run.builds[name]) or kept(run.builds[name]) is None:
            problems.append(f"step 1: the compare's {key} is {body[key]}, not {side(run.builds[name])}")
    unknown = [row["pn"] for row in body["parts"] if row.get("state") == "unknown"]
    missing = sorted(set(run.facts.made) - {row["pn"] for row in body["parts"]})
    if not body["complete"] or unknown or missing:
        problems.append(
            f"step 1: the compare is complete {body['complete']}, unknown {unknown}, no row for {missing}"
        )
    return problems


def _checks_problems(run: M6Run, body: Mapping[str, Any]) -> list[str]:
    """The Checks tab's body must be the later save's kept build's, with the job's own verdicts, row by row."""
    build = run.builds[SAVED[-1]]
    found = (body["version"], body["build_commit"], body["checks"]["version_commit"])
    wanted = (build.version, kept(build), build.version_commit)
    problems = []
    if found != wanted or wanted[1] is None:
        problems.append(f"step 1: checks is of {found}, not of {wanted}")
    if _verdicts(body["checks"]) != _verdicts(json.loads(build.checks_bytes)):
        problems.append(f"step 1: checks' rows of {build.version} aren't its build's checks.json")
    return problems


def step1_problems(run: M6Run) -> list[str]:
    """What step 1 lacks: the companion at `/`, a route that doesn't answer 200 with a valid body, a body that isn't
    of this run's two saves and the builds their jobs attached (versions, compare and checks), a compare that isn't
    complete or reads a part `unknown`, or a flow with no stage."""
    problems: list[str] = []
    status, page = run.routes.get("/", (0, {}))
    if status != 200 or not page.get("title"):
        problems.append(f"step 1: / is {status}, not the companion page")
    bodies: dict[str, Any] = {}
    for stem in routes(run):
        status, body = run.routes.get(stem, (0, None))
        broken = violations(f"{SERVE}{stem}.schema.json", body) if status == 200 else []
        if status != 200 or broken:
            problems.append(
                f"step 1: {stem} is {status}, {[str(each) for each in broken][:3]}: {body!r:.300}"
            )
            continue
        bodies[stem] = body
    bound = {"versions": _versions_problems, "diff": _diff_problems, "checks": _checks_problems}
    for stem, judge in bound.items():
        if stem in bodies:
            problems += judge(run, bodies[stem])
    if "flow" in bodies and not bodies["flow"]["stages"]:
        problems.append("step 1: the flow view has no stage")
    if run.payload("serve.stop") != {"stopped": True}:
        problems.append(f"step 1: serve.stop gave {run.payload('serve.stop')}")
    return problems


def _result(build: Build, check: str, subject: str) -> dict[str, Any]:
    return build.results(check).get(subject, {})


def _said(result: Mapping[str, Any]) -> str:
    return f"{result.get('status', 'missing')} {result.get('reason') or ''} {str(result.get('message', ''))[:200]}"


def artifact(build: Build, role: str) -> str | None:
    """Why `role` isn't an output of `build` whose bytes are in its job directory: no receipt row, no regular file
    inside the directory, a size or sha256 other than the receipt's or the digest taken when the job ended, or not a
    file of its kind (`MAGIC`). None when it is."""
    row = build.output(role)
    if row is None:
        return f"the receipt lists no {role}"
    folder = build.folder.resolve()
    path = build.folder / role
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(folder):
        return f"{role} is in the receipt, and no regular file in the job directory"
    size = path.stat().st_size
    if size != row["size"] or size > MAX_ARTIFACT_BYTES:
        return f"{role} holds {size} bytes, the receipt {row['size']}"
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != row["sha256"] or build.files.get(role) != row["sha256"]:
        return f"{role}'s sha256 {digest} isn't the receipt's {row['sha256']}"
    magic = MAGIC.get(Path(role).suffix, b"")
    return None if data.startswith(magic) else f"{role} isn't a {Path(role).suffix} file"


def drift(run: M6Run, build: Build, subject: str) -> str | None:
    """Why `motion.hold` on the held joint `subject` has no measured drift: no result, a measured value that isn't a
    finite number, or another quantity or unit than its joint type's (`DRIFT_UNITS`). None when it has one."""
    joint = subject.split("/", 1)[1]
    unit = DRIFT_UNITS.get(run.facts.joints.get(joint, ""))
    measured = _result(build, "motion.hold", subject).get("measured") or {}
    value = measured.get("value")
    finite = isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
    if finite and unit is not None and (measured.get("quantity"), measured.get("unit")) == (DRIFT, unit):
        return None
    return f"motion.hold {subject} measured {measured or 'nothing'}, not a finite {DRIFT} in {unit}"


def step2_problems(run: M6Run) -> list[str]:
    """What build A lacks of step 2: each kind the record declares none of, a sheet not drawn or not in the job
    directory with the receipt's bytes, a tool reach the kernel didn't answer, a load case's picture not in it, and a
    held joint of a motion case with no finite drift of its unit."""
    assert run.additions is not None
    added, build = run.additions, run.builds["A"]
    kinds = {
        "made part with a [drawing] table": added.drawn,
        "step with a tool_access": added.reached,
        "[[load_case]]": added.load_cases,
        "held joint of a [[motion_case]]": added.held,
    }
    problems = [
        f"step 2: the record declares no {kind}, so the build gives nothing to credit"
        for kind, found in kinds.items()
        if not found
    ]
    for pn in added.drawn:
        sheet = _result(build, "drawing.sheet", pn)
        missing = artifact(build, f"drawings/{pn}.pdf")
        if sheet.get("status") != "pass" or missing:
            problems.append(
                f"step 2: drawing.sheet {pn} is {_said(sheet)}; {missing or 'its sheet is in the build'}"
            )
    for step in added.reached:
        reach = _result(build, "assembly.tool_reach", step)
        if reach.get("status") not in ("pass", "fail"):
            problems.append(f"step 2: assembly.tool_reach {step} is {_said(reach)}")
    for case in added.load_cases:
        if missing := artifact(build, f"analysis/{case}.png"):
            stiffness = _result(build, "fea.stiffness", case)
            problems.append(f"step 2: {missing}; fea.stiffness {case} is {_said(stiffness)}")
    problems += [f"step 2: {why}" for subject in added.held if (why := drift(run, build, subject))]
    return problems


def step3_problems(run: M6Run, stated: Waivers) -> list[str]:
    """What the waived release lacks: the release itself, M4's checks of it (`check_m4`), or a bed of the build's
    plates that the zip doesn't hold as one 3MF and one STEP. A release stopped before `release.approve` applied no
    waiver: its proposed ones matched their pairs only."""
    if run.release_error is not None:
        return [f"step 3: no release, no approval and no waiver applied: {run.release_error}"]
    problems: list[str] = []
    try:
        check_m4(run, stated)
    except AssertionError as failed:
        problems.append(f"step 3: {failed}")
    beds = sorted({role.rsplit(".", 1)[0] for role in run.builds["A"].files if role.startswith(PLATES)})
    held = set(run.recipient.get("files", []))
    missing = [f"{bed}.{kind}" for bed in beds for kind in ("3mf", "step") if f"{bed}.{kind}" not in held]
    if not beds or missing:
        problems.append(f"step 3: the build's beds {beds}; the zip lacks {missing}")
    if "okh.toml" not in held:
        problems.append("step 3: the zip holds no okh.toml")
    return problems


def check_m6(run: M6Run, stated: Waivers) -> None:
    """Steps 1 to 3, every problem listed together."""
    problems = [*step1_problems(run), *step2_problems(run), *step3_problems(run, stated)]
    assert problems == [], "\n".join(problems)
