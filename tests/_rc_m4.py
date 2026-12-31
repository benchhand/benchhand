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
4. `release.prepare`: no pair fails. Each waivable pair is waived only by the one waiver (`Waiver`) that names its
   check and subject, only while the pair shows the status and reason codes the waiver states, and only when the
   copy of the record or the build's results bear out each code (`EVIDENCE`): a sampled wall at or above its limit,
   an unmeasured requirement the record holds, binds to no check and doesn't state `not-met`, unread features of
   STEP imports only, and so on. A pair no waiver clears and a waiver that names no pair fail the run before any
   approval, naming them. `release.approve` with no waivers is `release.blocked` while a pair needs one, and with a
   digest that isn't the view's is `release.stale` (M4.5);
5. `release.approve` with the waivers, then `release.compose`: the release tag and one zip under `exports/`. Composing
   again is `release.released`, and `exports/` still holds that one zip (M4.6);
6. `version.verify`, plain and with `recompose`, and the owner's installed `benchhand verify --json` in the folder:
   every check passes, and the recomposed zip is `equal` (M4.7);
7. the recipient, with no benchhand, opens the zip (tests/_rc_release.py): it holds exactly its manifest's entries,
   each with its sha256 and size, and every link of every page is local and present. The report and each sheet open
   as PDFs (tests/_rc_pdf.py), with text on every page: the report names the version and each part the product
   ships, and each sheet its part. The viewer opens offline in a Chrome, shows every made part, and a part toggles.
   The zip holds the report, BOM and viewer, the product's and each shipped made part's STEP, each FDM part's 3MF
   and STL and the print hints, a sheet `drawings/<PN>.pdf` exactly for each made part with a `[drawing]` block, the
   FreeCAD document exactly when the build's `cad.document` passed, and the assembly guide exactly when the record
   has operations. The manifest lists each approved waiver with its reason, and `mates_with` lists each interface
   between an existing part and another (M4.23). `bom.csv` has a row for each part the product ships."""

from __future__ import annotations

import csv
import html
import io
import json
import math
import shutil
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from _rc_candidate import Candidate, user_of
from _rc_m2 import assert_contained
from _rc_m3 import PRINT_FILES, M3Run, Project, _build, _check_job, _machines
from _rc_mcp import Served, open_or_init
from _rc_release import ALL_PASS, benchhand_verify, open_viewer, recipient, verdicts
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.lookup import Refused, Selected, lookup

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

MAX_PARTS = 64
"""More parts than any gate view here needs: a retrieve loop that never ends fails instead."""
Waivers = Sequence["Waiver"]
"""The owner's waivers, one per release pair (`Waiver`)."""


@dataclass(frozen=True)
class Waiver:
    """The owner's waiver of one release pair: its check and subject, the status and reason codes the pair must show,
    and the stated reason. A pair is waived only by the waiver that names it, only while it shows exactly that status
    and those codes, and only when the record or the build bears out each code that `EVIDENCE` holds to them."""

    check: str
    subject: str
    status: str
    codes: tuple[str, ...]
    reason: str

    @property
    def pair(self) -> str:
        return f"{self.check} {self.subject}"


@dataclass(frozen=True)
class Evidence:
    """What a waiver is held to: the copy of the record, and the build's results."""

    project: Path
    checks: list[dict[str, Any]]

    def result(self, check: str, subject: str) -> dict[str, Any]:
        return next((r for r in self.checks if (r["check"], r["subject"]) == (check, subject)), {})

    def toml(self, relative: str) -> dict[str, Any]:
        path = self.project / relative
        return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def part(self, pn: str) -> dict[str, Any] | None:
        found = self.toml(f"parts/{pn}/part.toml")
        return found or None


WALL_ROUNDING_MM = 1e-9
"""How far under its limit a sampled minimum may read and still count as at it: the float round-off of a wall drawn
at the limit, such as the push tube's 0.8 mm nose, which the build reads as 0.7999999999999999 mm and judges not
thin."""


def _wall_sampled(evidence: Evidence, waiver: Waiver) -> str | None:
    """A sampled wall is waived only on a sampled minimum at or above the limit it was judged by, to its round-off."""
    result = evidence.result("fdm.min_feature", waiver.subject)
    measured = (result.get("measured") or {}).get("value")
    limit = (result.get("limit") or {}).get("value")
    if not isinstance(measured, int | float) or not isinstance(limit, int | float):
        return f"the build states no sampled minimum and limit (measured {measured}, limit {limit})"
    if measured >= limit or math.isclose(measured, limit, rel_tol=0.0, abs_tol=WALL_ROUNDING_MM):
        return None
    return f"the sampled minimum {measured} mm is under the {limit} mm limit"


def _not_measured(evidence: Evidence, waiver: Waiver) -> str | None:
    """An unmeasured requirement is waived only for one the record holds, not recorded `not-met`, that binds no
    check: no quantity, limit or `verified_by`."""
    requirement = evidence.toml("requirements.toml").get(waiver.subject)
    if not isinstance(requirement, dict):
        return "the record's requirements.toml holds no such requirement"
    if requirement.get("status") == "not-met":
        return "the record states it not-met"
    bound = sorted(key for key in ("quantity", "limit", "verified_by") if key in requirement)
    return f"the requirement binds a check ({', '.join(bound)})" if bound else None


def _step_import(part: dict[str, Any] | None) -> bool:
    return part is not None and "step" in part and "model" not in part


def _features_unread(evidence: Evidence, waiver: Waiver) -> str | None:
    """Unread features are waived only when the build lists each feature and each unread one is a STEP import's, never
    a modelled part's or an interfaces file the build refused."""
    features = (evidence.result("features_present", waiver.subject).get("report") or {}).get("features")
    if not features:
        return "the build lists no feature: the interfaces file is refused or names none"
    modelled = sorted(
        {
            f"{row.get('pn') or row.get('occ')}"
            for row in features
            if row.get("status") == "unread" and not _step_import(evidence.part(row.get("pn") or ""))
        }
    )
    return f"unread features of a part that isn't a STEP import: {', '.join(modelled)}" if modelled else None


def _material_missing(evidence: Evidence, waiver: Waiver) -> str | None:
    """A missing material table is waived only when the record's material has no `[<id>.fdm]` table."""
    material = (evidence.part(waiver.subject) or {}).get("material", "")
    held = evidence.toml("materials.toml").get(material)
    if not isinstance(held, dict):
        return f"the record's materials.toml holds no {material!r}"
    return f"{material} has an [{material}.fdm] table" if "fdm" in held else None


def _hint_missing(evidence: Evidence, waiver: Waiver) -> str | None:
    """A missing nozzle and layer hint is waived only when the part's `[hints.fdm]` states neither."""
    hints = ((evidence.part(waiver.subject) or {}).get("hints") or {}).get("fdm") or {}
    stated = sorted(set(hints) & {"nozzle_mm", "layer_height_mm"})
    return f"its [hints.fdm] states {', '.join(stated)}" if stated else None


EVIDENCE = {
    "wall.sampled": _wall_sampled,
    "requirement.not_measured": _not_measured,
    "features.unread": _features_unread,
    "material.missing": _material_missing,
    "hint.missing": _hint_missing,
}
"""What the record or the build must show for a waiver of each reason code, by code: None, or why it doesn't."""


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
    proposed: list[dict[str, str]] = field(default_factory=list)
    """The waivers of the stated ones (`Waiver`) that matched a waivable pair and its evidence: proposed for the
    approval, never applied until `release.approve` accepts them."""
    waivers: list[dict[str, str]] = field(default_factory=list)
    """The waivers applied: `proposed` once `release.approve` accepted them, else none."""
    unused: list[str] = field(default_factory=list)
    owner: tuple[int, dict[str, Any]] | None = None
    recipient: dict[str, Any] = field(default_factory=dict)
    viewer: dict[str, Any] = field(default_factory=dict)


def _exports(project: Path) -> list[str]:
    folder = project / EXPORTS
    return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []


def _refusal(pair: Mapping[str, Any], waiver: Waiver | None, evidence: Evidence) -> list[str]:
    name, codes = f"{pair['check']} {pair['subject']}", tuple(pair["reasons"])
    if waiver is None:
        return [f"{name} ({pair['status']} {list(codes)}): no waiver names it"]
    if (pair["status"], codes) != (waiver.status, waiver.codes):
        return [
            f"{name}: it is {pair['status']} {list(codes)}, its waiver is for {waiver.status} {list(waiver.codes)}"
        ]
    found = [(code, rule(evidence, waiver)) for code in codes if (rule := EVIDENCE.get(code)) is not None]
    return [f"{name} ({code}): {why}" for code, why in found if why]


def waivers_for(
    view: Mapping[str, Any], stated: Waivers, evidence: Evidence
) -> tuple[list[dict[str, str]], list[str]]:
    """The approval's waivers of `view`'s waivable pairs, each from the one waiver of `stated` that names it, and the
    pairs refused one: with no waiver, another status or codes than its waiver's, or a code the record or build
    doesn't bear out (`EVIDENCE`)."""
    named = {(waiver.check, waiver.subject): waiver for waiver in stated}
    waivers: list[dict[str, str]] = []
    refused: list[str] = []
    for pair in view["waivable"]:
        waiver = named.get((pair["check"], pair["subject"]))
        why = _refusal(pair, waiver, evidence)
        if why or waiver is None:
            refused += why
            continue
        waivers.append({"check": waiver.check, "subject": waiver.subject, "reason": waiver.reason})
    return waivers, refused


def unused(view: Mapping[str, Any], stated: Waivers) -> list[str]:
    """Each waiver of `stated` that names no waivable pair of `view`."""
    pairs = {(pair["check"], pair["subject"]) for pair in view["waivable"]}
    return sorted(waiver.pair for waiver in stated if (waiver.check, waiver.subject) not in pairs)


def host_freecad(host: Host) -> tuple[dict[str, str], list[Waiver]]:
    """The FreeCAD of `host`, the machine before the flow isolates its child: its absolute `FREECADCMD` for the
    child, since the child's own home hides a managed install, and the `cad.document` waiver only when the lookup
    finds no FreeCAD at all. A FreeCAD that is present and refused is passed on, so the build names why."""
    found = lookup(host)
    if isinstance(found, Selected):
        return {"FREECADCMD": str(found.executable.absolute())}, []
    if isinstance(found, Refused):
        return {"FREECADCMD": str(found.candidate.executable.absolute())}, []
    reason = (
        "this host has no FreeCAD (benchhand's lookup finds none under FREECADCMD, the managed installs, PATH or "
        "the usual places), so the build makes no FreeCAD document and the handover holds none"
    )
    return {}, [Waiver("cad.document", "project", "unknown", ("fcstd.freecad_missing",), reason)]


class Caller(Protocol):
    """What `whole_prepare` calls a tool on: a served `benchhand mcp` session, or a test's stand-in."""

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


def whole_prepare(served: Caller, reply: Mapping[str, Any]) -> dict[str, Any]:
    """`reply`, a `release.prepare` envelope, with its whole gate view: a view over the MCP result bound comes cut, a
    prefix of each `x-bounded` list, and `result.retrieve` gives the rest in parts (`release/view` 0.1.1, #1629). Each
    part's lists are joined on in order, and every other field must equal the first part's. A part that is lossy,
    names another digest or whole status, or a cut that never ends fails, so a cut view is never read as whole."""
    whole = json.loads(json.dumps(reply))
    assert whole["status"] == "ok", whole
    payload = whole["payload"]
    handle = (whole.get("truncated") or {}).get("handle")
    parts = 1
    while handle is not None:
        parts += 1
        assert parts <= MAX_PARTS, f"release.prepare's view takes more than {MAX_PARTS} parts"
        part = served.call("result.retrieve", {"handle": handle})
        assert part["status"] == "ok", part
        body = part["payload"]
        assert "lossy" not in body and body["whole_status"] == "ok", body
        if "payload" in body:
            sliced = body["payload"]
            assert sliced["view_sha256"] == payload["view_sha256"], (
                sliced["view_sha256"],
                payload["view_sha256"],
            )
            for key, value in sliced["view"].items():
                if isinstance(value, list):
                    payload["view"][key] += value
                else:
                    assert value == payload["view"][key], key
        handle = (part.get("truncated") or {}).get("handle")
    whole.pop("truncated", None)
    whole["parts"] = parts
    return whole


def _released(served: Caller, run: M4Run, stated: Waivers) -> None:
    """Steps 3 to 6 on the server: compose unapproved, prepare, with every part of a cut view (`whole_prepare`), the
    two refused approvals, the approval, compose, compose again, and verify plain and with `recompose`. A failed pair,
    a refused waiver or an unused one stops it before any `release.approve`: the matched waivers stay `proposed`, and
    none is applied."""
    version = run.builds["A"].version
    run.replies["compose.unapproved"] = served.call("release.compose", {"version": version})
    run.exports_unapproved = _exports(run.project)
    run.replies["prepare"] = whole_prepare(served, served.call("release.prepare", {"version": version}))
    prepared = run.payload("prepare")
    failed = [f"{pair['check']} {pair['subject']}: {pair['message']}" for pair in prepared["view"]["failed"]]
    evidence = Evidence(run.project, run.builds["A"].checks)
    run.proposed, refused = waivers_for(prepared["view"], stated, evidence)
    run.unused = unused(prepared["view"], stated)
    matched = sorted(f"{w['check']} {w['subject']}" for w in run.proposed)
    assert (failed, refused, run.unused) == ([], [], []), (
        f"release pairs that fail, which no waiver can clear: {failed}; waivable pairs no waiver clears: {refused}; "
        f"waivers that name no waivable pair: {run.unused}; proposed waivers that matched their pair, none applied "
        f"as no release.approve was called: {matched}"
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
        "release.approve", {**approval, "view_sha256": stale, "waivers": run.proposed}
    )
    run.replies["approve"] = served.call("release.approve", {**approval, "waivers": run.proposed})
    if run.replies["approve"]["status"] == "ok":
        run.waivers = run.proposed
    run.replies["compose"] = served.call("release.compose", {"version": version})
    run.replies["compose.again"] = served.call("release.compose", {"version": version})
    run.exports_end = _exports(run.project)
    run.replies["verify"] = served.call("version.verify", {"version": version})
    run.replies["verify.recompose"] = served.call("version.verify", {"version": version, "recompose": True})


def run_m4(
    candidate: Candidate, root: Path, source: Path, stated: Waivers, extra: Mapping[str, str] | None = None
) -> M4Run:
    """M4's flow on a copy of `source`, made under `root` without `.git/` and benchhand's local state, through the
    installed candidate, as a user of it with caches, a home and a git identity of their own under `root`, and the
    variables of `extra`, such as the host's `FREECADCMD` (`host_freecad`). `stated` holds the waivers (`Waiver`)."""
    project, env, _ = user_of(candidate, root)
    env |= GIT_IDENTITY | dict(extra or {})
    shutil.rmtree(project)
    shutil.copytree(source, project, symlinks=False, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    project = project.resolve()
    assert_contained(project)
    run = M4Run(project, Project.of(project), None, env, record=Record.of(project))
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
    run.viewer = open_viewer(Path(run.recipient["folder"]) / "viewer.html")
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
    assert len(run.proposed) == len(view["waivable"])
    assert run.unused == unused(view, stated) == [], "a waiver that names no waivable pair"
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
            required |= {*(f"print/{pn}.{kind}" for kind in PRINT_FILES), "print/hints.json"}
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


def check_pdfs(found: Mapping[str, Any], version: str, shipped: Sequence[str]) -> None:
    """The recipient's reading of the report and each sheet (`_rc_pdf`): each opens, with at least one page and
    text on every page; the report names the version and each part the product ships, and the sheet
    `drawings/<PN>.pdf` names its part."""
    pdfs = found["pdfs"]
    named = ["report.pdf", *(path for path in found["files"] if path.startswith("drawings/"))]
    unopened = {
        path: pdfs.get(path, {}).get("error", "not read")
        for path in named
        if "pages" not in pdfs.get(path, {})
    }
    assert unopened == {}, f"PDFs the recipient can't open: {unopened}"
    blank = [
        path for path in named if not pdfs[path]["pages"] or not all(p.strip() for p in pdfs[path]["pages"])
    ]
    assert blank == [], f"PDFs with no page, or a page with no text: {blank}"
    report = " ".join(pdfs["report.pdf"]["pages"])
    assert sorted(word for word in (version, *shipped) if word not in report) == [], report[:2000]
    for path in named[1:]:
        pn = Path(path).stem
        assert pn in " ".join(pdfs[path]["pages"]), (path, pdfs[path]["pages"])


def check_viewer(viewer: Mapping[str, Any], made: Sequence[str]) -> None:
    """The recipient's opening of the viewer offline (`open_viewer`): it runs with no error and no request but the
    file itself, shows every made part, and switching the first part off hides it and changes the drawing, and
    switching it on puts the drawing back."""
    assert viewer["exit"] == 0, f"the viewer didn't open: {viewer['stderr']}"
    assert (viewer["errors"], set(viewer["requests"])) == ([], {"file"}), viewer
    first, hidden, shown = viewer["first"], viewer["hidden"], viewer["shown"]
    parts = first["parts"]
    assert parts and all(part["visible"] for part in parts) and all(first["boxes"]), first
    assert sorted(set(made) - {part["pn"] for part in parts}) == [], (
        "made parts the viewer doesn't show",
        parts,
    )
    assert [part["visible"] for part in hidden["parts"]] == [False] + [True] * (len(parts) - 1), hidden
    assert hidden["drawing"] != first["drawing"], "switching a part off doesn't change the drawing"
    assert ([part["visible"] for part in shown["parts"]], shown["drawing"]) == (
        [True] * len(parts),
        first["drawing"],
    )


def authored_steps(project: Path) -> list[dict[str, Any]]:
    """The operations the record at `project` authors in its `assembly.toml`, in the order it gives them; none
    without one."""
    assembly = project / "assembly.toml"
    if not assembly.is_file():
        return []
    return list(tomllib.loads(assembly.read_text(encoding="utf-8")).get("operation", []))


def check_guide(found: Mapping[str, Any], steps: Sequence[Mapping[str, Any]]) -> None:
    """The recipient's reading of `assembly.html`: it holds a section for each authored step, by its id, with each
    of that step's instructions (benchhand_core.report.guide's `render_guide`). A record with no steps has no guide."""
    assert steps, "the record authors no steps, so it has no guide to check"
    page = Path(found["folder"]) / "assembly.html"
    assert "assembly.html" in found["files"], "the zip holds no assembly guide"
    text = page.read_text(encoding="utf-8")
    missing = [step["id"] for step in steps if f'id="step-{html.escape(step["id"])}"' not in text]
    assert missing == [], f"steps the assembly guide lacks: {missing}"
    untold = [
        (step["id"], told)
        for step in steps
        for told in step.get("instructions", [])
        if f"<li>{html.escape(told)}</li>" not in text
    ]
    assert untold == [], f"instructions the assembly guide lacks: {untold}"


def _check_handover(run: M4Run) -> None:
    """Step 7."""
    assert run.record is not None
    found = run.recipient
    assert set(found["files"]) == set(found["listed"]) | {"manifest.json", "okh.toml"}, found["files"]
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], []), found
    required = expected_entries(run)
    assert sorted(required - set(found["files"])) == [], "the zip lacks a required entry"
    shipped = [pn for pn, supply in run.record.supply.items() if supply in ("make", "buy")]
    check_pdfs(found, run.builds["A"].version, shipped)
    check_viewer(run.viewer, list(run.facts.made))
    approved = {f"{w['check']} {w['subject']}": w["reason"] for w in run.waivers}
    assert found["waiver_reasons"] == approved, found["waiver_reasons"]
    assert found["mates_with"] == run.record.mates, found["mates_with"]
    assert found["approved_by"] == OWNER
    folder = Path(found["folder"])
    with (folder / "bom.csv").open(encoding="utf-8", newline="") as handle:
        text = handle.read()
    rows = list(csv.DictReader(io.StringIO(text)))
    listed = {value for row in rows for value in row.values()}
    assert sorted(pn for pn in shipped if pn not in listed) == [], text
