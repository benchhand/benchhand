# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M5.6's installed-wheel journey (design-v8.7 §14 M5.6, §§1, 10; bead bhn-dvcjf.6) [C-29, C-35, K-7].

The candidate is the release tooling's (tests/_rc_candidate.py): its host wheels in a venv outside the checkout, and
its own wheel folder as the user's ``BENCHHAND_WHEELHOUSE``, from which the host builds each provider's environment.
The journey runs on any host the wheels install on; the macOS run is CI's.

**The agent's run** starts from an empty folder and a brief: the project's folder in the user's new, empty git
repository. ``project.open`` there is ``project.not_found``. The agent's own editor writes the brief as ``spec.md``
and the record's files, since ``record.edit`` changes only a file that exists (``record.missing``) [C-29]. Through
the installed ``benchhand mcp`` it opens the folder with ``init``, and with ``adopt_repository`` once
``git.enclosing_repo`` asks for it, creates each machine the project lacks through the guided ``machine.new``, saves
0.1.0, builds it with
``model.build`` as a job, prepares the release, approves it with a waiver of each waivable pair, composes it, and
runs ``version.verify``, with ``recompose`` too. A restore of 0.1.0 over an unsaved edit of ``spec.md`` then leaves
the edit in ``.benchhand/recovered/``.

**The owner** runs the installed ``benchhand verify`` in the folder. **The recipient** gets only the zip: a Python of
its own, isolated (``-I -S``, so no benchhand is importable) in a folder and home of its own with no ``PATH``,
extracts it under a path with spaces and checks it as §10's recipient test does, with the standard library only.
**The backup** is §1's rule: the repo copied with no benchhand process running, restored into a clean folder, where
the installed ``benchhand verify`` passes.

``sheet-bracket`` runs here. ``lamp-fdm-full``, the lamp with its steps, sheets and FCStd, needs the lamp's part
sheets (bhn-hdcaj.36), so its fixture isn't committed yet and its case is a strict xfail.

It builds the candidate and the kernel and flatmat environments: a ``wheel`` test, never a PR's fast tier."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from _rc_candidate import Candidate, build_candidate, user_of
from _rc_mcp import Served
from _rc_release import ALL_PASS, DXF_HEAD, PDF_HEAD, benchhand_verify, recipient, verdicts
from _rc_wheels import ROOT, UV
from benchhand_core.project.ulid import new_ulid
from freecad_real import real_freecadcmd, wanted_version

pytestmark = [
    pytest.mark.wheel,
    pytest.mark.xdist_group("journey"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]

FIXTURES = ROOT / "tests" / "fixtures"
SHEET_BRACKET = FIXTURES / "sheet-bracket"
LAMP_FDM = FIXTURES / "lamp-fdm"
LAMP_FDM_FULL = FIXTURES / "lamp-fdm-full"
"""The lamp with its steps, part sheets and FreeCAD document, which bhn-hdcaj.36's sheets complete."""
BRACKET_BRIEF = (
    "# Bracket\n\n"
    "A 2 mm DC01 bracket for the shop's press brake `brake-a`: a 40 mm wide base, 30 mm deep, with two 90 degree\n"
    "bends of 2 mm inner radius that raise 20 mm flanges, a 6 mm hole in the base, and a relief at each end of each\n"
    "bend. Ship the flat pattern and the bend table to the shop.\n"
)
LAMP_BRIEF = (
    "# Desk lamp\n\nAn FDM desk lamp: a weighted base, two arm links and a shade, with its assembly steps, a part\n"
    "sheet for each printed part and a FreeCAD document of the assembly.\n"
)
LAMP_FDM_BRIEF = "# Desk lamp\n\nAn FDM desk lamp: a weighted base, two arm links and a shade, printed on the shop's H2D.\n"
SPEC = "spec.md"
WORKSHOP = "workshop"
"""The user's git repository, new and empty, which holds the project in a folder of its own."""
OPEN_ATTEMPTS = 3
EDIT = "\nAn unsaved line of the owner's, which the restore displaces.\n"
OWNER = "Sjors"
BUILD_S = 3600
POLL_S = 2


@dataclass
class Journey:
    """The replies of one run of the journey, by step, the project folder, the user's environment, and the
    installed ``benchhand verify --json`` runs: the owner's in the folder, and the one in the restored backup."""

    folder: Path
    env: dict[str, str]
    replies: dict[str, dict[str, Any]] = field(default_factory=dict)
    owner: tuple[int, dict[str, Any]] | None = None
    restored: tuple[int, dict[str, Any]] | None = None
    restored_folder: Path | None = None
    recipient: dict[str, Any] = field(default_factory=dict)

    def payload(self, step: str) -> dict[str, Any]:
        envelope = self.replies[step]
        assert envelope["status"] == "ok", (step, envelope)
        return envelope["payload"]

    def codes(self, step: str) -> list[str]:
        return [finding["code"] for finding in self.replies[step]["findings"]]


def _write_record(folder: Path, source: Path, brief: str) -> None:
    """What the agent's own editor writes into the empty folder: the brief as ``spec.md``, and the record's files."""
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if path.is_file() and relative.name != "README.md" and "__pycache__" not in relative.parts:
            (folder / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, folder / relative)
    (folder / SPEC).write_text(brief, encoding="utf-8")


def _machines(served: Served, journey: Journey) -> None:
    """Each machine the project uses and lacks, created through the guided ``machine.new`` from its examples."""
    journey.replies["machine.list"] = listed = served.call("machine.list", {})
    for number, action in enumerate(listed["next_actions"]):
        assert action["tool"] == "machine.new", listed
        guided = served.call("machine.new", {**action["arguments"], "fields": {}})
        fields = {missing["field"]: missing["example"] for missing in guided["payload"]["missing"]}
        journey.replies[f"machine.new.{number}"] = served.call(
            "machine.new", {**action["arguments"], "fields": fields}
        )


def _started(candidate: Candidate, scratch: Path, name: str, extra: dict[str, str] | None = None) -> Journey:
    """The user's new, empty git repository ``workshop`` under ``scratch``, its empty project folder ``name``, and
    the user's environment as a user of ``candidate``."""
    unused, env, _ = user_of(candidate, scratch)
    shutil.rmtree(unused)
    who = {"GIT_AUTHOR_NAME": OWNER, "GIT_AUTHOR_EMAIL": "owner@example.com"}
    env |= {
        **who,
        "GIT_COMMITTER_NAME": OWNER,
        "GIT_COMMITTER_EMAIL": who["GIT_AUTHOR_EMAIL"],
        **(extra or {}),
    }
    repo = scratch / WORKSHOP
    repo.mkdir()
    done = subprocess.run(  # noqa: S607 - the user's own git, as they make a repository
        ["git", "init", "-q", "-b", "main"], cwd=repo, env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    folder = repo / name
    folder.mkdir()
    return Journey(folder.resolve(), env)


def _opened(candidate: Candidate, journey: Journey, source: Path, brief: str) -> None:
    """Steps 1 and 2: the empty folder refused, the agent's editor writes the record, then each open the refusals
    name as their next action, the repository's adoption and ``init``, and the machines."""
    home = Path(journey.env["HOME"])
    first = Served(candidate.venv, journey.folder.parent.parent, home, journey.env)
    try:
        journey.replies["open.empty"] = first.call("project.open", {"folder": str(journey.folder)})
        _write_record(journey.folder, source, brief)
        arguments: dict[str, Any] = {"folder": str(journey.folder), "init": True}
        opened: dict[str, Any] = {}
        for attempt in range(OPEN_ATTEMPTS):
            journey.replies[f"open.{attempt}"] = opened = first.call("project.open", arguments)
            if opened["status"] != "refused":
                break
            (action,) = opened["next_actions"]
            assert action["tool"] == "project.open", opened
            arguments = action["arguments"]
        journey.replies["open"] = opened
        _machines(first, journey)
        first.close()
    finally:
        first.kill()


def _build(served: Served, journey: Journey) -> str:
    """Step 3: ``record.edit`` of a file not yet written, the save of 0.1.0, and its build as a job to its end."""
    journey.replies["guide"] = served.call("flow.guide", {})
    journey.replies["edit.new"] = served.call(
        "record.edit", {"path": "requirements.toml", "start": "0" * 64, "text": "# none yet\n"}
    )
    journey.replies["save"] = served.call(
        "version.save", {"message": "The first version", "op_id": new_ulid()}
    )
    version = journey.payload("save")["version"]
    journey.replies["build"] = started = served.call("model.build", {"version": version})
    assert started["status"] == "pending", started
    job_id = started["job"]["jobId"]
    deadline = time.monotonic() + BUILD_S
    while served.call("jobs.status", {"job_id": job_id})["payload"]["status"] in ("queued", "running"):
        assert time.monotonic() < deadline, f"the build of {version} didn't end within {BUILD_S} s"
        time.sleep(POLL_S)
    journey.replies["result"] = served.call("jobs.result", {"job_id": job_id})
    return version


def _released(served: Served, journey: Journey, version: str) -> None:
    """Step 4: prepare, approve with a waiver of each waivable pair, compose, and verify twice."""
    journey.replies["prepare"] = served.call("release.prepare", {"version": version})
    prepared = journey.payload("prepare")
    waivers = [
        {
            "check": pair["check"],
            "subject": pair["subject"],
            "reason": f"accepted for the first batch: {pair['check']}",
        }
        for pair in prepared["view"]["waivable"]
    ]
    approval = {
        "version": version,
        "view_sha256": prepared["view_sha256"],
        "by": OWNER,
        "channel": "chat",
        "quote": "Release it with those waivers",
        "waivers": waivers,
    }
    journey.replies["approve"] = served.call("release.approve", approval)
    journey.replies["compose"] = served.call("release.compose", {"version": version})
    journey.replies["verify"] = served.call("version.verify", {"version": version})
    journey.replies["verify.recompose"] = served.call(
        "version.verify", {"version": version, "recompose": True}
    )


def _recovered(served: Served, journey: Journey, version: str) -> None:
    """Step 5: an unsaved edit of ``spec.md``, then a restore of ``version`` over it."""
    with (journey.folder / SPEC).open("a", encoding="utf-8") as spec:
        spec.write(EDIT)
    journey.replies["restore"] = served.call("version.restore", {"version": version, "op_id": new_ulid()})


def backed_up_and_restored(folder: Path, scratch: Path) -> Path:
    """§1's rule on the repo that holds the project ``folder``: copied, its git dir included, with no benchhand
    process running, and that backup copied into a clean folder at another path. The restored project folder."""
    repo = folder.parent
    backup = scratch / "backup" / repo.name
    shutil.copytree(repo, backup, symlinks=True)
    clean = scratch / "a clean folder"
    clean.mkdir()
    restored = clean / repo.name
    shutil.copytree(backup, restored, symlinks=True)
    return restored / folder.name


def run_journey(
    candidate: Candidate, scratch: Path, source: Path, brief: str, extra: dict[str, str] | None = None
) -> Journey:
    """The whole journey on a copy of ``source`` written into an empty folder under ``scratch``."""
    journey = _started(candidate, scratch, source.name, extra)
    _opened(candidate, journey, source, brief)
    command = [str(candidate.venv / "bin" / "benchhand"), "mcp", "--project", str(journey.folder)]
    served = Served(candidate.venv, journey.folder, Path(journey.env["HOME"]), journey.env, command=command)
    try:
        version = _build(served, journey)
        _released(served, journey, version)
        _recovered(served, journey, version)
        served.close()
    finally:
        served.kill()
    journey.owner = benchhand_verify(candidate, journey.folder, journey.env)
    zip_name = journey.payload("compose")["zip"]
    journey.recipient = recipient(journey.folder / zip_name, scratch)
    journey.restored_folder = backed_up_and_restored(journey.folder, scratch)
    journey.restored = benchhand_verify(candidate, journey.restored_folder, journey.env)
    (scratch / "replies.json").write_text(json.dumps(journey.replies, indent=1), encoding="utf-8")
    return journey


@pytest.fixture(scope="module")
def candidate(tmp_path_factory: pytest.TempPathFactory) -> Candidate:
    return build_candidate(tmp_path_factory.mktemp("candidate"))


@pytest.fixture(scope="module")
def bracket(candidate: Candidate, tmp_path_factory: pytest.TempPathFactory) -> Journey:
    """One run of the journey on sheet-bracket, for the module."""
    return run_journey(candidate, tmp_path_factory.mktemp("bracket"), SHEET_BRACKET, BRACKET_BRIEF)


def test_the_agent_starts_from_an_empty_folder_and_a_brief_and_its_own_editor_writes_the_new_files(
    bracket: Journey,
) -> None:
    """[C-29] The empty folder is ``project.not_found``, with the ``init`` call as its next action; once the agent's
    editor wrote the brief and the record, ``init`` binds it, and ``record.edit`` of a file not yet written is
    ``record.missing``, so the editor writes new files. The saved version's ``spec.md`` is the brief."""
    assert bracket.replies["open.empty"]["status"] == "refused"
    assert bracket.codes("open.empty") == ["project.not_found"]
    assert [(a["tool"], a["arguments"]) for a in bracket.replies["open.empty"]["next_actions"]] == [
        ("project.open", {"folder": str(bracket.folder), "init": True})
    ]
    assert bracket.codes("open.0") == ["git.enclosing_repo"]
    assert [(a["tool"], a["arguments"]) for a in bracket.replies["open.0"]["next_actions"]] == [
        ("project.open", {"folder": str(bracket.folder), "adopt_repository": True, "init": True})
    ]
    assert bracket.payload("open")["root"] == str(bracket.folder)
    assert bracket.replies["edit.new"]["status"] == "error"
    assert bracket.codes("edit.new") == ["record.missing"]
    assert not (bracket.folder / "decisions").exists()
    assert bracket.payload("save")["version"] == "0.1.0"
    assert bracket.replies["guide"]["status"] == "ok"


def test_the_installed_candidate_builds_the_bracket_with_its_cut_files(bracket: Journey) -> None:
    """The build runs on the installed kernel and sheet-flatmat: BRK-0001 built, its DXF and bend table outputs."""
    kept = bracket.payload("result")["result"]
    assert kept["status"] == "ok", [(each["code"], each["message"]) for each in kept["findings"]]
    assert {row["pn"]: row["state"] for row in kept["payload"]["parts"]} == {"BRK-0001": "built"}


def test_the_release_is_prepared_approved_and_composed_with_a_waiver_of_each_waivable_pair(
    bracket: Journey,
) -> None:
    """[K-7] No release check fails; the approval names a waiver for each waivable pair; compose tags the release
    and writes the zip under ``exports/``."""
    view = bracket.payload("prepare")["view"]
    assert view["failed"] == []
    assert bracket.replies["approve"]["status"] == "ok", bracket.replies["approve"]
    composed = bracket.payload("compose")
    assert (composed["version"], composed["release_tag"]) == ("0.1.0", "refs/tags/release/v0.1.0")
    assert composed["zip"].startswith("exports/sheet-bracket-v0.1.0-") and composed["zip"].endswith(".zip")
    assert (bracket.folder / composed["zip"]).is_file()
    payload = {entry["path"] for entry in view["payload"]}
    assert {"cut/BRK-0001.dxf", "cut/BRK-0001.bends.json", "step/BRK-0001.step", "report.pdf"} <= payload
    pairs = sorted([pair["check"], pair["subject"]] for pair in view["waivable"])
    assert sorted(bracket.recipient["waivers"]) == pairs


def test_version_verify_and_the_owner_s_benchhand_verify_pass_every_check_of_the_release(
    bracket: Journey,
) -> None:
    """The agent's ``version.verify`` and the owner's installed ``benchhand verify`` pass every check, and with
    ``recompose`` the same zlib gives ``zip.recomposed: equal``."""
    assert verdicts(bracket.payload("verify")) == ALL_PASS
    recomposed = bracket.payload("verify.recompose")
    assert verdicts(recomposed) == {**ALL_PASS, "recompose": "pass"}
    assert recomposed["zip"]["recomposed"] == "equal"
    assert bracket.owner is not None
    code, envelope = bracket.owner
    assert (code, envelope["status"], verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)


def test_the_recipient_opens_the_bracket_s_zip_with_no_benchhand(bracket: Journey) -> None:
    """§10's recipient test: the zip holds exactly its manifest's entries, ``manifest.json`` and ``okh.toml``, each
    with its sha256 and size; every link is local and present; the report is a PDF, the cut file a DXF, and the bend
    table's K the press brake's coupon row's 0.42."""
    found = bracket.recipient
    assert set(found["files"]) == set(found["listed"]) | {"manifest.json", "okh.toml"}
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], [])
    assert found["heads"]["report.pdf"].startswith(PDF_HEAD)
    assert found["heads"]["cut/BRK-0001.dxf"].startswith(DXF_HEAD)
    assert found["bends"] == {"cut/BRK-0001.bends.json": [0.42]}
    assert found["approved_by"] == OWNER


def test_a_backup_by_the_rule_restored_into_a_clean_folder_keeps_the_recovered_edit_and_passes_benchhand_verify(
    bracket: Journey,
) -> None:
    """[C-35] The restore displaced the unsaved edit into ``.benchhand/recovered/``; the backup restored into a
    clean folder holds that edit and the issued zip, and the installed ``benchhand verify`` passes every check."""
    assert bracket.replies["restore"]["status"] == "ok", bracket.replies["restore"]
    assert bracket.restored_folder is not None and bracket.restored is not None
    slots = bracket.restored_folder / ".benchhand" / "recovered"
    held = [
        path.read_text(encoding="utf-8") for path in slots.rglob("*") if path.is_file() and path.name == SPEC
    ]
    assert [text for text in held if text.endswith(EDIT)], sorted(str(path) for path in slots.rglob("*"))
    assert (bracket.restored_folder / bracket.payload("compose")["zip"]).is_file()
    code, envelope = bracket.restored
    assert (code, envelope["status"], verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)
    assert envelope["payload"]["zip"]["present"] is True


@pytest.fixture(scope="module")
def lamp(candidate: Candidate, tmp_path_factory: pytest.TempPathFactory) -> Journey:
    """One run of the journey on lamp-fdm, for the module: an FDM project, whose build lays its printed parts on the
    machine's plates."""
    return run_journey(candidate, tmp_path_factory.mktemp("lamp"), LAMP_FDM, LAMP_FDM_BRIEF)


def test_the_lamp_fdm_release_ships_the_print_plates_its_build_laid_out(lamp: Journey) -> None:
    """M6.6a (bhn-bn3w.9.18), from the installed candidate: the release of lamp-fdm is prepared and composed with the
    two plate files, ``print/plates/h2d-1.3mf`` and ``.step``, among its manifest's entries and the zip's files,
    each with the sha256 and size the manifest names, and the owner's ``benchhand verify`` passes every check."""
    assert lamp.payload("prepare")["view"]["failed"] == []
    found = lamp.recipient
    plates = {"print/plates/h2d-1.3mf", "print/plates/h2d-1.step"}
    assert plates <= set(found["listed"])
    assert plates <= set(found["files"])
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], [])
    assert lamp.owner is not None
    code, envelope = lamp.owner
    assert (code, envelope["status"], verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)


def test_the_lamp_fdm_release_holds_an_okh_toml_that_says_it_is_partial_and_what_it_lacks(
    lamp: Journey,
) -> None:
    """M6.6b (bhn-bn3w.9.19), from the installed candidate: the zip's ``okh.toml`` names the project's title, the
    release's version and the manifest's readme and bill of materials, holds the approval's date, and its
    ``[benchhand]`` table says it is partial, derived from ``manifest.json``, and lacks the four fields OKH requires
    that a Benchhand record doesn't hold."""
    folder = Path(lamp.recipient["folder"])
    okh = tomllib.loads((folder / "okh.toml").read_text(encoding="utf-8"))
    manifest = json.loads((folder / "manifest.json").read_bytes())
    listed = {each["path"] for each in manifest["entries"]}

    assert okh["okhv"] == "2.4"
    assert okh["name"] == "Lamp arm"
    assert okh["version"] == manifest["version"]
    assert okh["release_date"] == manifest["approval"]["at"][:10]
    assert (okh["readme"], okh["bom"]) == ("index.html", "bom.csv")
    assert {okh["readme"], okh["bom"]} <= listed
    assert (okh["benchhand"]["partial"], okh["benchhand"]["source"]) == (True, "manifest.json")
    lacking = okh["benchhand"]["missing"]
    assert sorted(lacking) == sorted({"repo", "license", "licensor", "function"})
    assert not set(lacking) & set(okh)


@pytest.mark.xfail(raises=AssertionError, strict=True, reason="needs bhn-hdcaj.36: lamp part sheets")
def test_the_lamp_fdm_full_release_holds_its_steps_sheets_and_document_and_the_recipient_opens_it(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """[K-7] The journey on ``lamp-fdm-full``: the release holds the assembly guide, a part sheet for each made
    part and the FreeCAD document, verify passes, and the recipient opens it."""
    assert LAMP_FDM_FULL.is_dir(), (
        f"{LAMP_FDM_FULL} is the lamp with its part sheets, which bhn-hdcaj.36 completes"
    )
    candidate: Candidate = request.getfixturevalue("candidate")
    freecadcmd = real_freecadcmd(wanted_version())
    extra = {"FREECADCMD": str(freecadcmd.absolute())} if freecadcmd else {}
    lamp = run_journey(candidate, tmp_path_factory.mktemp("lamp"), LAMP_FDM_FULL, LAMP_BRIEF, extra)

    assert lamp.payload("prepare")["view"]["failed"] == []
    made = sorted(
        path.parent.name
        for path in LAMP_FDM_FULL.glob("parts/*/part.toml")
        if 'supply = "make"' in path.read_text(encoding="utf-8")
    )
    found = lamp.recipient
    assert {"assembly.html", "cad/lamp-fdm-full.FCStd", *(f"drawings/{pn}.pdf" for pn in made)} <= set(
        found["files"]
    )
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], [])
    assert all(found["heads"][f"drawings/{pn}.pdf"].startswith(PDF_HEAD) for pn in made)
    assert lamp.owner is not None and lamp.restored is not None
    assert [lamp.owner[0], lamp.restored[0]] == [0, 0]
    assert verdicts(lamp.owner[1]["payload"]) == ALL_PASS
