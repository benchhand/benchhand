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
   complete, the checks of 0.1.1 and the flow, with its stages. `serve.stop` stops it. The pictures at 1440 and 375 wide
   are the phase summary's, not this module's: the companion's own Playwright suite holds its layout (M6.2d).
2. **A build gives** the sheet `drawings/<PN>.pdf` with `drawing.sheet` `pass` for each made part with a `[drawing]`
   table; an answer of the kernel, `pass` or `fail`, for `assembly.tool_reach` on each step with a `tool_access`; the
   picture `analysis/<PN>/<case>.png` for each load case; and `motion.hold` with a measured drift for each held joint
   of each `[[motion_case]]`. A record with none of a kind gives no credit for it: `step2_problems` names it.
3. **A waived release** of 0.1.1, the latest version, which `benchhand verify` verifies: M4's release flow and recipient (`check_m4`), plus `print/plates/` holding one 3MF and
   one STEP per bed, as the build's own plates are, `okh.toml` in the zip, and `benchhand verify` passing.

`run_m6` keeps every reply; a release that fails at `release.prepare` is kept as its error, so steps 1 and 2 are still
judged and the failure lists every step's problems together (`check_m6`)."""

from __future__ import annotations

import http.client
import json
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
    table, the steps with a `tool_access`, the load cases as `<PN>/<case>`, and the motion cases."""

    drawn: list[str]
    reached: list[str]
    load_cases: list[str]
    motion_cases: list[str]

    @classmethod
    def of(cls, project: Path) -> Additions:
        parts = {
            path.parent.name: tomllib.loads(path.read_text(encoding="utf-8"))
            for path in sorted(project.glob("parts/*/part.toml"))
        }
        assembly_file = project / "assembly.toml"
        assembly = tomllib.loads(assembly_file.read_text(encoding="utf-8")) if assembly_file.is_file() else {}
        return cls(
            [pn for pn, part in parts.items() if part.get("supply") == "make" and "drawing" in part],
            [str(op["id"]) for op in assembly.get("operation", []) if op.get("tool_access")],
            [f"{pn}/{case['id']}" for pn, part in parts.items() for case in part.get("load_case", [])],
            [str(case["id"]) for case in assembly.get("motion_case", [])],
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


def step1_problems(run: M6Run) -> list[str]:
    """What step 1 lacks: the companion at `/`, a route that doesn't answer 200 with a valid body, a version without
    its kept build, a compare that isn't complete or reads a part `unknown`, or a flow with no stage."""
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
    if "versions" in bodies:
        unbuilt = [row["version"] for row in bodies["versions"]["versions"] if row.get("build") is None]
        listed = {row["version"] for row in bodies["versions"]["versions"]}
        wanted = {run.builds[name].version for name in ("earlier", "A")}
        if unbuilt or not wanted <= listed:
            problems.append(f"step 1: versions lists {sorted(listed)}, unbuilt {unbuilt}")
    if "diff" in bodies:
        diff = bodies["diff"]
        unknown = [row["pn"] for row in diff["parts"] if row.get("state") == "unknown"]
        missing = sorted(set(run.facts.made) - {row["pn"] for row in diff["parts"]})
        if not diff["complete"] or unknown or missing:
            problems.append(
                f"step 1: the compare is complete {diff['complete']}, unknown {unknown}, no row for {missing}"
            )
    if "flow" in bodies and not bodies["flow"]["stages"]:
        problems.append("step 1: the flow view has no stage")
    if run.payload("serve.stop") != {"stopped": True}:
        problems.append(f"step 1: serve.stop gave {run.payload('serve.stop')}")
    return problems


def _result(build: Build, check: str, subject: str) -> dict[str, Any]:
    return build.results(check).get(subject, {})


def _said(result: Mapping[str, Any]) -> str:
    return f"{result.get('status', 'missing')} {result.get('reason') or ''} {str(result.get('message', ''))[:200]}"


def step2_problems(run: M6Run) -> list[str]:
    """What build A lacks of step 2: each kind the record declares none of, a sheet not drawn, a tool reach the kernel
    didn't answer, a load case with no picture and a held joint with no measured drift."""
    assert run.additions is not None
    added, build = run.additions, run.builds["A"]
    roles = {row["role"] for row in build.receipt["outputs"]}
    kinds = {
        "made part with a [drawing] table": added.drawn,
        "step with a tool_access": added.reached,
        "[[load_case]]": added.load_cases,
        "[[motion_case]]": added.motion_cases,
    }
    problems = [
        f"step 2: the record declares no {kind}, so the build gives nothing to credit"
        for kind, found in kinds.items()
        if not found
    ]
    for pn in added.drawn:
        sheet = _result(build, "drawing.sheet", pn)
        if sheet.get("status") != "pass" or f"drawings/{pn}.pdf" not in roles:
            problems.append(f"step 2: drawing.sheet {pn} is {_said(sheet)}")
    for step in added.reached:
        reach = _result(build, "assembly.tool_reach", step)
        if reach.get("status") not in ("pass", "fail"):
            problems.append(f"step 2: assembly.tool_reach {step} is {_said(reach)}")
    for case in added.load_cases:
        if f"analysis/{case}.png" not in roles:
            stiffness = _result(build, "fea.stiffness", case)
            problems.append(f"step 2: no analysis/{case}.png; fea.stiffness {case} is {_said(stiffness)}")
    for case in added.motion_cases:
        held = {s: r for s, r in build.results("motion.hold").items() if s.startswith(f"{case}/")}
        unmeasured = [
            s for s, r in held.items() if not isinstance((r.get("measured") or {}).get("value"), int | float)
        ]
        if not held or unmeasured:
            problems.append(
                f"step 2: motion.hold of {case} has no measured drift: {sorted(held)}, {unmeasured}"
            )
    return problems


def step3_problems(run: M6Run, stated: Waivers) -> list[str]:
    """What the waived release lacks: the release itself, M4's checks of it (`check_m4`), or a bed of the build's
    plates that the zip doesn't hold as one 3MF and one STEP."""
    if run.release_error is not None:
        return [f"step 3: no release: {run.release_error}"]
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
