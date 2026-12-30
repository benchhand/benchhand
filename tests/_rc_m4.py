# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M4's flow through an installed `benchhand mcp` (design-v8.7 §14, "M4. Release to someone else"; M4.R, bead
bhn-hdcaj.24), which the M4 gate (tests/test_gate_m4.py) runs on a copy of the owner's gate-test record.

The candidate is the release tooling's (tests/_rc_candidate.py), installed as tests/_rc_m3.py installs it. `run_m4`
drives two servers with tests/_rc_mcp.py's client and keeps every reply; `check_m4` asserts on payloads, finding
codes and files, never on prose:

1. a server started outside the copy: `project.open`, with `init` when `project.not_found` names it, and each machine
   the project lacks, through the guided `machine.new`, as M3's flow does;
2. a server started on the copy: `version.save` of 0.1.0 and `model.build` of it as a job to its end. The job passes
   M3's checks of its directory (`_check_job`), and its build is attached to `builds/<version commit>` (M4.3);
3. `release.compose` before any approval is `release.not_approved`, and `exports/` gains no file (M4.6, row 1);
4. `release.prepare`: no pair fails. Each waivable pair is waived only for a reason the caller states for each of
   its reason codes (`Waivers`), so a waivable pair the caller didn't foresee fails the run naming it, and a stated
   reason no pair needed fails it too. `release.approve` with no waivers is `release.blocked` while a pair needs one,
   and with a digest that isn't the view's is `release.stale` (M4.5);
5. `release.approve` with the waivers, then `release.compose`: the release tag and one zip under `exports/`. Composing
   again is `release.released`, and `exports/` still holds that one zip (M4.6);
6. `version.verify`, plain and with `recompose`, and the owner's installed `benchhand verify --json` in the folder:
   every check passes, and the recomposed zip is `equal` (M4.7);
7. the recipient, with no benchhand, opens the zip (tests/_rc_release.py): it holds exactly its manifest's entries,
   each with its sha256 and size, every link of every page is local and present, and the report and each sheet are
   PDFs. The zip holds the report, BOM and viewer, the product's and each shipped made part's STEP, the print files,
   a sheet `drawings/<PN>.pdf` exactly for each made part with a `[drawing]` block, the FreeCAD document exactly when
   the build's `cad.document` passed, and the assembly guide exactly when the record has operations. The manifest
   lists each approved waiver with its reason, and `mates_with` lists each interface between an existing part and
   another (M4.23). `bom.csv` has a row for each part the product ships."""

from __future__ import annotations

import csv
import io
import json
import shutil
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from _rc_candidate import Candidate, user_of
from _rc_m2 import assert_contained
from _rc_m3 import M3Run, Project, _build, _check_job, _machines, consumed_edit
from _rc_mcp import Served, open_or_init
from _rc_release import ALL_PASS, PDF_HEAD, benchhand_verify, recipient, verdicts

OWNER = "the M4 gate"
EXPORTS = "exports"
ALWAYS: tuple[str, ...] = (
    "index.html",
    "report.pdf",
    "bom.csv",
    "viewer.html",
    "step/product.step",
    "env/lock.txt",
)
"""The zip entries of every release with a product (design-v8.7 §10): the report, the BOM, the viewer, the product's
STEP and the environment lock."""
GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "M4 gate",
    "GIT_AUTHOR_EMAIL": "m4-gate@example.com",
    "GIT_COMMITTER_NAME": "M4 gate",
    "GIT_COMMITTER_EMAIL": "m4-gate@example.com",
}

Waivers = Mapping[tuple[str, str], str]
"""The caller's stated reason for waiving a check for one reason code: `(check, code)` to the reason. A pair with no
reason code, one with no result, is looked up by its status, `missing`."""


@dataclass(frozen=True)
class Record:
    """What `check_m4` reads of the copy before the flow: the made parts with a `[drawing]` block, whether the
    assembly declares operations, the interfaces between an existing part and another, and the parts by supply."""

    drawn: list[str]
    operations: bool
    mates: list[dict[str, str]]
    supply: dict[str, str]

    @classmethod
    def of(cls, project: Path) -> Record:
        parts = {
            path.parent.name: tomllib.loads(path.read_text(encoding="utf-8"))
            for path in sorted(project.glob("parts/*/part.toml"))
        }
        drawn = [pn for pn, part in parts.items() if part.get("supply") == "make" and "drawing" in part]
        assembly_file = project / "assembly.toml"
        assembly = tomllib.loads(assembly_file.read_text(encoding="utf-8")) if assembly_file.is_file() else {}
        placed = {occ: entry["pn"] for occ, entry in assembly.get("occurrence", {}).items() if "pn" in entry}
        interfaces_file = project / "interfaces.toml"
        interfaces = (
            tomllib.loads(interfaces_file.read_text(encoding="utf-8")) if interfaces_file.is_file() else {}
        )
        supply = {pn: part.get("supply", "") for pn, part in parts.items()}
        mates = []
        for name, each in sorted(interfaces.items()):
            ends = [placed.get(each[end]["occ"], each[end]["occ"]) for end in ("a", "b")]
            existing = [pn for pn in ends if supply.get(pn) == "existing"]
            if len(existing) == 1:
                other = next(pn for pn in ends if pn != existing[0])
                mates.append(
                    {"interface": name, "existing": existing[0], "part": other, "kind": each["kind"]}
                )
        return cls(drawn, bool(assembly.get("operation")), mates, supply)


@dataclass
class M4Run(M3Run):
    """The replies of `run_m4`, by step, its one build, the record's facts, the exports before the approval, the
    owner's `benchhand verify`, and what the recipient found in the zip."""

    record: Record | None = None
    exports_unapproved: list[str] = field(default_factory=list)
    exports_end: list[str] = field(default_factory=list)
    waivers: list[dict[str, str]] = field(default_factory=list)
    owner: tuple[int, dict[str, Any]] | None = None
    recipient: dict[str, Any] = field(default_factory=dict)


def _exports(project: Path) -> list[str]:
    folder = project / EXPORTS
    return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []


def _pair_codes(pair: Mapping[str, Any]) -> list[str]:
    return list(pair["reasons"]) or [pair["status"]]


def waivers_for(view: Mapping[str, Any], stated: Waivers) -> tuple[list[dict[str, str]], list[str]]:
    """The approval's waivers of `view`'s waivable pairs, each from the reasons `stated` gives for its codes, and the
    pairs `stated` gives no reason for, as `<check> <subject> (<code>)`."""
    waivers: list[dict[str, str]] = []
    unstated: list[str] = []
    for pair in view["waivable"]:
        codes = _pair_codes(pair)
        missing = [code for code in codes if (pair["check"], code) not in stated]
        if missing:
            unstated += [f"{pair['check']} {pair['subject']} ({code})" for code in missing]
            continue
        reason = "; ".join(dict.fromkeys(stated[(pair["check"], code)] for code in codes))
        waivers.append({"check": pair["check"], "subject": pair["subject"], "reason": reason})
    return waivers, unstated


def _released(served: Served, run: M4Run, stated: Waivers) -> None:
    """Steps 3 to 6 on the server: compose unapproved, prepare, the two refused approvals, the approval, compose,
    compose again, and verify plain and with `recompose`."""
    version = run.builds["A"].version
    run.replies["compose.unapproved"] = served.call("release.compose", {"version": version})
    run.exports_unapproved = _exports(run.project)
    run.replies["prepare"] = served.call("release.prepare", {"version": version})
    prepared = run.payload("prepare")
    failed = [f"{pair['check']} {pair['subject']}: {pair['message']}" for pair in prepared["view"]["failed"]]
    run.waivers, unstated = waivers_for(prepared["view"], stated)
    assert (failed, unstated) == ([], []), (
        f"release pairs that fail, which no waiver can clear: {failed}; waivable pairs with no stated reason: "
        f"{unstated}"
    )
    approval = {
        "version": version,
        "view_sha256": prepared["view_sha256"],
        "by": OWNER,
        "channel": "chat",
        "quote": "Release it with those waivers",
    }
    run.replies["approve.unwaived"] = served.call("release.approve", {**approval, "waivers": []})
    stale = ("0" if prepared["view_sha256"][0] != "0" else "1") + prepared["view_sha256"][1:]
    run.replies["approve.stale"] = served.call(
        "release.approve", {**approval, "view_sha256": stale, "waivers": run.waivers}
    )
    run.replies["approve"] = served.call("release.approve", {**approval, "waivers": run.waivers})
    run.replies["compose"] = served.call("release.compose", {"version": version})
    run.replies["compose.again"] = served.call("release.compose", {"version": version})
    run.exports_end = _exports(run.project)
    run.replies["verify"] = served.call("version.verify", {"version": version})
    run.replies["verify.recompose"] = served.call("version.verify", {"version": version, "recompose": True})


def run_m4(candidate: Candidate, root: Path, source: Path, stated: Waivers) -> M4Run:
    """M4's flow on a copy of `source`, made under `root` without `.git/` and benchhand's local state, through the
    installed candidate, as a user of it with caches, a home and a git identity of their own under `root`. `stated`
    gives the reason for each waiver (`Waivers`)."""
    project, env, _ = user_of(candidate, root)
    env |= GIT_IDENTITY
    shutil.rmtree(project)
    shutil.copytree(source, project, symlinks=False, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    project = project.resolve()
    assert_contained(project)
    run = M4Run(project, Project.of(project), consumed_edit(project), env, record=Record.of(project))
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
        _build(served, run, "A")
        _released(served, run, stated)
        served.close()
    finally:
        served.kill()
        (root / "replies.json").write_text(json.dumps(run.replies, indent=1), encoding="utf-8")
    run.owner = benchhand_verify(candidate, project, env)
    run.recipient = recipient(project / run.payload("compose")["zip"], root)
    return run


# The checks


def _codes(run: M4Run, step: str) -> list[str]:
    return [finding["code"] for finding in run.replies[step]["findings"]]


def check_m4(run: M4Run, stated: Waivers) -> None:
    """Every check of the module docstring's steps."""
    assert run.payload("project.open")
    build = run.builds["A"]
    _check_job(run, build)
    attach = build.result["result"]["payload"]["attach"]
    assert attach["outcome"] == "attached", attach
    assert attach["ref"].endswith(f"/builds/{build.version_commit}"), attach
    _check_approval(run, stated)
    _check_composed(run)
    _check_verified(run)
    _check_handover(run)


def _check_approval(run: M4Run, stated: Waivers) -> None:
    """Steps 3 and 4."""
    assert run.replies["compose.unapproved"]["status"] != "ok", run.replies["compose.unapproved"]
    assert _codes(run, "compose.unapproved") == ["release.not_approved"], run.replies["compose.unapproved"]
    assert run.exports_unapproved == [], run.exports_unapproved
    view = run.payload("prepare")["view"]
    assert view["failed"] == [], view["failed"]
    assert len(run.waivers) == len(view["waivable"])
    used = {(pair["check"], code) for pair in view["waivable"] for code in _pair_codes(pair)}
    assert sorted(set(stated) - used) == [], "a stated waiver reason no waivable pair needs"
    if view["waivable"]:
        assert run.replies["approve.unwaived"]["status"] != "ok", run.replies["approve.unwaived"]
        assert "release.blocked" in _codes(run, "approve.unwaived"), run.replies["approve.unwaived"]
    assert run.replies["approve.stale"]["status"] != "ok", run.replies["approve.stale"]
    assert "release.stale" in _codes(run, "approve.stale"), run.replies["approve.stale"]
    assert run.replies["approve"]["status"] == "ok", run.replies["approve"]


def _check_composed(run: M4Run) -> None:
    """Step 5."""
    composed = run.payload("compose")
    version = run.builds["A"].version
    assert (composed["version"], composed["release_tag"]) == (version, f"refs/tags/release/v{version}")
    zip_name = composed["zip"]
    assert zip_name.startswith(f"{EXPORTS}/") and zip_name.endswith(".zip"), zip_name
    assert (run.project / zip_name).is_file()
    assert _codes(run, "compose.again") == ["release.released"], run.replies["compose.again"]
    assert run.exports_end == [Path(zip_name).name], run.exports_end


def _check_verified(run: M4Run) -> None:
    """Step 6."""
    assert verdicts(run.payload("verify")) == ALL_PASS, run.payload("verify")
    recomposed = run.payload("verify.recompose")
    assert verdicts(recomposed) == {**ALL_PASS, "recompose": "pass"}, recomposed
    assert recomposed["zip"]["recomposed"] == "equal", recomposed["zip"]
    assert run.owner is not None
    code, envelope = run.owner
    assert (code, envelope["status"], verdicts(envelope["payload"])) == (0, "ok", ALL_PASS), envelope


def expected_entries(run: M4Run) -> set[str]:
    """The build entries the zip must hold, from the record and the build's own results, never from the release's
    payload, which this check doesn't trust; the zip must hold nothing else under `drawings/` and `cad/`."""
    assert run.record is not None
    build = run.builds["A"]
    required: set[str] = set(ALWAYS)
    for pn, process in run.facts.made.items():
        required.add(f"step/{pn}.step")
        if process == "fdm":
            required |= {f"print/{pn}.3mf", "print/hints.json"}
    required |= {f"drawings/{pn}.pdf" for pn in run.record.drawn}
    document = build.results("cad.document").get("project", {})
    if document.get("status") == "pass":
        required.add(next(row["role"] for row in build.receipt["outputs"] if row["role"].startswith("cad/")))
    if run.record.operations:
        required.add("assembly.html")
    exact = {"drawings/": {e for e in required if e.startswith("drawings/")}}
    exact["cad/"] = {e for e in required if e.startswith("cad/")}
    held = set(run.recipient["files"])
    for prefix, wanted in exact.items():
        found = {path for path in held if path.startswith(prefix)}
        assert found == wanted, (prefix, sorted(found), sorted(wanted))
    assert ("assembly.html" in held) is run.record.operations, (
        "assembly.html without operations, or none with them"
    )
    return required


def _check_handover(run: M4Run) -> None:
    """Step 7."""
    assert run.record is not None
    found = run.recipient
    assert set(found["files"]) == set(found["listed"]) | {"manifest.json", "okh.toml"}, found["files"]
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], []), found
    required = expected_entries(run)
    assert sorted(required - set(found["files"])) == [], "the zip lacks a required entry"
    pdfs = ["report.pdf", *(path for path in found["files"] if path.startswith("drawings/"))]
    assert all(found["heads"][path].startswith(PDF_HEAD) for path in pdfs), found["heads"]
    approved = {f"{w['check']} {w['subject']}": w["reason"] for w in run.waivers}
    assert found["waiver_reasons"] == approved, found["waiver_reasons"]
    assert found["mates_with"] == run.record.mates, found["mates_with"]
    assert found["approved_by"] == OWNER
    folder = Path(found["folder"])
    with (folder / "bom.csv").open(encoding="utf-8", newline="") as handle:
        text = handle.read()
    rows = list(csv.DictReader(io.StringIO(text)))
    listed = {value for row in rows for value in row.values()}
    shipped = [pn for pn, supply in run.record.supply.items() if supply in ("make", "buy")]
    assert sorted(pn for pn in shipped if pn not in listed) == [], text
