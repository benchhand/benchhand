# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M3's acceptance flow through an installed `benchhand mcp` (design-v8.7 §14, "M3. Build a saved version"; M3.R,
bead bhn-ni4ib.27), which the rc.9 smoke (tests/test_acceptance_rc9.py) runs on a copy of `lamp-fdm-fea` and the M3
gate (tests/test_gate_m3.py) on a copy of the owner's gate-test record.

The candidate is the release tooling's (tests/_rc_candidate.py): its host wheels in a venv outside the checkout, and
its own wheel folder as the user's `BENCHHAND_WHEELHOUSE`, from which the host builds each provider's environment.
The shipped `flags.json` turns `kernel-tools`, and with it `model.build`, on. `run_m3` drives two servers with
tests/_rc_mcp.py's client and keeps every reply and each build's job directory files; `check_m3` asserts on payloads, finding codes and files,
never on prose:

1. a server started outside the copy: `tools/list` holds `model.build` and the `jobs.*` tools; `project.open`, with
   `init` when `project.not_found` names it; each machine the project uses and lacks, created through the guided
   `machine.new` from the examples its refusal lists;
2. a server started on the copy, `benchhand mcp --project <copy>`, as an agent host registers it, so its start
   warm-up gives the provider host the inputs its preflight resolves the part keys from: `flow.guide`, then
   `version.save` of the version A and `model.build` of A, run as a job (`jobs.status` until it ends, then
   `jobs.result`), then `flow.guide` again;
3. the job directory `.benchhand/tmp/job-<id>/`: its `receipt.json` and `checks.json` pass their contracts; the
   receipt names the job, the project, the version's commit and the sha256 of `checks.json`; its expected pairs are
   the results' pairs, one result each; each output row's file holds the bytes and size it lists; each made part has
   its STEP and each FDM part its print files, and the print hints, the product's STEP, the scene, the viewer, the
   report and the environment lock are listed and hold bytes, each required by the flow itself and not by the build's
   own `outputs_present`, which passes as well;
4. the part cache: a user's edit of `spec.md`, which no part key reads, and `version.save` of B; B's build reuses
   every keyed part from A's entries, and every output A listed for a reused part comes back in B and in C with A's
   sha256 and size and the entry as its producer; then `record.edit` of one input a made part's key reads
   (`Consumed`), `version.save` of C and its build: that part misses and is built under another key, and every
   other keyed part is reused. A part with a load case has no key on a host without gmsh and ccx, whose probe keys
   its solves, so it is built in every build;
5. in every build: each built FDM part's `fdm.print_readback` passes, or is `unknown` with `readback.oracle_missing`
   on a host without lib3mf; a part the caller names for that build (`check_m3`'s `not_compared`) is `unknown` with
   `readback.not_compared` where lib3mf reads its files, as the readback can't bound its mesh (bhn-iradr); a reused
   part's `fdm.*` results are those of build A, which stored it, status and reason (bhn-lykus: its checks run again
   over its entry's measurements and print files); each joint's `joint_sweep` gives one result per side, a
   fixed one `not_applicable`, and a pass only with its measured travel; each load case's `fea.strength` is never
   `pass`, and with no gmsh and ccx on the host both `fea.*` results are `unknown` with `fea.solver_missing`, else
   they are evidence of their outcome (tests/_fea_evidence.py); a project with no load case gives each `fea.*` its flow
   lists once, on the project, `not_applicable` with `fea.no_load_case`; `cad.document`, whose FreeCAD document is
   M4's, is never `pass`;
6. `flow.guide` after each build gives the stage it gave before, with a next action; end of input ends each server
   with exit status 0.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomlkit
from _fea_evidence import fea_faults
from _rc_candidate import Candidate, user_of
from _rc_m2 import assert_contained
from _rc_mcp import Served, open_or_init
from benchhand_contracts import violations
from benchhand_core.checks.expected import names
from benchhand_core.project.ulid import new_ulid
from wait_support import wait_until

M3_TOOLS = {"model.build", "jobs.status", "jobs.result", "jobs.cancel"}
"""The build and job tools of design-v8.7 §14's M3.7 row, which the installed server must list."""
CHECKS = "https://benchhand.dev/contracts/store/checks.schema.json"
RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
BUILD_S = 3600
"""How long one build may take: the first builds every provider environment the start warm-up and the build need."""
BUILD_POLL_S = 2.0
"""Seconds between two `jobs.status` calls on a build: each is a request to the server."""
BUILDS = ("A", "B", "C")
SPEC = "spec.md"
PRINT_FILES = ("3mf", "stl")
PRODUCT_ROLES = (
    "step/product.step",
    "assemble/models/assembly/scene.step",
    "assemble/models/assembly/scene.glb",
    "viewer/index.html",
    "viewer/product.glb",
    "report/report.json",
    "report/index.html",
    "report/report.pdf",
    "report/bom.csv",
    "env/lock.txt",
)
"""The files of an assembled product that every build lists (design-v8.7 §2 Required outputs, §3 Build tree): its
STEP and scene, the viewer, the report and the environment lock."""
SOLVER_TOOLS = ("gmsh", "ccx")
"""The programs `solver-calculix` runs, found in a FreeCAD install or on `PATH`; without both, a load case's results
are `unknown` with `fea.solver_missing`."""
SOLVER_MISSING = "fea.solver_missing"
NO_LOAD_CASE = "fea.no_load_case"
FEA_CHECKS = ("fea.strength", "fea.stiffness")
STRENGTH_OUTCOMES = {
    "fea.solver_missing",
    "fea.not_converged",
    "fea.strength_regional",
    "fea.strength_ineligible",
}
"""The reasons an `unknown` `fea.strength` may give: FEA credits no whole-part strength (bead bhn-1n1pz)."""


def lib3mf_missing() -> bool:
    """Whether the build123d environment has no lib3mf: it has no Linux arm64 wheel (M3.20)."""
    return sys.platform == "linux" and platform.machine() in ("aarch64", "arm64")


def solver_on_path(env: dict[str, str]) -> bool:
    """Whether both gmsh and ccx are on the user's `PATH`; the flow's host has no FreeCAD install of its own."""
    return all(shutil.which(name, path=env.get("PATH")) for name in SOLVER_TOOLS)


@dataclass(frozen=True)
class Consumed:
    """One input that a made part's key reads, which step 4 changes: `name` in `[parameters]`, or in `[hints.fdm]`
    for a part with no number among its parameters, set to `value`."""

    part: str
    table: tuple[str, ...]
    name: str
    value: Any

    @property
    def path(self) -> str:
        return f"parts/{self.part}/part.toml"

    def edited(self, text: str) -> str:
        """`text`, a `part.toml`, with this field set and every other byte kept; a missing table is added."""
        document = tomlkit.parse(text)
        table: Any = document
        for key in self.table:
            if key not in table:
                table[key] = tomlkit.table()
            table = table[key]
        table[self.name] = self.value
        return tomlkit.dumps(document)


def consumed_edit(project: Path) -> Consumed:
    """The input step 4 changes in `project`: the first number of the first made FDM part's `[parameters]`, raised by
    a tenth, else a `note` in that part's `[hints.fdm]`, which the part key reads with every other FDM hint."""
    for path in sorted(project.glob("parts/*/part.toml")):
        part = tomllib.loads(path.read_text(encoding="utf-8"))
        if part.get("supply") != "make" or part.get("process") != "fdm":
            continue
        for name, value in part.get("parameters", {}).items():
            if isinstance(value, float):
                return Consumed(path.parent.name, ("parameters",), name, round(value + 0.1, 6))
        return Consumed(path.parent.name, ("hints", "fdm"), "note", "Edited by the M3 gate")
    raise AssertionError(f"{project} holds no made FDM part")


@dataclass(frozen=True)
class Project:
    """What the flow reads of the copy before it starts: its made parts, by process, its parts, its joints by type,
    and its load cases, each as `<PN>/<id>`."""

    made: dict[str, str]
    parts: list[str]
    joints: dict[str, str]
    load_cases: list[str]

    @classmethod
    def of(cls, project: Path) -> Project:
        made: dict[str, str] = {}
        parts: list[str] = []
        cases: list[str] = []
        for path in sorted(project.glob("parts/*/part.toml")):
            part = tomllib.loads(path.read_text(encoding="utf-8"))
            pn = path.parent.name
            parts.append(pn)
            if part.get("supply") == "make":
                made[pn] = part.get("process", "")
            cases += [f"{pn}/{case['id']}" for case in part.get("load_case", [])]
        assembly = project / "assembly.toml"
        joints: dict[str, str] = {}
        if assembly.is_file():
            found = tomllib.loads(assembly.read_text(encoding="utf-8")).get("joint", {})
            joints = {name: entry["type"] for name, entry in found.items()}
        return cls(made, parts, joints, cases)


@dataclass
class Build:
    """One build of the flow: the version it built, the job's id, its `jobs.result`, the job directory, the receipt
    and `checks.json` read from it, and the sha256 of each file in it."""

    version: str
    version_commit: str
    job_id: str
    result: dict[str, Any]
    folder: Path
    receipt: dict[str, Any]
    checks_bytes: bytes
    files: dict[str, str]

    @property
    def checks(self) -> list[dict[str, Any]]:
        return json.loads(self.checks_bytes)["checks"]

    def results(self, check: str) -> dict[str, dict[str, Any]]:
        return {row["subject"]: row for row in self.checks if row["check"] == check}

    def rows(self) -> dict[str, dict[str, Any]]:
        return {row["pn"]: row for row in self.receipt["parts"]}

    def output(self, role: str) -> dict[str, Any] | None:
        return next((row for row in self.receipt["outputs"] if row["role"] == role), None)


@dataclass
class M3Run:
    """The replies of `run_m3`, by step, and its three builds, by name. `edit` is the input step 4 changes, None for a
    flow that changes none, such as M4's (tests/_rc_m4.py)."""

    project: Path
    facts: Project
    edit: Consumed | None
    env: dict[str, str]
    tools: list[dict[str, Any]] = field(default_factory=list)
    replies: dict[str, dict[str, Any]] = field(default_factory=dict)
    builds: dict[str, Build] = field(default_factory=dict)

    def payload(self, step: str) -> dict[str, Any]:
        envelope = self.replies[step]
        assert envelope["status"] == "ok", (step, envelope)
        return envelope["payload"]

    def codes(self, step: str) -> list[str]:
        return [finding["code"] for finding in self.replies[step]["findings"]]


def _machines(served: Served, run: M3Run) -> None:
    """Create each machine the project uses and lacks through the guided `machine.new`, from its examples."""
    run.replies["machine.list"] = listed = served.call("machine.list", {})
    for number, action in enumerate(listed["next_actions"]):
        assert action["tool"] == "machine.new", listed
        guided = served.call("machine.new", {**action["arguments"], "fields": {}})
        run.replies[f"machine.new.guided.{number}"] = guided
        fields = {missing["field"]: missing["example"] for missing in guided["payload"]["missing"]}
        run.replies[f"machine.new.{number}"] = served.call(
            "machine.new", {**action["arguments"], "fields": fields}
        )


def _build(served: Served, run: M3Run, name: str) -> None:
    """`version.save` of the version `name`, then `model.build` of it as a job, followed to its end; its job
    directory's receipt, `checks.json` and file digests are read once it ended."""
    saved = served.call("version.save", {"message": f"The M3 flow's version {name}", "op_id": new_ulid()})
    run.replies[f"save.{name}"] = saved
    version = run.payload(f"save.{name}")["version"]
    run.replies[f"build.{name}"] = started = served.call("model.build", {"version": version})
    assert started["status"] == "pending", started
    job_id = started["job"]["jobId"]
    seen: list[dict[str, Any]] = []

    def ended() -> bool:
        seen.append(served.call("jobs.status", {"job_id": job_id}))
        return run_status(seen[-1]) not in ("queued", "running")

    wait_until(ended, BUILD_S, what=f"the build of {version} to end", interval=BUILD_POLL_S)
    status = seen[-1]
    run.replies[f"status.{name}"] = status
    run.replies[f"result.{name}"] = served.call("jobs.result", {"job_id": job_id})
    kept = run.payload(f"result.{name}")["result"]
    assert kept["status"] == "ok", (name, [(each["code"], each["message"]) for each in kept["findings"]])
    folder = run.project / ".benchhand" / "tmp" / f"job-{job_id}"
    files = {
        path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }
    receipt = json.loads((folder / "receipt.json").read_bytes())
    commit = run.payload(f"save.{name}")["version_commit"]
    checks = (folder / "checks.json").read_bytes()
    run.builds[name] = Build(
        version, commit, job_id, run.payload(f"result.{name}"), folder, receipt, checks, files
    )
    run.replies[f"guide.{name}"] = served.call("flow.guide", {})


def run_status(envelope: dict[str, Any]) -> str:
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]["status"]


def _append(project: Path, text: str) -> None:
    """The user's edit of `spec.md`: `text` appended, to a regular file inside the copy, through no link."""
    spec = project / SPEC
    assert not spec.is_symlink() and spec.is_file(), f"{spec} isn't a regular file"
    descriptor = os.open(spec, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    try:
        os.write(descriptor, text.encode("utf-8"))
    finally:
        os.close(descriptor)


def _edit_consumed(served: Served, run: M3Run) -> None:
    """`record.read` of the part, then `record.edit` of it with the consumed input changed."""
    assert run.edit is not None, "M3's flow changes one input"
    read = served.call("record.read", {"path": run.edit.path})["payload"]
    arguments = {"path": run.edit.path, "start": read["sha256"], "text": run.edit.edited(read["text"])}
    run.replies["record.edit"] = served.call("record.edit", arguments)


def run_m3(candidate: Candidate, root: Path, source: Path, edit: Consumed | None = None) -> M3Run:
    """M3's flow on a copy of `source`, made under `root` without `.git/` and benchhand's local state, through the
    installed candidate, as a user of it with caches and a home of their own under `root`. The input step 4 changes
    is `edit`, else `consumed_edit`'s."""
    project, env, _ = user_of(candidate, root)
    shutil.rmtree(project)
    shutil.copytree(source, project, symlinks=False, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    project = project.resolve()
    assert_contained(project)
    run = M3Run(project, Project.of(project), edit or consumed_edit(project), env)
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
        run.replies["guide.before"] = served.call("flow.guide", {})
        _build(served, run, "A")
        _append(project, "\nA line of the user's, which no part key reads.\n")
        _build(served, run, "B")
        _edit_consumed(served, run)
        _build(served, run, "C")
        served.close()
    finally:
        served.kill()
    return run


# The checks


def check_m3(run: M3Run, not_compared: Mapping[str, frozenset[str]] | None = None) -> None:
    """Every check of the module docstring's steps. ``not_compared`` names, by build, the parts whose fresh
    ``fdm.print_readback`` is ``unknown`` with ``readback.not_compared`` where lib3mf reads the files (step 5)."""
    names = {tool["name"] for tool in run.tools}
    assert M3_TOOLS <= names, sorted(M3_TOOLS - names)
    assert run.payload("project.open")
    created = [step for step in run.replies if step.startswith("machine.new.") and ".guided." not in step]
    assert [run.replies[step]["status"] for step in created] == ["ok"] * len(created), created
    before = run.payload("guide.before")
    for name in BUILDS:
        build = run.builds[name]
        _check_job(run, build)
        _check_readback(run, build, (not_compared or {}).get(name, frozenset()), run.builds[BUILDS[0]])
        _check_sweep(run, build)
        _check_analysis(run, build)
        _check_document(build)
        guide = run.payload(f"guide.{name}")
        assert guide["stage"] == before["stage"], guide
        assert run.replies[f"guide.{name}"]["next_actions"], run.replies[f"guide.{name}"]
    _check_reuse(run)
    assert run.replies["record.edit"]["status"] == "ok", run.replies["record.edit"]


def _check_job(run: M3Run, build: Build) -> None:
    """Step 3: the job, its receipt and its checks."""
    kept = build.result["result"]
    assert kept["status"] == "ok", kept
    payload = kept["payload"]
    assert (payload["job_id"], payload["version"], payload["version_commit"]) == (
        build.job_id,
        build.version,
        build.version_commit,
    )
    assert payload["assembly"] in ("built", "reused"), payload
    states = {row["pn"]: row["state"] for row in payload["parts"]}
    assert set(run.facts.made) <= set(states) <= set(run.facts.parts), states
    assert set(states.values()) <= {"built", "reused"}, payload["parts"]
    receipt, checks = build.receipt, json.loads(build.checks_bytes)
    assert violations(RECEIPT, receipt) == []
    assert violations(CHECKS, checks) == []
    project_id = tomllib.loads((run.project / "benchhand.toml").read_text(encoding="utf-8"))["project"]["id"]
    assert (receipt["job_id"], receipt["project_id"]) == (build.job_id, project_id)
    assert receipt["checks_sha256"] == hashlib.sha256(build.checks_bytes).hexdigest()
    assert receipt["recipe"]["version_commit"] == checks["version_commit"] == build.version_commit
    pairs = [(row["check"], row["subject"]) for row in checks["checks"]]
    assert [(row["check"], row["subject"]) for row in receipt["expected"]] == pairs
    assert len(set(pairs)) == len(pairs), "a pair with more than one result"
    for row in receipt["outputs"]:
        path = build.folder / row["role"]
        assert build.files.get(row["role"]) == row["sha256"], row
        assert path.stat().st_size == row["size"], row
    assert sorted(build.rows()) == sorted(states), build.receipt["parts"]
    assert {pn: row["source"] for pn, row in build.rows().items()} == states
    check_outputs(run.facts, build)
    assert build.results("outputs_present")["project"]["status"] == "pass", build.results("outputs_present")


def expected_roles(facts: Project) -> list[str]:
    """Every role a build of `facts` must list, from the project's own parts and the roles of design-v8.7 §2
    Required outputs: never read from the build's `outputs_present` or its plan, which this check doesn't trust."""
    roles = [f"step/{pn}.step" for pn in facts.made]
    for pn, process in facts.made.items():
        if process == "fdm":
            roles += [f"print/{pn}.{kind}" for kind in PRINT_FILES]
    if "fdm" in facts.made.values():
        roles.append("print/hints.json")
    return [*roles, *PRODUCT_ROLES]


def check_outputs(facts: Project, build: Build) -> None:
    """Every role `expected_roles` names is one row of the receipt, with bytes, and the file at it in the job directory
    holds the sha256 and size the row lists: a build can't pass by leaving a file out of its own list."""
    listed = [row["role"] for row in build.receipt["outputs"]]
    assert len(set(listed)) == len(listed), "a role listed twice"
    missing = [role for role in expected_roles(facts) if build.output(role) is None]
    assert missing == [], f"the receipt lists none of {missing}"
    for role in expected_roles(facts):
        row = build.output(role)
        assert row is not None and row["size"] >= 1, (role, row)
        assert build.files.get(role) == row["sha256"], (role, row)
        assert (build.folder / role).stat().st_size == row["size"], (role, row)


def check_reused_artifacts(first: Build, later: Build) -> None:
    """Each part `later` reused has the bytes of the build `first` made it with: it names an entry under `first`'s
    key, every output `first` lists for the part comes back under that entry with the same sha256 and size, and each
    output the entry gives that `first` lists is that output's. Files an entry holds that `first` didn't list, such
    as a reused part's build record, have only the entry as their producer."""
    firsts = {row["role"]: row for row in first.receipt["outputs"]}
    for pn, row in later.rows().items():
        if row["source"] != "reused":
            continue
        entry = f"part-cache/{first.rows()[pn]['key']}"
        assert row["entry"] == entry, (pn, row)
        given = {each["role"]: each for each in later.receipt["outputs"] if each["producer"] == entry}
        made = {role: each for role, each in firsts.items() if each["subject"] == pn}
        assert made, f"{first.version} lists no output of {pn}"
        assert set(made) <= set(given), (pn, sorted(set(made) - set(given)))
        for role, each in made.items():
            assert not each["producer"].startswith("part-cache/"), (pn, each)
            assert (given[role]["sha256"], given[role]["size"]) == (each["sha256"], each["size"]), (pn, role)


def _check_readback(run: M3Run, build: Build, not_compared: frozenset[str], first: Build) -> None:
    """Step 5: each built FDM part's print files read back; one in ``not_compared`` is ``unknown`` with
    ``readback.not_compared`` where lib3mf reads them. A part reused from the part cache runs its plugin's checks again
    over the measurements and print files of its entry (bhn-lykus): each of its `fdm.*` results has the status and
    reason it had in ``first``, the build that stored it."""
    found = build.results("fdm.print_readback")
    fdm = sorted(pn for pn, process in run.facts.made.items() if process == "fdm")
    assert sorted(found) == fdm, found
    reused = {pn for pn, row in build.rows().items() if row["source"] == "reused"}
    expected = ("unknown", "readback.oracle_missing") if lib3mf_missing() else ("pass", None)
    for pn, row in found.items():
        if pn in reused:
            continue
        wanted = (
            ("unknown", "readback.not_compared") if pn in not_compared and not lib3mf_missing() else expected
        )
        assert (row["status"], row.get("reason")) == wanted, (pn, row)
        assert sorted(row["report"]["files"]) == list(PRINT_FILES), (pn, row["report"])
    stored = {(row["check"], row["subject"]): row for row in first.checks}
    for row in build.checks:
        if row["check"].startswith("fdm.") and row["subject"] in reused:
            made = stored[(row["check"], row["subject"])]
            assert (row["status"], row.get("reason")) == (made["status"], made.get("reason")), (row, made)


def _check_sweep(run: M3Run, build: Build) -> None:
    """Step 5: one `joint_sweep` result per side of each moving joint, and a fixed one's `not_applicable`."""
    found = build.results("joint_sweep")
    subjects: list[str] = []
    for joint, kind in sorted(run.facts.joints.items()):
        subjects += [joint] if kind == "fixed" else [f"{joint}/high", f"{joint}/low"]
    assert sorted(found) == sorted(subjects), sorted(found)
    for subject, row in found.items():
        if run.facts.joints.get(subject) == "fixed":
            assert (row["status"], row.get("reason")) == ("not_applicable", "joint.fixed"), row
        if row["status"] == "pass":
            assert row["measured"]["quantity"] == "travel", row


def _check_document(build: Build) -> None:
    """``cad.document`` passes only for a build whose receipt lists its FreeCAD document, which a host with a
    supported FreeCAD writes (M4.21); any other build's is ``unknown``, never a pass."""
    document = build.results("cad.document")["project"]
    held = [row["role"] for row in build.receipt["outputs"] if row["role"].endswith(".FCStd")]
    assert (document["status"], len(held)) in (("pass", 1), ("unknown", 0)), (document, held)


def _check_analysis(run: M3Run, build: Build) -> None:
    """Step 5: each load case's `fea.strength` and `fea.stiffness`, as the host's solver allows. A project none of
    whose parts declares a load case has nothing to analyse: each `fea.*` its flow lists stands on the project,
    `not_applicable` with `fea.no_load_case`, and none is a pass."""
    rows = [row for row in build.checks if row["check"].startswith("fea.")]
    if not run.facts.load_cases:
        _check_no_load_case(run, rows)
        return
    assert sorted({row["subject"] for row in rows}) == sorted(run.facts.load_cases), rows
    solver = solver_on_path(run.env)
    for case in run.facts.load_cases:
        found = {row["check"]: row for row in rows if row["subject"] == case}
        assert sorted(found) == ["fea.stiffness", "fea.strength"], found
        strength = found["fea.strength"]
        assert strength["status"] != "pass", strength
        if strength["status"] == "unknown":
            assert strength.get("reason") in STRENGTH_OUTCOMES, strength
        if not solver:
            for row in found.values():
                assert (row["status"], row.get("reason"), row.get("measured")) == (
                    "unknown",
                    SOLVER_MISSING,
                    None,
                )
            continue
        pn = case.split("/")[0]
        assert fea_faults(found, _strength_mpa(run.project, pn)) == [], found


def _check_no_load_case(run: M3Run, rows: list[dict[str, Any]]) -> None:
    """The `fea.*` rows of a build of a project with no load case: one per check its flow's `[build]` list names,
    each on the project and declared inapplicable, so a listed check is neither dropped nor credited."""
    flow = tomllib.loads((run.project / "flow.toml").read_text(encoding="utf-8"))
    entries = flow.get("build", {}).get("checks", [])
    listed = [check for check in FEA_CHECKS if any(names(entry, check) for entry in entries)]
    assert sorted(row["check"] for row in rows) == sorted(listed), rows
    for row in rows:
        assert (row["subject"], row["status"], row.get("reason")) == (
            "project",
            "not_applicable",
            NO_LOAD_CASE,
        ), row


def _strength_mpa(project: Path, pn: str) -> float:
    part = tomllib.loads((project / "parts" / pn / "part.toml").read_text(encoding="utf-8"))
    materials = tomllib.loads((project / "materials.toml").read_text(encoding="utf-8"))
    return float(materials[part["material"]]["mechanical"]["strength_mpa"])


def _check_reuse(run: M3Run) -> None:
    """Step 4: B reuses every part from A's entries, and C builds only the part whose consumed input changed. A part
    with a load case has no key on a host without the solver, whose tools key its solves, so it is built each time
    (design-v8.7 §9 Part cache, the `solver` key)."""
    a, b, c = (run.builds[name] for name in BUILDS)
    first = a.rows()
    solver = solver_on_path(run.env)
    unkeyed = set() if solver else {case.split("/")[0] for case in run.facts.load_cases}
    assert b.version != a.version and c.version != b.version
    for build in (a, b, c):
        for pn in unkeyed:
            assert (build.rows()[pn]["source"], "key" in build.rows()[pn]) == ("built", False), build.rows()[
                pn
            ]
    assert {row["source"] for row in first.values()} == {"built"}, first
    assert all("key" in row for pn, row in first.items() if pn not in unkeyed), first
    for pn, row in b.rows().items():
        if pn in unkeyed:
            continue
        assert (row["source"], row["key"], row["entry"]) == (
            "reused",
            first[pn]["key"],
            f"part-cache/{row['key']}",
        )
        role = f"step/{pn}.step"
        assert (b.output(role) or {}).get("sha256") == (a.output(role) or {}).get("sha256"), pn
    assert run.edit is not None, "M3's flow changes one input"
    assert run.edit.part not in unkeyed, "the consumed edit's part must be keyed on this host"
    for pn, row in c.rows().items():
        if pn == run.edit.part:
            assert row["source"] == "built" and row["key"] != first[pn]["key"], row
        elif pn not in unkeyed:
            assert (row["source"], row["key"]) == ("reused", first[pn]["key"]), row
    finding_codes = [finding["code"] for build in (a, b, c) for finding in build.result["result"]["findings"]]
    for build in (b, c):
        check_reused_artifacts(a, build)
    assert "kernel.reuse_unkeyed" not in finding_codes, finding_codes
