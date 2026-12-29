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
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from _rc_candidate import Candidate, build_candidate, model_tools_on, user_of
from _rc_mcp import Served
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
SPEC = "spec.md"
WORKSHOP = "workshop"
"""The user's git repository, new and empty, which holds the project in a folder of its own."""
OPEN_ATTEMPTS = 3
EDIT = "\nAn unsaved line of the owner's, which the restore displaces.\n"
OWNER = "Sjors"
BUILD_S = 3600
POLL_S = 2
CLI_TIMEOUT_S = 300
RECIPIENT = r"""
import hashlib, json, sys, zipfile
from html.parser import HTMLParser
from pathlib import Path

archive, folder = Path(sys.argv[1]), Path(sys.argv[2])
with zipfile.ZipFile(archive) as opened:
    opened.extractall(folder)
manifest = json.loads((folder / "manifest.json").read_bytes())
files = sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())
mismatched = []
for entry in manifest["entries"]:
    held = (folder / entry["path"]).read_bytes()
    if (hashlib.sha256(held).hexdigest(), len(held)) != (entry["sha256"], entry["size"]):
        mismatched.append(entry["path"])


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        self.found.extend(value for name, value in attrs if name in ("href", "src") and value)


external, broken = [], []
for page in (path for path in files if path.endswith(".html")):
    parser = Links()
    parser.feed((folder / page).read_text(encoding="utf-8"))
    for link in parser.found:
        if "://" in link or link.startswith("//"):
            external.append([page, link])
        elif not link.startswith(("#", "data:", "blob:", "about:", "javascript:")):
            target = (folder / page).parent / link.split("#", 1)[0].split("?", 1)[0]
            if not (target.resolve().is_relative_to(folder.resolve()) and target.exists()):
                broken.append([page, link])
heads = {path: (folder / path).read_bytes()[:8].hex() for path in files if path.endswith((".pdf", ".dxf"))}
bends = {
    path: sorted({bend["kFactor"] for bend in json.loads((folder / path).read_bytes())["bends"]})
    for path in files
    if path.endswith(".bends.json")
}
print(json.dumps({
    "files": files,
    "listed": sorted(entry["path"] for entry in manifest["entries"]),
    "mismatched": mismatched,
    "external": external,
    "broken": broken,
    "heads": heads,
    "bends": bends,
    "waivers": [[waiver["check"], waiver["subject"]] for waiver in manifest["waivers"]],
    "approved_by": manifest["approval"]["by"],
}))
"""
"""§10's recipient test with the standard library alone: the zip extracted, each manifest entry held to its sha256
and size, each page's links local and present, the head bytes of each PDF and DXF, and each bend table's K."""
PDF_HEAD = b"%PDF-".hex()
DXF_HEAD = b"  0\r\nSEC".hex(), b"  0\nSECT".hex(), b"0\nSECTIO".hex()
"""The first bytes of an ASCII DXF: a group code 0 and ``SECTION``, with CRLF or LF line ends."""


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


def benchhand_verify(candidate: Candidate, folder: Path, env: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """The installed ``benchhand verify --json``, run in ``folder``: its exit status and envelope."""
    done = subprocess.run(  # noqa: S603 - the installed console script, with fixed arguments
        [str(candidate.venv / "bin" / "benchhand"), "verify", "--json"],
        cwd=folder,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=CLI_TIMEOUT_S,
    )
    return done.returncode, json.loads(done.stdout)


def recipient(zip_path: Path, scratch: Path) -> dict[str, Any]:
    """§10's recipient test, as a recipient with no benchhand runs it: an isolated Python of its own, with a home and
    a working folder of its own and no ``PATH``, extracting a copy of the zip under a path with spaces."""
    machine = scratch / "the recipient's machine"
    (machine / "home").mkdir(parents=True)
    received = machine / "received" / zip_path.name
    received.parent.mkdir()
    shutil.copyfile(zip_path, received)
    script = machine / "open_release.py"
    script.write_text(RECIPIENT, encoding="utf-8")
    extracted = machine / "the release (as sent)"
    extracted.mkdir()
    done = subprocess.run(  # noqa: S603 - an isolated interpreter on a script of the test's own
        [sys.executable, "-I", "-S", str(script), str(received), str(extracted)],
        cwd=machine,
        env={"HOME": str(machine / "home")},
        capture_output=True,
        text=True,
        check=False,
        timeout=CLI_TIMEOUT_S,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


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
    model_tools_on(candidate.venv)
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


ALL_PASS = {
    "manifest": "pass",
    "machines": "pass",
    "build": "pass",
    "reuse": "pass",
    "release_tag": "pass",
    "zip": "pass",
    "entries": "pass",
}
"""Every check ``version.verify`` makes of a built and released version, each passed."""


def _verdicts(payload: dict[str, Any]) -> dict[str, str]:
    return {row["check"]: row["verdict"] for row in payload["checks"]}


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
    assert _verdicts(bracket.payload("verify")) == ALL_PASS
    recomposed = bracket.payload("verify.recompose")
    assert _verdicts(recomposed) == {**ALL_PASS, "recompose": "pass"}
    assert recomposed["zip"]["recomposed"] == "equal"
    assert bracket.owner is not None
    code, envelope = bracket.owner
    assert (code, envelope["status"], _verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)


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
    assert (code, envelope["status"], _verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)
    assert envelope["payload"]["zip"]["present"] is True


@pytest.mark.xfail(strict=True, reason="needs bhn-hdcaj.36: lamp part sheets")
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
    assert _verdicts(lamp.owner[1]["payload"]) == ALL_PASS
