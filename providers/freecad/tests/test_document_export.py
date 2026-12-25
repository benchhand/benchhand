# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``cad-app/document-export`` on the shipped FreeCAD manifest, without FreeCAD (design-v8.7 §22, M4.17; O26, C-63).

The conformance kit runs the shipped manifest's provider under a stand-in ``freecadcmd`` (``freecad_stand_in.py``)
whose ``FreeCAD`` module hangs in ``Part.read``, as a FreeCAD stuck on a STEP would, and notes the job's pid first.
The provider gets a built-looking environment through ``main(environment)``; ``test_host_hand_off.py`` covers the
host's hand-off. Spec 010's host then runs the shipped manifest with no FreeCAD and with a
FreeCAD 1.1.4 that the version list names as a candidate. ``test_document_export_freecad.py`` runs the hook under the
real FreeCAD.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from benchhand_cad_app_freecad.hooks import document_export
from benchhand_cad_app_freecad.hooks.document import SAVED_KEY, document_path, staged_path
from benchhand_cad_app_freecad.hooks.document_export import publish
from benchhand_cad_app_freecad.hooks.document_readback_job import NotSavedError, read_saved
from benchhand_contracts.models.provider.protocol_schema import (
    Coverage,
    HookParamsBase,
    HookResultBase,
    Status,
)
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.locator import FreeCADLocator
from benchhand_core.freecad.versions import VersionList, read_versions
from benchhand_provider import Context, contract
from benchhand_provider.conformance import Timers, load_manifest, run_conformance
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.runner import Report
from benchhand_provider.conformance.session import Reply, Session, provider_environment
from benchhand_provider.context import Request
from freecad_stand_in import (
    WAIT,
    assert_gone,
    host_over,
    make_environment,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture
)
from repo_support import CHECKOUT
from wait_support import wait_until

SHIPPED = (
    CHECKOUT / "packages/benchhand-core/src/benchhand_core/providers/builtin/freecad/benchhand-provider.toml"
)
METHOD = "cad-app/document-export"
FAST_TIMERS = Timers(cancel_grace=1.0, shutdown=2.0, exit=2.0)
HUNG_FREECAD = """
class _Document:
    Name = "benchhand"

def newDocument(name):
    return _Document()

def closeDocument(name):
    pass
"""
HUNG_PART = """\
import os, time

def read(path):
    with open({note!r} + ".partial", "w") as handle:
        handle.write(str(os.getpid()))
    os.replace({note!r} + ".partial", {note!r})  # whole: the test reads the pid once the note exists
    while True:
        time.sleep(0.1)
"""
UNREADABLE_PART = """\
def read(path):
    raise RuntimeError("not a STEP file FreeCAD can read")
"""
RACING_PART = """\
def read(path):
    with open({race!r}) as handle:
        destination = handle.read()
    with open(destination, "wb") as other:
        other.write({other!r})
    raise RuntimeError("not a STEP file FreeCAD can read")
"""
OTHER_SAVE = b"PK another program's save of the same name, which appeared while FreeCAD read the STEP"
EARLIER_DOCUMENT = b"PK an earlier run's document, which this call must not touch"
CANDIDATE_LIST = """
[[versions]]
version = "1.1.4"
status = "candidate"
release_url = "https://example.com/1.1.4"
checksums_url = "https://example.com/1.1.4/"

[[versions.platforms]]
name = "linux-x86_64"
kind = "appimage"
url = "https://example.com/1.1.4/a.AppImage"
sha256 = "{sha}"
""".replace("{sha}", "ab" * 32)


def occurrence(id_: str, **fields: Any) -> dict[str, Any]:
    return {"id": id_, "at": [0, 0, 0], "rot": {"axis": [0, 0, 1], "deg": 0}, "role": "product"} | fields


def scene(step: Path, **fields: Any) -> dict[str, Any]:
    """A one-part scene whose part's STEP is ``step``; ``fields`` replace the scene's own."""
    return {
        "project": "cube",
        "version": {"name": "0.1.0", "commit": "0" * 40},
        "parts": [{"pn": "CUB-0001", "title": "Cube", "supply": "make", "step": str(step)}],
        "subassemblies": [],
        "occurrences": [occurrence("cube", pn="CUB-0001")],
        "joints": [],
    } | fields


class HungKit:
    """The kit over the shipped manifest, run under a stand-in FreeCAD that hangs in ``Part.read``."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, part: str = HUNG_PART) -> None:
        stand_in = make_stand_in(tmp_path / "freecad")
        self.root, self.program = tmp_path, stand_in.freecadcmd
        lib = stand_in.freecadcmd.parent.parent / "lib"
        self.note = tmp_path / "job.pid"
        with (lib / "FreeCAD.py").open("a") as module:
            module.write(HUNG_FREECAD)
        self.race = tmp_path / "race.destination"
        (lib / "Part.py").write_text(part.format(note=str(self.note), race=str(self.race), other=OTHER_SAVE))
        monkeypatch.setenv("PATH", f"{stand_in.freecadcmd.parent}:{os.environ['PATH']}")
        monkeypatch.delenv("FREECADCMD", raising=False)
        environment = make_environment(tmp_path / "environment")
        self.command = [
            str(stand_in.freecadcmd),
            "-c",
            f"import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main({str(environment)!r})",
        ]
        step = tmp_path / "cube.step"
        step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
        self.inputs = {
            METHOD: {
                "slow": scene(step),
                "outside": scene(tmp_path / "missing.step"),
                "dangling": scene(step, occurrences=[occurrence("ghost", pn="NOT-0001")]),
                "cyclic": scene(
                    step,
                    subassemblies=[{"id": "loop_sub", "title": "Loop"}],
                    occurrences=[occurrence("loop", sub="loop_sub", parent="loop_sub")],
                ),
                "deep": scene(
                    step,
                    subassemblies=[
                        {"id": f"s{level}", "title": "S"} | ({"parent": f"s{level - 1}"} if level else {})
                        for level in range(257)
                    ],
                    occurrences=[occurrence("cube", pn="CUB-0001", parent="s256")],
                ),
            },
            "cli/run": {"outside": {"command": "probe", "args": []}},
        }

    def run(self, case: str, probe_deadline: float = 0.5) -> Report:
        return run_conformance(
            self.command,
            manifest=load_manifest(SHIPPED),
            inputs=self.inputs,
            timers=FAST_TIMERS,
            probe_deadline=probe_deadline,
            only=[case],
        )


@pytest.fixture
def hung(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HungKit:
    return HungKit(tmp_path, monkeypatch)


@pytest.fixture
def unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HungKit:
    """The same kit, whose FreeCAD raises in ``Part.read``: a regular STEP file it can't read."""
    return HungKit(tmp_path, monkeypatch, part=UNREADABLE_PART)


@pytest.fixture
def racing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HungKit:
    """The same kit, whose FreeCAD saves another file at the destination inside ``Part.read`` (the file whose path
    ``race`` holds), then fails: a save from another program that lands after the hook's check."""
    return HungKit(tmp_path, monkeypatch, part=RACING_PART)


def answer(kit: Kit, session: Session, params: Any) -> Reply:
    """The reply to one call, without the kit's reconcile of ``outDir`` with the artifacts: it counts a file that
    was there before the call, as these tests put one, as an unlisted write of the provider's."""
    request = session.request(METHOD, params)
    with patch.object(Session, "_reconcile"):
        return session.await_call(request, time.monotonic() + kit.timers.hook_seconds(METHOD))


def call_over(
    kit: HungKit, which: str, earlier: bytes | None, *, racing: bool = False
) -> tuple[dict[str, Any], Path]:
    """One ``document-export`` call, in an ``outDir`` that holds ``earlier`` at ``cad/cube.FCStd`` when given: the
    call's structured result, and the destination. With ``racing``, the kit's FreeCAD writes ``OTHER_SAVE`` there
    during the job."""
    run = Kit(
        command=kit.command,
        scratch=(kit.root / "kit").resolve(),
        env=provider_environment([]),
        timers=FAST_TIMERS,
        manifest=load_manifest(SHIPPED),
        inputs=kit.inputs,
    )
    run.scratch.mkdir()
    with run.ready() as (session, _):
        params = run.hook_params(session, METHOD, which)
        destination = Path(params["outDir"]) / "cad" / "cube.FCStd"
        if earlier is not None:
            destination.parent.mkdir()
            destination.write_bytes(earlier)
        if racing:
            destination.parent.mkdir(exist_ok=True)
            kit.race.write_text(str(destination))
        reply = answer(run, session, params)
    return reply.message["result"], destination


def processes_under(program: Path) -> list[int]:
    """The processes whose command line names ``program``."""
    listing = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, check=True).stdout
    return [int(line.split()[0]) for line in listing.splitlines() if str(program) in line]


def statuses(report: Report) -> dict[str, str]:
    return {result.name: result.status for result in report.results}


def test_a_failed_export_over_an_earlier_document_is_unknown_and_keeps_that_document_byte_for_byte(
    unreadable: HungKit,
) -> None:
    """A rerun in a retained ``outDir``: FreeCAD can't read the STEP, and the answer is ``unknown`` while the
    earlier ``.FCStd`` is what it was. The call names the taken destination and starts no job."""
    result, destination = call_over(unreadable, "slow", EARLIER_DOCUMENT)

    assert destination.read_bytes() == EARLIER_DOCUMENT
    assert result["coverage"]["status"] == "unknown"
    assert str(destination) in result["coverage"]["reason"]
    assert "output" not in result
    assert result["artifacts"] == []
    assert not unreadable.note.exists()


def test_a_taken_destination_is_unknown_and_starts_no_job_and_keeps_the_file(hung: HungKit) -> None:
    result, destination = call_over(hung, "slow", EARLIER_DOCUMENT)

    assert result["coverage"]["status"] == "unknown"
    assert "already taken" in result["coverage"]["reason"]
    assert destination.read_bytes() == EARLIER_DOCUMENT
    assert not hung.note.exists()


def test_a_file_that_appears_at_the_destination_during_the_job_is_kept_byte_for_byte(racing: HungKit) -> None:
    """The destination is free at the hook's check, and another save lands there while FreeCAD reads the STEP,
    which fails. The hook removes only its own staged file: the answer is ``unknown`` and that save stays."""
    result, destination = call_over(racing, "slow", None, racing=True)

    assert destination.read_bytes() == OTHER_SAVE
    assert sorted(each.name for each in destination.parent.iterdir()) == ["cube.FCStd"]
    assert result["coverage"]["status"] == "unknown"
    assert "output" not in result
    assert result["artifacts"] == []


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def staged_in(tmp_path: Path, data: bytes) -> Path:
    """A staged file holding ``data`` in a folder of its own, as the hook's staged folder is."""
    (tmp_path / "stage").mkdir()
    staged = tmp_path / "stage" / "cube.FCStd"
    staged.write_bytes(data)
    return staged


def test_a_publish_never_replaces_a_file_or_a_link_at_the_destination(tmp_path: Path) -> None:
    staged, taken, dangling = staged_in(tmp_path, SAVED), tmp_path / "taken", tmp_path / "dangling"
    taken.write_bytes(OTHER_SAVE)
    dangling.symlink_to(tmp_path / "nowhere")

    assert "already taken" in str(publish(staged, taken, sha256_of(SAVED)))
    staged.with_name(document_export.SNAPSHOT).unlink()
    assert "already taken" in str(publish(staged, dangling, sha256_of(SAVED)))
    staged.with_name(document_export.SNAPSHOT).unlink()
    assert taken.read_bytes() == OTHER_SAVE
    assert not (tmp_path / "nowhere").exists()
    assert publish(staged, tmp_path / "free", sha256_of(SAVED)) is None
    assert (tmp_path / "free").read_bytes() == SAVED


def test_a_staged_file_changed_since_the_export_job_saved_it_publishes_nothing(tmp_path: Path) -> None:
    """PR #1237 final review (P0): the hook publishes a snapshot of the staged file only when its bytes are the export
    job's, so a staged file changed since the save leaves the destination free."""
    staged = staged_in(tmp_path, OTHER_SAVE)

    assert "isn't the file the export job saved" in str(publish(staged, tmp_path / "free", sha256_of(SAVED)))
    assert not (tmp_path / "free").exists()


def test_the_readback_refuses_a_staged_file_that_isnt_the_bytes_the_export_job_saved(tmp_path: Path) -> None:
    """PR #1237 final review (P0): the readback job reads a tree only of the bytes whose sha256 the export job
    reported; other bytes are refused before FreeCAD opens anything, so this needs no FreeCAD."""
    staged = staged_in(tmp_path, OTHER_SAVE)

    with pytest.raises(NotSavedError, match="isn't the file the export job saved"):
        read_saved(staged, sha256_of(SAVED))


SAVED = b"PK the document the export job saved"
TREE = {"label": "cube", "objects": []}


class StandInJobs:
    """The two FreeCAD jobs as the hook runs them, without FreeCAD: the export job saves ``SAVED`` at the staged file
    and reports its sha256 (none with ``digest=False``), and the readback job reports ``TREE`` of the staged file's
    bytes and their sha256, and the export job's sha256 that the hook passed it."""

    def __init__(self, *, digest: bool = True) -> None:
        self.digest = digest
        self.saved: list[Any] = []

    def run_job(
        self, _hook: str, script: Path, params: HookParamsBase, _ctx: Context, _environment: Path
    ) -> HookResultBase:
        staged = staged_path(params.input)
        if script == document_export.EXPORT_JOB:
            staged.write_bytes(SAVED)
            output = {"document": str(staged)} | ({"sha256": sha256_of(SAVED)} if self.digest else {})
        else:
            self.saved.append(params.input.get(SAVED_KEY))
            output = TREE | {"sha256": sha256_of(staged.read_bytes())}
        return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)


def exported_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, jobs: StandInJobs
) -> tuple[HookResultBase, Path]:
    """One ``document-export`` call through the hook's own ``exported`` with ``jobs`` for FreeCAD's: its answer and the
    destination."""
    monkeypatch.setattr(document_export, "run_job", jobs.run_job)
    monkeypatch.setattr(document_export, "hook_result", lambda result: result)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    params = HookParamsBase.model_validate(
        {"projectRoot": str(tmp_path), "outDir": str(out_dir), "input": scene(tmp_path / "cube.step")}
    )
    ctx = Context(
        Request(1, out_dir, frozenset({"artifacts"}), threading.Event()), lambda _method, _params: None
    )
    target = document_path(out_dir, "cube")
    stage = document_export.new_stage(target, "cube")
    try:
        return document_export.exported(params, ctx, tmp_path, target, stage / target.name), target
    finally:
        document_export.discard(stage, target.parent, made_folder=True)


def test_the_readback_job_gets_the_sha256_the_export_job_saved_and_the_answer_lists_those_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = StandInJobs()
    answer, target = exported_over(tmp_path, monkeypatch, jobs)

    assert jobs.saved == [sha256_of(SAVED)]
    assert answer.coverage.status is Status.pass_
    assert [each.sha256 for each in answer.artifacts] == [sha256_of(SAVED)]
    assert answer.output == TREE | {"sha256": sha256_of(SAVED)}
    assert target.read_bytes() == SAVED
    assert sorted(each.name for each in target.parent.iterdir()) == ["cube.FCStd"]


def test_an_export_job_that_names_no_sha256_of_its_save_reads_nothing_back_and_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = StandInJobs(digest=False)
    answer, target = exported_over(tmp_path, monkeypatch, jobs)

    assert answer.coverage.status is Status.unknown
    assert "named no sha256" in (answer.coverage.reason or "")
    assert jobs.saved == []
    assert answer.artifacts == []
    assert not target.exists()


@pytest.mark.parametrize("writer", ["saved_in_place_before_the_hosts_hash", "replaced_just_after_samefile"])
def test_a_refusal_after_the_publish_never_unlinks_the_destination_and_another_writers_bytes_stay(
    writer: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1237 final review (P0), M3.7d's rule: a refusal never unlinks the shared destination, a name another
    program may have saved at by then. The hook published the document, and then the host's description of the file
    there names other bytes: another program saved over it in place, or the host read something else while another
    program replaced the file just after a check that the name was still the hook's own link (``samefile``). The answer
    is ``unknown`` with no artifact, and the destination holds that program's save, or the document the hook
    published when no program replaced it."""
    real_artifact, real_samefile = Context.artifact, os.path.samefile
    replaced: list[bool] = []

    def another_program_saves(path: Path) -> None:
        partial = path.with_name("other.partial")
        partial.write_bytes(OTHER_SAVE)
        os.replace(partial, path)
        replaced.append(True)

    def described(ctx: Context, path: Path, media_type: str, role: str) -> Any:
        if writer == "saved_in_place_before_the_hosts_hash":
            Path(path).write_bytes(OTHER_SAVE)  # truncates and writes the one inode: an in-place save
            replaced.append(True)
            return real_artifact(ctx, path, media_type, role)
        return real_artifact(ctx, path, media_type, role).model_copy(update={"sha256": sha256_of(b"else")})

    def checked(first: Any, second: Any) -> bool:
        same = real_samefile(first, second)
        if writer == "replaced_just_after_samefile" and same:
            another_program_saves(Path(second))
        return same

    monkeypatch.setattr(Context, "artifact", described)
    monkeypatch.setattr(os.path, "samefile", checked)
    answer, target = exported_over(tmp_path, monkeypatch, StandInJobs())

    assert answer.coverage.status is Status.unknown
    assert answer.artifacts == []
    assert target.read_bytes() == (OTHER_SAVE if replaced else SAVED)


def test_a_cad_folder_that_isnt_a_folder_is_unknown_and_the_file_there_is_kept(hung: HungKit) -> None:
    run = Kit(
        command=hung.command,
        scratch=(hung.root / "kit").resolve(),
        env=provider_environment([]),
        timers=FAST_TIMERS,
        manifest=load_manifest(SHIPPED),
        inputs=hung.inputs,
    )
    run.scratch.mkdir()
    with run.ready() as (session, _):
        params = run.hook_params(session, METHOD, "slow")
        folder = Path(params["outDir"]) / "cad"
        folder.write_bytes(EARLIER_DOCUMENT)
        result = answer(run, session, params).message["result"]

    assert result["coverage"]["status"] == "unknown"
    assert "not a plain folder" in result["coverage"]["reason"]
    assert folder.read_bytes() == EARLIER_DOCUMENT
    assert not hung.note.exists()


def test_a_failed_export_in_a_fresh_outdir_leaves_nothing_behind(unreadable: HungKit) -> None:
    """The job runs, FreeCAD can't read the STEP, the answer is ``unknown`` with FreeCAD's reason, and ``outDir``
    holds no ``cad`` folder."""
    result, destination = call_over(unreadable, "slow", None)

    assert result["coverage"]["status"] == "unknown"
    assert "couldn't read the STEP of CUB-0001" in result["coverage"]["reason"]
    assert not destination.parent.exists()


@pytest.mark.parametrize("name", ["lamp:rev-b", "lamp rev", "Lamp.v2", "..lamp", "ünï", "a" * 128])
def test_the_input_takes_any_single_segment_basename_as_the_project(name: str) -> None:
    """``store/location`` keeps ``:`` and the like in a project path, so its basename is a valid project name."""
    given = scene(Path("/tmp/cube.step")) | {"project": name}

    assert contract.check("CadAppDocumentExportInput", given) == []


@pytest.mark.parametrize("name", ["", ".", "..", "hw/lamp", "lamp\nrev", "lamp\x7f", "a" * 129])
def test_the_input_refuses_a_project_that_isnt_a_single_path_segment(name: str) -> None:
    given = scene(Path("/tmp/cube.step")) | {"project": name}

    assert contract.check("CadAppDocumentExportInput", given) != []


def test_the_manifest_declares_the_hook_and_its_id_has_the_hook_id_grammar() -> None:
    """The id is ``document-export``: the design plan's ``document.export`` breaks ``HookId`` (C-63)."""
    manifest = load_manifest(SHIPPED)

    assert manifest["kinds"] == ["cli", "cad-app"]
    assert {"kind": "cad-app", "id": "document-export"} in manifest["hooks"]
    assert contract.check("HookDecl", {"kind": "cad-app", "id": "document-export"}) == []
    assert contract.check("HookDecl", {"kind": "cad-app", "id": "document.export"}) != []


def test_the_initialize_reply_lists_the_hook_and_agrees_with_the_manifest(hung: HungKit) -> None:
    report = hung.run("initialize")

    assert statuses(report) == {"initialize": "pass"}
    assert report.results[0].detail == "hooks cad-app/document-export, cli/run; manifest agrees"


def test_an_input_outside_the_hooks_coverage_is_unknown_and_starts_no_job(hung: HungKit) -> None:
    """The ``outside`` input names a STEP that isn't there."""
    report = hung.run("coverage")

    assert statuses(report) == {"coverage": "pass"}
    assert report.results[0].detail == "cad-app/document-export, cli/run"
    assert not hung.note.exists()


@pytest.mark.parametrize(
    ("which", "says"),
    [
        ("dangling", "the occurrence ghost is of the part NOT-0001, which the scene doesn't list"),
        ("cyclic", "the subassemblies loop_sub contain themselves"),
        (
            "deep",
            "the scene nests subassembly instances 257 levels deep, past 256, so no document was written",
        ),
    ],
)
def test_a_scene_that_cant_be_built_is_unknown_naming_why_and_starts_no_job(
    hung: HungKit, which: str, says: str
) -> None:
    result, destination = call_over(hung, which, None)

    assert result["coverage"] == {"status": "unknown", "reason": says}
    assert "output" not in result
    assert not hung.note.exists()
    assert not destination.parent.exists()


def test_the_kits_cancel_case_passes_and_leaves_no_freecad_process(hung: HungKit) -> None:
    """The kit's case passes only when the call is answered within the cancel grace. It cancels at once, so the
    job may not have started: no process started under this test's stand-in is left after it."""
    report = hung.run("cancel")

    assert statuses(report) == {"cancel": "pass"}, report.results[0].detail
    assert processes_under(hung.program) == []


def test_the_time_bound_ends_the_freecadcmd_job(hung: HungKit) -> None:
    """PR-justified: the hook's only guard against a FreeCAD that hangs; about 2.5 s, the kit's 1.5 s deadline and
    the job's grace. The kit's timeout case sends ``$/cancelRequest`` once the call outlives the deadline, by which
    time the job hangs in ``Part.read``, and passes only when the call is answered within the grace."""
    report = hung.run("timeout", probe_deadline=1.5)

    assert statuses(report) == {"timeout": "pass"}, report.results[0].detail
    # On a slow host the deadline can pass before the job reaches Part.read and writes its pid; the call is still
    # answered in time, and no process of the job may be left either way.
    if hung.note.exists():
        assert_gone([int(hung.note.read_text())])
    assert processes_under(hung.program) == []


def test_a_cancel_once_the_job_hangs_in_freecad_ends_the_job(hung: HungKit) -> None:
    """The job surely started: the cancel comes once it hangs in ``Part.read``."""
    kit = Kit(
        command=hung.command,
        scratch=(hung.root / "kit").resolve(),
        env=provider_environment([]),
        timers=FAST_TIMERS,
        manifest=load_manifest(SHIPPED),
        inputs=hung.inputs,
    )
    kit.scratch.mkdir()
    with kit.ready() as (session, _):
        request = session.request(METHOD, kit.hook_params(session, METHOD, "slow"))
        wait_until(hung.note.exists, WAIT, what="the job to hang in Part.read")
        reply = session.cancel_and_wait(request, "a cancelled document export")

    assert reply.code == "request-cancelled"
    assert_gone([int(hung.note.read_text())])


def test_with_no_freecad_found_the_hook_is_unknown_naming_freecad_and_no_job_starts(tmp_path: Path) -> None:
    stand_in = make_stand_in(tmp_path / "freecad")
    home = tmp_path / "home"
    (tmp_path / "bin").mkdir()
    machine = Host(
        system="linux",
        machine="x86_64",
        home=home,
        environ={"PATH": str(tmp_path / "bin"), "HOME": str(home)},
        data_dir=home / "data",
    )
    world = host_over(
        tmp_path / "world", stand_in, manifest=SHIPPED, name="freecad", freecad=FreeCADLocator(machine)
    )
    try:
        outcome = world.lease("freecad").call(METHOD, world.params(world.out_dir())).result(WAIT)
    finally:
        world.host.close()

    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.diagnostic == "external-missing"
    assert "FreeCAD" in (outcome.reason or "")
    assert stand_in.version_reads() == []


def test_a_stand_in_freecad_listed_as_candidate_gives_unknown_and_starts_no_provider(tmp_path: Path) -> None:
    """The stand-in says it is FreeCAD 1.1.4, which the list names a candidate, and the locator finds it by
    ``FREECADCMD``: the lookup counts a candidate as unlisted (spec 015, FR-054), so nothing runs under it."""
    stand_in = make_stand_in(tmp_path / "freecad")
    program = tmp_path / "bin" / "freecadcmd"
    program.parent.mkdir()
    program.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "FreeCAD 1.1.4, Libs: 1.1.4R39000"; exit 0; fi\n'
        f'exec {stand_in.freecadcmd} "$@"\n'
    )
    program.chmod(0o755)
    listed: VersionList = read_versions(CANDIDATE_LIST.encode())
    assert listed.findings == ()
    home = tmp_path / "home"
    machine = Host(
        system="linux",
        machine="x86_64",
        home=home,
        environ={"PATH": str(program.parent), "HOME": str(home), "FREECADCMD": str(program)},
        data_dir=home / "data",
    )
    world = host_over(
        tmp_path / "world",
        stand_in,
        manifest=SHIPPED,
        name="freecad",
        freecad=FreeCADLocator(machine, versions=listed),
    )
    try:
        outcome = world.lease("freecad").call(METHOD, world.params(world.out_dir())).result(WAIT)
    finally:
        world.host.close()

    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.diagnostic == "external-missing"
    assert "candidate" in (outcome.reason or "")
    assert stand_in.version_reads() == []
