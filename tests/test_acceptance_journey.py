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
extracts it under a path with spaces and checks it as §10's recipient test does, with the standard library only,
and with M4's checks (tests/_rc_m4.py): every PDF readable; for the lamp, ``assembly.html`` holding its authored steps
and the viewer opened offline in a Chrome (``PUPPETEER_EXECUTABLE_PATH`` or one on ``PATH``, with ``pnpm install`` in
ui/).
**The backup** is §1's rule: the repo copied with no benchhand process running, restored into a clean folder, where
the installed ``benchhand verify`` passes. A restore of the lamp's backup with ``<C>/large/`` left out fails it.

``sheet-bracket``, ``lamp-fdm-full``, the lamp with its steps, sheets and FCStd, and ``lamp-mixed``, the lamp whose arm
links are sheet-metal parts beside its printed ones, run here. The lamp's run lowers the
large-file threshold of the installed ``benchhand mcp`` (``LARGE_BYTES``), as ``release/test_backup.py`` does in
process, so its backup holds a released large output. Its FreeCAD document needs a ``freecadcmd`` on the host
(``tools/ci/freecad_real.py``): without one, ``cad.document`` is ``unknown`` with ``fcstd.freecad_missing``, which
every run's release waives like every other waivable pair, and the one case that reads the document skips, which the FreeCAD qualification workflow counts as a failure.

It builds the candidate and the kernel and flatmat environments: a ``wheel`` test, never a PR's fast tier. It is
rc.11's acceptance, ``pytest -m rc11 --refuse-skips --expect-cases tools/release/acceptance-rc11-cases.txt``, so the
release gate never credits the journey with a case skipped or left out of the selection. ``release/test_backup.py``
runs the same backup cases in process, against the checkout, and isn't part of it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import build_speed
import pytest
from _mixed_checks import assert_checked_by_own_process
from _rc_candidate import Candidate, build_candidate, user_of
from _rc_m4 import authored_steps, check_guide, check_pdfs, check_viewer, whole_prepare
from _rc_mcp import Served, confirmed_action
from _rc_release import ALL_PASS, DXF_HEAD, benchhand_verify, open_viewer, recipient, verdicts
from _rc_wheels import ROOT, UV
from benchhand_core.project.ulid import new_ulid
from freecad_real import real_freecadcmd, wanted_version
from wait_support import wait_until

JOURNEY_TIMEOUT_S = 3600
"""Each case's bound, its module fixture's journey included, when a run keeps pytest-timeout's limit."""

pytestmark = [
    pytest.mark.wheel,
    pytest.mark.rc11,
    # pytest-timeout's 120 s default would end a journey's first case; this bound holds in every run,
    # `task test-wheel`'s too, long enough for the lamp's builds.
    pytest.mark.timeout(JOURNEY_TIMEOUT_S),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]

JOURNEY_GROUPS = {
    name: pytest.mark.xdist_group(f"journey-{name}") for name in ("bracket", "lamp", "full", "mixed")
}
"""One `--dist loadgroup` group per journey module fixture: its cases share one worker, so the journey runs once, and
the four journeys run on separate workers rather than one after another on a single worker."""

FIXTURES = ROOT / "tests" / "fixtures"
SHEET_BRACKET = FIXTURES / "sheet-bracket"
LAMP_FDM = FIXTURES / "lamp-fdm"
LAMP_MIXED = FIXTURES / "lamp-mixed"
"""The lamp whose base and head are printed and whose two arm links are sheet-metal parts."""
LAMP_FDM_FULL = FIXTURES / "lamp-fdm-full"
"""The lamp with its steps (``lamp-fdm-steps``' assembly), its two reference sheets (``lamp-fdm-sheets``) and its
FreeCAD document."""
LARGE_BYTES = 1_000_000
"""The lamp run's large-file threshold: under the viewer's size, so the release holds a large output, and far under
the shipped 50 MB, so no lamp output needs to be that big."""
LOWERED_MCP = (
    "import sys\n"
    "import benchhand_core.kernel.attach as attach\n"
    "attach.LARGE_BYTES = int(sys.argv[1])\n"
    "from benchhand.cli import main\n"
    "main(sys.argv[2:])\n"
)
"""The installed ``benchhand`` with only the large-file threshold lowered, run by the venv's own Python."""
READBACK = "fdm.print_readback"
"""The check whose LMP-0001 row the lamp journey reads back."""
BRACKET_BRIEF = (
    "# Bracket\n\n"
    "A 2 mm DC01 bracket for the shop's press brake `brake-a`: a 40 mm wide base, 30 mm deep, with two 90 degree\n"
    "bends of 2 mm inner radius that raise 20 mm flanges, a 6 mm hole in the base, and a relief at each end of each\n"
    "bend. Ship the flat pattern and the bend table to the shop.\n"
)
LAMP_PARTS = (
    "a printed base, one aluminium arm link that the customer supplies and the project only names, a printed\n"
    "head with the shade built in, the two bushings and the heat-set insert"
)
LAMP_BRIEF = (
    f"# Desk lamp\n\nAn FDM desk lamp: {LAMP_PARTS}, with its assembly steps, a part\n"
    "sheet for each printed part and a FreeCAD document of the assembly.\n"
)
LAMP_FDM_BRIEF = f"# Desk lamp\n\nAn FDM desk lamp: {LAMP_PARTS}, printed on the shop's H2D.\n"
MIXED_BRIEF = (
    "# Desk lamp\n\nA desk lamp of two processes: a printed base and shade on the shop's H2D, and two arm links folded\n"
    "from 2 mm DC01 sheet on the press brake `brake-a`. Ship the printed parts' sheets and the folded parts' flat\n"
    "patterns and bend tables.\n"
)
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
    wait_until(
        lambda: (
            served.call("jobs.status", {"job_id": job_id})["payload"]["status"] not in ("queued", "running")
        ),
        BUILD_S,
        what=f"the build of {version} to end",
        interval=POLL_S,
    )
    journey.replies["result"] = served.call("jobs.result", {"job_id": job_id})
    built = journey.payload("result")["result"]
    # A build that failed attaches nothing, so release.prepare would refuse it as release.not_built with no word of
    # why (bhn-4x22w); say here what the build said.
    assert built["status"] == "ok", (version, [(each["code"], each["message"]) for each in built["findings"]])
    return version


def _released(served: Served, journey: Journey, version: str) -> None:
    """Step 4: prepare, with every part of a view over the MCP result bound (``whole_prepare``), approve with a
    waiver of each waivable pair, compose, and verify twice."""
    journey.replies["prepare"] = whole_prepare(served, served.call("release.prepare", {"version": version}))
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


def freecad_host() -> tuple[dict[str, str], Path | None]:
    """This host's ``freecadcmd`` of the wanted version, or None, and the environment that gives it to the build."""
    freecadcmd = real_freecadcmd(wanted_version())
    return ({"FREECADCMD": str(freecadcmd.absolute())} if freecadcmd else {}), freecadcmd


def build_checks(journey: Journey) -> list[dict[str, Any]]:
    """The rows of the ``checks.json`` of the journey's build job, as the build judged each pair."""
    job = journey.replies["build"]["job"]["jobId"]
    path = journey.folder / ".benchhand" / "tmp" / f"job-{job}" / "checks.json"
    return json.loads(path.read_bytes())["checks"]


def assert_document_checked(journey: Journey, freecadcmd: Path | None) -> None:
    """``cad.document`` is one of the build's checks and the list leaves it in: with a FreeCAD on the host it passes,
    with the release waiving nothing for it, and without one it is ``unknown`` with ``fcstd.freecad_missing``, never
    ``check.excluded``, which is what a list that leaves it out gives."""
    (document,) = [row for row in build_checks(journey) if row["check"] == "cad.document"]
    waived = {pair["check"] for pair in journey.payload("prepare")["view"]["waivable"]}
    if freecadcmd is None:
        assert (document["status"], document.get("reason")) == ("unknown", "fcstd.freecad_missing"), document
        assert "cad.document" in waived
    else:
        assert document["status"] == "pass", document
        assert "cad.document" not in waived
        assert any(path.startswith("cad/") and path.endswith(".FCStd") for path in journey.recipient["files"])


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


@dataclass(frozen=True)
class Host:
    """What a run adds to the user's machine: environment variables, and the served ``benchhand mcp``'s lowered
    large-file threshold, when given."""

    env: dict[str, str] = field(default_factory=dict)
    large_bytes: int | None = None


def run_journey(
    candidate: Candidate, scratch: Path, source: Path, brief: str, host: Host | None = None
) -> Journey:
    """The whole journey on a copy of ``source`` written into an empty folder under ``scratch``, on ``host``."""
    host = host or Host()
    journey = _started(candidate, scratch, source.name, host.env)
    _opened(candidate, journey, source, brief)
    if host.large_bytes is None:
        command = [str(candidate.venv / "bin" / "benchhand")]
    else:
        command = [str(candidate.venv / "bin" / "python"), "-c", LOWERED_MCP, str(host.large_bytes)]
    command += ["mcp", "--project", str(journey.folder)]
    served = Served(candidate.venv, journey.folder, Path(journey.env["HOME"]), journey.env, command=command)
    try:
        version = _build(served, journey)
        _released(served, journey, version)
        _recovered(served, journey, version)
        served.close()
    finally:
        served.kill()
        (scratch / "replies.json").write_text(json.dumps(journey.replies, indent=1), encoding="utf-8")
    journey.owner = benchhand_verify(candidate, journey.folder, journey.env)
    zip_name = journey.payload("compose")["zip"]
    journey.recipient = recipient(journey.folder / zip_name, scratch)
    journey.restored_folder = backed_up_and_restored(journey.folder, scratch)
    journey.restored = benchhand_verify(candidate, journey.restored_folder, journey.env)
    return journey


@pytest.fixture(scope="module")
def candidate(tmp_path_factory: pytest.TempPathFactory) -> Candidate:
    return build_candidate(tmp_path_factory.mktemp("candidate"))


@dataclass(frozen=True)
class FreeCadRun:
    """One run of the journey, and the ``freecadcmd`` its host gave the build, or None."""

    journey: Journey
    freecadcmd: Path | None


@pytest.fixture(scope="module")
def bracket_run(candidate: Candidate, tmp_path_factory: pytest.TempPathFactory) -> FreeCadRun:
    """One run of the journey on sheet-bracket, for the module, with this host's FreeCAD, when it has one."""
    env, freecadcmd = freecad_host()
    scratch = tmp_path_factory.mktemp("bracket")
    return FreeCadRun(run_journey(candidate, scratch, SHEET_BRACKET, BRACKET_BRIEF, Host(env)), freecadcmd)


@pytest.fixture(scope="module")
def bracket(bracket_run: FreeCadRun) -> Journey:
    return bracket_run.journey


@JOURNEY_GROUPS["bracket"]
def test_the_agent_starts_from_an_empty_folder_and_a_brief_and_its_own_editor_writes_the_new_files(
    bracket: Journey,
) -> None:
    """[C-29] The empty folder is ``project.not_found``, with the confirmed ``init`` call as its next action; once the
    agent's editor wrote the brief and the record, ``init`` asks for the user's yes and then binds it, and ``record.edit`` of a file not yet written is
    ``record.missing``, so the editor writes new files. The saved version's ``spec.md`` is the brief."""
    assert bracket.replies["open.empty"]["status"] == "refused"
    assert bracket.codes("open.empty") == ["project.not_found"]
    assert set(confirmed_action(bracket.replies["open.empty"], bracket.folder)) == {
        "folder",
        "init",
        "init_confirmation",
    }
    # the first init, with no confirmation, asks for the user's yes; the confirmed one meets the enclosing repository
    assert bracket.codes("open.0") == ["project.init_unconfirmed"]
    token = confirmed_action(bracket.replies["open.0"], bracket.folder)["init_confirmation"]
    assert bracket.codes("open.1") == ["git.enclosing_repo"]
    assert [
        (a["tool"], a["arguments"], a["needs_user"]) for a in bracket.replies["open.1"]["next_actions"]
    ] == [
        (
            "project.open",
            {
                "folder": str(bracket.folder),
                "adopt_repository": True,
                "init": True,
                "init_confirmation": token,
            },
            True,
        )
    ]
    assert bracket.payload("open")["root"] == str(bracket.folder)
    assert bracket.replies["edit.new"]["status"] == "error"
    assert bracket.codes("edit.new") == ["record.missing"]
    assert not (bracket.folder / "decisions").exists()
    assert bracket.payload("save")["version"] == "0.1.0"
    assert bracket.replies["guide"]["status"] == "ok"


@JOURNEY_GROUPS["bracket"]
def test_the_installed_candidate_builds_the_bracket_with_its_cut_files(bracket: Journey) -> None:
    """The build runs on the installed kernel and sheet-flatmat: BRK-0001 built, its DXF and bend table outputs."""
    kept = bracket.payload("result")["result"]
    assert kept["status"] == "ok", [(each["code"], each["message"]) for each in kept["findings"]]
    assert {row["pn"]: row["state"] for row in kept["payload"]["parts"]} == {"BRK-0001": "built"}


@JOURNEY_GROUPS["bracket"]
def test_the_release_is_prepared_approved_and_composed_with_a_waiver_of_each_waivable_pair(
    bracket_run: FreeCadRun,
) -> None:
    """[K-7] No release check fails; the bracket's ``cad.document`` is judged, not left out (bhn-1oget); the approval
    names a waiver for each waivable pair; compose tags the release and writes the zip under ``exports/``."""
    bracket = bracket_run.journey
    view = bracket.payload("prepare")["view"]
    assert view["failed"] == []
    assert_document_checked(bracket, bracket_run.freecadcmd)
    assert bracket.replies["approve"]["status"] == "ok", bracket.replies["approve"]
    composed = bracket.payload("compose")
    assert (composed["version"], composed["release_tag"]) == ("0.1.0", "refs/tags/release/v0.1.0")
    assert composed["zip"].startswith("exports/sheet-bracket-v0.1.0-") and composed["zip"].endswith(".zip")
    assert (bracket.folder / composed["zip"]).is_file()
    payload = {entry["path"] for entry in view["payload"]}
    assert {"cut/BRK-0001.dxf", "cut/BRK-0001.bends.json", "step/BRK-0001.step", "report.pdf"} <= payload
    pairs = sorted([pair["check"], pair["subject"]] for pair in view["waivable"])
    assert sorted(bracket.recipient["waivers"]) == pairs


@JOURNEY_GROUPS["bracket"]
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


@JOURNEY_GROUPS["bracket"]
def test_the_recipient_opens_the_bracket_s_zip_with_no_benchhand(bracket: Journey) -> None:
    """§10's recipient test: the zip holds exactly its manifest's entries, ``manifest.json`` and ``okh.toml``, each
    with its sha256 and size; every link is local and present; the report opens as a PDF with text on every page that
    names the version and BRK-0001 (M4's ``check_pdfs``), the cut file is a DXF, and the bend table's K the press
    brake's coupon row's 0.42."""
    found = bracket.recipient
    assert set(found["files"]) == set(found["listed"]) | {"manifest.json", "okh.toml"}
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], [])
    check_pdfs(found, "0.1.0", ["BRK-0001"])
    assert found["heads"]["cut/BRK-0001.dxf"].startswith(DXF_HEAD)
    assert found["bends"] == {"cut/BRK-0001.bends.json": [0.42]}
    assert found["approved_by"] == OWNER


@JOURNEY_GROUPS["bracket"]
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


@JOURNEY_GROUPS["lamp"]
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


@JOURNEY_GROUPS["lamp"]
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


@dataclass(frozen=True)
class FullLamp:
    """One run of the journey on ``lamp-fdm-full``, and the ``freecadcmd`` its host gave the build, or None."""

    journey: Journey
    freecadcmd: Path | None
    candidate: str = ""
    runner_before: dict[str, Any] = field(default_factory=dict)
    runner_after: dict[str, Any] = field(default_factory=dict)


@pytest.fixture(scope="module")
def full(candidate: Candidate, tmp_path_factory: pytest.TempPathFactory) -> FullLamp:
    """One run of the journey on lamp-fdm-full, for the module, with the large-file threshold lowered and this host's
    FreeCAD, when it has one, and the runner before and after it (``build_speed.runner``)."""
    env, freecadcmd = freecad_host()
    scratch = tmp_path_factory.mktemp("lamp-full")
    before = build_speed.runner()
    journey = run_journey(candidate, scratch, LAMP_FDM_FULL, LAMP_BRIEF, Host(env, LARGE_BYTES))
    return FullLamp(journey, freecadcmd, candidate.version, before, build_speed.runner())


def _made(source: Path) -> list[str]:
    """The made parts of the record at ``source``."""
    return sorted(
        path.parent.name
        for path in source.glob("parts/*/part.toml")
        if tomllib.loads(path.read_text(encoding="utf-8")).get("supply") == "make"
    )


def _shipped(source: Path) -> list[str]:
    """The parts the product of the record at ``source`` ships: those it makes or buys."""
    return sorted(
        path.parent.name
        for path in source.glob("parts/*/part.toml")
        if tomllib.loads(path.read_text(encoding="utf-8")).get("supply") in ("make", "buy")
    )


def _drawn(source: Path) -> list[str]:
    """The parts of the record at ``source`` that hold a ``[drawing]`` block, each of which has a sheet."""
    return sorted(
        path.parent.name
        for path in source.glob("parts/*/part.toml")
        if "drawing" in tomllib.loads(path.read_text(encoding="utf-8"))
    )


def _assert_print_readback(lamp: Journey) -> None:
    """bhn-g0han: the build read the weighted base's print files back on this host, Linux arm64 included, where the
    kernel's py-lib3mf reads them: exactly one ``fdm.print_readback`` row of LMP-0001, ``pass`` with no reason, that
    the receipt expected and the release needs no waiver for. LMP-0004's is the one the readback's reach can't judge
    at the fixture's shade wall (``readback.not_compared``, bhn-iradr), and the only ``fdm.print_readback`` the
    release waives."""
    job = lamp.folder / ".benchhand" / "tmp" / f"job-{lamp.replies['build']['job']['jobId']}"
    rows = [
        each for each in json.loads((job / "checks.json").read_bytes())["checks"] if each["check"] == READBACK
    ]
    base = [(each["status"], each.get("reason")) for each in rows if each["subject"] == "LMP-0001"]
    assert base == [("pass", None)], rows
    expected = json.loads((job / "receipt.json").read_bytes())["expected"]
    assert [each["subject"] for each in expected if each["check"] == READBACK].count("LMP-0001") == 1
    waivable = lamp.payload("prepare")["view"]["waivable"]
    waived = {
        (pair["subject"], pair["status"], tuple(pair["reasons"]))
        for pair in waivable
        if pair["check"] == READBACK
    }
    assert waived == {("LMP-0004", "unknown", ("readback.not_compared",))}, waived


@JOURNEY_GROUPS["full"]
def test_the_lamp_fdm_full_release_holds_its_assembly_guide_and_both_sheets_and_the_recipient_opens_it(
    full: FullLamp,
) -> None:
    """[K-7] The journey on ``lamp-fdm-full``: no release check fails; the zip holds the assembly guide its steps
    make, a PDF sheet for each part with a drawing block (LMP-0001 and LMP-0004), and a STEP for each made part;
    §10's recipient test finds every entry with its sha256 and size and every link local, and runs M4's checks
    (tests/_rc_m4.py): each PDF opens with text on every page, the report names the version and each shipped part and
    each sheet its part, ``assembly.html`` holds each authored step with its instructions, and the viewer opens
    offline in a Chrome, shows every made part and toggles one; and the agent's ``version.verify`` and the owner's
    installed ``benchhand verify`` pass every check."""
    lamp = full.journey
    assert lamp.payload("prepare")["view"]["failed"] == []
    assert lamp.replies["approve"]["status"] == "ok", lamp.replies["approve"]
    _assert_print_readback(lamp)
    composed = lamp.payload("compose")
    assert composed["zip"].startswith("exports/lamp-fdm-full-v0.1.0-"), composed
    drawn = _drawn(LAMP_FDM_FULL)
    assert drawn == ["LMP-0001", "LMP-0004"]
    found = lamp.recipient
    wanted = {
        "assembly.html",
        *(f"drawings/{pn}.pdf" for pn in drawn),
        *(f"step/{pn}.step" for pn in _made(LAMP_FDM_FULL)),
    }
    assert wanted <= set(found["files"]), sorted(wanted - set(found["files"]))
    assert set(found["files"]) == set(found["listed"]) | {"manifest.json", "okh.toml"}
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], [])
    check_pdfs(found, "0.1.0", _shipped(LAMP_FDM_FULL))
    check_guide(found, authored_steps(LAMP_FDM_FULL))
    check_viewer(open_viewer(Path(found["folder"]) / "viewer.html"), _made(LAMP_FDM_FULL))
    assert found["approved_by"] == OWNER
    assert verdicts(lamp.payload("verify")) == ALL_PASS
    assert verdicts(lamp.payload("verify.recompose")) == {**ALL_PASS, "recompose": "pass"}
    assert lamp.owner is not None
    code, envelope = lamp.owner
    assert (code, envelope["status"], verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)


@JOURNEY_GROUPS["full"]
def test_the_lamp_fdm_full_release_holds_the_freecad_document_its_build_made(full: FullLamp) -> None:
    """[K-7] With a FreeCAD on the host, ``cad.document`` passes unwaived and the zip holds
    ``cad/lamp-fdm-full.FCStd``, a zip archive as every FCStd is, with the manifest's sha256 and size. Without one
    the build can make no document, so the case skips; the FreeCAD qualification workflow counts that as a failure."""
    if full.freecadcmd is None:
        pytest.skip(
            "needs a freecadcmd (FREECADCMD, or one on PATH): the build makes no FreeCAD document without it"
        )
    lamp = full.journey
    waived = {pair["check"] for pair in lamp.payload("prepare")["view"]["waivable"]}
    assert "cad.document" not in waived
    found = lamp.recipient
    document = "cad/lamp-fdm-full.FCStd"
    assert document in found["files"] and document in found["listed"]
    assert document not in found["mismatched"]
    assert (Path(found["folder"]) / document).read_bytes()[:4] == b"PK\x03\x04"


@JOURNEY_GROUPS["full"]
def test_the_lamp_fdm_full_build_records_where_its_time_went(full: FullLamp, tmp_path: Path) -> None:
    """[bhn-7tkbu] The journey's one build of ``lamp-fdm-full`` reports each top-level stage it ran, and its record,
    the payload's stages with the work it did and the runner and its load, goes to the file
    ``BENCHHAND_BUILD_SPEED`` names, which a heavy-tier run uploads and the release notes compare with the previous
    candidate's (tools/ci/build_speed.py). The work names whether the build made and checked the FreeCAD document,
    which it does only with a FreeCAD on the host, so a candidate that lost it is never read as faster. Its ``export``
    stage makes that document, so it is measured only with a FreeCAD on the host; without one the stage does none of
    its work and is left out of the times (bead bhn-b6npy). It records and reports: no stage's time is ever a
    failure."""
    lamp = full.journey
    stages = lamp.payload("result")["result"]["payload"]["stages"]
    (document,) = [row for row in build_checks(lamp) if row["check"] == "cad.document"]
    kept = build_speed.record(
        stages,
        fixture=LAMP_FDM_FULL.name,
        candidate=full.candidate,
        workload={"freecad_document": document["status"] == "pass"},
        runners=(full.runner_before, full.runner_after),
    )
    target = Path(os.environ.get(build_speed.VARIABLE) or tmp_path / "build-speed.json")
    build_speed.write(target, kept)

    written = build_speed.load(target)
    assert written["workload"] == {"freecad_document": full.freecadcmd is not None}
    measured = {"parts", "process", "plates", "assemble", "checks", "finish"}
    if full.freecadcmd is not None:
        measured.add("export")
    else:
        assert "export" not in written["top_level"], written["top_level"]
    assert measured <= written["top_level"].keys(), written["top_level"]
    for name in measured:
        ran = sum(each["seconds"] for each in stages if each["stage"] == name)
        assert written["top_level"][name] == pytest.approx(ran, abs=0.01)
    assert written["total_s"] >= max(written["top_level"].values()) > 0


def _large_files(restored_folder: Path) -> dict[str, int]:
    """The files of ``<C>/large/`` in the restored repo's git dir, by name (their sha256), with their sizes."""
    return {
        path.name: path.stat().st_size
        for path in (restored_folder.parent / ".git" / "benchhand").glob("*/large/*")
        if path.is_file()
    }


@JOURNEY_GROUPS["full"]
def test_a_backup_of_the_lamp_holding_a_released_large_output_and_a_recovered_file_passes_benchhand_verify(
    full: FullLamp,
) -> None:
    """[C-35] §1's backup of the lamp's repo, restored into a clean folder: its ``<C>/large/`` holds a large output
    the release ships, at the sha256 the manifest names, its ``.benchhand/recovered/`` holds the edit the restore
    displaced, and the installed ``benchhand verify`` passes every check there, the zip present."""
    lamp = full.journey
    assert lamp.restored_folder is not None and lamp.restored is not None
    manifest = json.loads((Path(lamp.recipient["folder"]) / "manifest.json").read_bytes())
    large = _large_files(lamp.restored_folder)
    shipped = [entry for entry in manifest["entries"] if entry["sha256"] in large]
    assert shipped, (sorted(large), LARGE_BYTES)
    assert all(entry["size"] >= LARGE_BYTES for entry in shipped)
    slots = lamp.restored_folder / ".benchhand" / "recovered"
    held = [path.read_text(encoding="utf-8") for path in slots.rglob(SPEC) if path.is_file()]
    assert [text for text in held if text.endswith(EDIT)], sorted(str(path) for path in slots.rglob("*"))
    code, envelope = lamp.restored
    assert (code, envelope["status"], verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)
    assert envelope["payload"]["zip"]["present"] is True


@JOURNEY_GROUPS["full"]
def test_a_backup_that_left_out_the_large_files_of_the_lamp_fails_the_installed_benchhand_verify(
    candidate: Candidate, full: FullLamp, tmp_path: Path
) -> None:
    """[C-35] §1 says ``<C>/large/`` needs its own copy when the backup isn't the whole git dir: the lamp's restored
    backup, copied again with its ``<C>/large/`` left out, holds a build that isn't whole, so the installed
    ``benchhand verify`` fails the build and exits 1."""
    lamp = full.journey
    assert lamp.restored_folder is not None
    folder = backed_up_and_restored(lamp.restored_folder, tmp_path)
    large = sorted((folder.parent / ".git" / "benchhand").glob("*/large"))
    assert large and _large_files(folder), "the lamp's backup holds no <C>/large/ to leave out"
    for path in large:
        shutil.rmtree(path)

    code, envelope = benchhand_verify(candidate, folder, lamp.env)

    assert (code, envelope["verdict"]) == (1, "fail"), envelope
    checks = verdicts(envelope["payload"])
    assert checks["build"] == "fail", checks
    assert "pass" not in {checks["build"], checks["entries"]}, checks


FDM_PARTS = ["LMP-0001", "LMP-0004"]
SHEET_PARTS = ["LMP-0002", "LMP-0003"]
PLATE = "print/plates/h2d-1.3mf"
CORE_3MF = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


@pytest.fixture(scope="module")
def mixed(candidate: Candidate, tmp_path_factory: pytest.TempPathFactory) -> FreeCadRun:
    """One run of the journey on lamp-mixed, for the module: two printed parts on the H2D and two sheet parts on the
    press brake, with this host's FreeCAD, when it has one."""
    env, freecadcmd = freecad_host()
    scratch = tmp_path_factory.mktemp("lamp-mixed")
    return FreeCadRun(run_journey(candidate, scratch, LAMP_MIXED, MIXED_BRIEF, Host(env)), freecadcmd)


@JOURNEY_GROUPS["mixed"]
def test_the_mixed_lamp_release_checks_each_part_by_the_rules_and_the_machine_of_its_own_process(
    mixed: FreeCadRun,
) -> None:
    """[bhn-4lbpl] The journey on ``lamp-mixed``: no release check fails and every waived pair is a waivable one of
    the view. The build judged each printed part by ``fdm.*`` with ``fdm.fits_build_volume`` passed and no sheet
    check, each sheet part by the seven ``sheet.*`` checks at the verdict the press brake's tools, coupon and bed give
    (``tests/_mixed_checks.py``), with only the unproven bend order offered for a waiver, and ``cad.document`` of
    the whole."""
    lamp = mixed.journey
    view = lamp.payload("prepare")["view"]
    assert view["failed"] == []
    assert lamp.replies["approve"]["status"] == "ok", lamp.replies["approve"]
    assert_checked_by_own_process(build_checks(lamp), view["waivable"], printed=FDM_PARTS, sheet=SHEET_PARTS)
    assert_document_checked(lamp, mixed.freecadcmd)
    assert lamp.owner is not None
    code, envelope = lamp.owner
    assert (code, envelope["status"], verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)


def plate_parts(plate: Path) -> set[str]:
    """The names of the objects of the 3MF ``plate``, each a part laid on it."""
    with zipfile.ZipFile(plate) as archive:
        model = ElementTree.fromstring(archive.read("3D/3dmodel.model"))  # noqa: S314 - the test's own build output
    return {node.attrib["name"] for node in model.iter(f"{{{CORE_3MF}}}object")}


def bend_ks(table: Path) -> list[float]:
    """The K factor of each bend row of the bend table ``table``, in order."""
    return [bend["kFactor"] for bend in json.loads(table.read_bytes())["bends"]]


@JOURNEY_GROUPS["mixed"]
def test_the_mixed_lamp_release_holds_the_printed_parts_sheets_and_the_sheet_parts_cut_files_and_bend_tables(
    mixed: FreeCadRun,
) -> None:
    """[bhn-4lbpl] The zip holds a PDF sheet for each printed part that has a drawing block, a DXF and a bend table
    of the press brake's K (0.42, one row for each of the part's two bends) for each sheet part and the H2D's plate
    files, the plate's objects the printed parts and only those, and it holds no cut file of a printed part. §10's recipient test finds every entry and every link local."""
    found = mixed.journey.recipient
    files = set(found["files"])
    drawn = _drawn(LAMP_MIXED)
    assert drawn == FDM_PARTS
    assert {f"drawings/{pn}.pdf" for pn in drawn} <= files
    cut = {f"cut/{pn}.{kind}" for pn in SHEET_PARTS for kind in ("dxf", "bends.json")}
    assert cut <= files, sorted(cut - files)
    assert {PLATE, "print/plates/h2d-1.step"} <= files
    assert {path for path in files if path.startswith("cut/")} == cut
    assert plate_parts(Path(found["folder"]) / PLATE) == set(FDM_PARTS)
    assert not {
        path for path in files if path.startswith("drawings/") and any(pn in path for pn in SHEET_PARTS)
    }
    assert {f"step/{pn}.step" for pn in _made(LAMP_MIXED)} <= files
    assert all(found["heads"][path].startswith(DXF_HEAD) for path in cut if path.endswith(".dxf"))
    for pn in SHEET_PARTS:
        assert bend_ks(Path(found["folder"]) / f"cut/{pn}.bends.json") == [0.42, 0.42], pn
    assert set(found["files"]) == set(found["listed"]) | {"manifest.json", "okh.toml"}
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], [])
    check_pdfs(found, "0.1.0", _shipped(LAMP_MIXED))
    assert found["approved_by"] == OWNER
    assert mixed.journey.restored is not None
    code, envelope = mixed.journey.restored
    assert (code, envelope["status"], verdicts(envelope["payload"])) == (0, "ok", ALL_PASS)
