# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's job directory and its part requests (design-v8.7 §§2, 5 Build; M3.1, bead bhn-ni4ib.1): a saved
lamp-fdm version materialised from its commit, the receipt's hashes, and the requests each part's TOML gives.

One lamp version is saved per module, since a save of the lamp takes about a second; each test opens its own job of
it. The request tests read a copy of the fixture as a job's staged source, which is all :func:`part_stages` reads."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import shutil
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_contracts.models.store.job_owner_schema import JobOwnerRecord
from benchhand_contracts.models.store.manifest_schema import VersionInput
from benchhand_core.kernel.part_plan import PartStages, StagedFile, part_stages
from benchhand_core.project import job as job_module
from benchhand_core.project.job import Job, open_job, write_receipt
from benchhand_core.project.named_save import SaveRequest, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.versions import read_manifest
from git_support import LAMP_FDM

from .save_support import H2D_TOML, World, saved, world

BASE = "parts/LMP-0001"
JOBS = ".benchhand/tmp"
FONT = "assets/fonts/base-engraving.ttf"
MACHINE = ".benchhand/version/machines/fdm.json"


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    """The lamp, saved once: its world, the version's name and its commit."""
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


@pytest.fixture(scope="module")
def bracket(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """A one-part project, saved once, for the refusals."""
    found = world(tmp_path_factory.mktemp("bracket"))
    return found, saved(found.save("the bracket")).version


def _job(project: World, version: str) -> Job:
    job = open_job(project.open(), version)
    assert isinstance(job, Job), job
    return job


def _jobs(folder: Path) -> list[Path]:
    """Every job directory below the project folder ``folder``, wherever it is."""
    return sorted(path for path in folder.glob("**/job-*") if path.is_dir())


def _blob(project: World, commit: pygit2.Oid, path: str) -> bytes:
    repo = pygit2.Repository(str(project.root))
    return repo[commit].peel(pygit2.Tree)[path].peel(pygit2.Blob).data


def _source(tmp_path: Path, part: str | None = None, old: str = "", new: str = "") -> Path:
    """A copy of the lamp as a job stages it, with ``old`` replaced by ``new`` in ``part``'s part.toml."""
    source = tmp_path / "source"
    shutil.copytree(LAMP_FDM, source)
    if part is not None:
        path = source / "parts" / part / "part.toml"
        text = path.read_text()
        assert old in text
        path.write_text(text.replace(old, new))
    return source


def _inputs(source: Path) -> dict[str, StagedFile]:
    font = source / FONT
    return {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}


def _request(stages: PartStages, pn: str) -> dict[str, Any]:
    for stage in stages.stages.values():
        for part in stage.parts:
            if part.pn == pn:
                return part.model_dump(mode="json", by_alias=True, exclude_none=True)
    raise AssertionError(f"no request for {pn}: {stages.findings}")


def test_after_the_save_the_working_file_the_font_and_the_live_machine_change_and_the_job_stages_the_saved_bytes(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, commit = lamp
    base = project.folder / BASE / "part.toml"
    base.write_text(base.read_text().replace('engraving = "LP"', 'engraving = "XYZ"'))
    (project.folder / FONT).write_bytes(b"not the saved font")
    (project.library / "machines.toml").write_bytes(
        H2D_TOML.replace(b"nozzle_mm = [0.4]", b"nozzle_mm = [0.6]")
    )

    job = _job(project, version)

    for path in (f"{BASE}/part.toml", FONT, MACHINE):
        assert (job.source / path).read_bytes() == _blob(project, commit, path), path
    assert b'engraving = "LP"' in (job.source / BASE / "part.toml").read_bytes()
    assert (project.folder / FONT).read_bytes() != (job.source / FONT).read_bytes()
    assert b'"nozzle_mm":[0.4]' in (job.source / MACHINE).read_bytes()
    assert (job.version, job.version_commit, job.folder.parent) == (version, commit, project.folder / JOBS)


def test_the_receipt_s_hashes_are_the_version_tree_s(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, commit = lamp
    job = _job(project, version)

    written = write_receipt(job, checks_sha256="0" * 64)
    assert isinstance(written, Path), written
    receipt = json.loads(written.read_bytes())

    tree_sha = hashlib.sha256(_blob(project, commit, FONT)).hexdigest()
    manifest = read_manifest(pygit2.Repository(str(project.root)), commit, ".")
    assert manifest is not None
    assert receipt == {
        "job_id": job.job_id,
        "project_id": manifest.project_id,
        "checks_sha256": "0" * 64,
        "recipe": {"version_commit": str(commit), "inputs": {"font": tree_sha}},
        "expected": [],
        "outputs": [],
        "parts": [],
    }
    assert manifest.inputs["font"].sha256 == tree_sha


def test_the_job_directory_names_its_owner_process(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp
    job = _job(project, version)

    owner = JobOwnerRecord.model_validate_json((job.folder / "owner.json").read_bytes())

    assert (owner.format, owner.pid, job.folder.name) == (
        "benchhand.job-owner/1",
        os.getpid(),
        f"job-{job.job_id}",
    )


def test_the_engraved_base_s_request_holds_its_saved_toml_parameters_and_its_staged_font_alone(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp
    job = _job(project, version)
    inputs = {name: StagedFile(each.path, each.sha256) for name, each in job.inputs.items()}

    stages = part_stages(job.source, inputs, job.folder / "out")
    request = _request(stages, "LMP-0001")

    toml = tomllib.loads((job.source / BASE / "part.toml").read_text())["parameters"]
    font = {"path": str(job.source / FONT), "sha256": job.inputs["font"].sha256}
    assert (request["parameters"], request["inputs"], request["kernel"]) == (
        toml,
        {"font_path": font},
        "cadquery",
    )
    assert request["model"] == str(job.source / BASE / "model.py")
    pinned = stages.stages[KernelName.cadquery].font
    assert pinned is not None
    assert pinned.model_dump(mode="json") == font
    assert "inputs" not in _request(stages, "LMP-0004")


@pytest.mark.parametrize("name", ["v0.1.0", "0.1.0"])
def test_a_version_is_named_by_its_name_or_its_tag(lamp: tuple[World, str, pygit2.Oid], name: str) -> None:
    project, version, commit = lamp
    assert version == "0.1.0"

    assert _job(project, name).version_commit == commit


def test_a_version_the_project_never_saved_is_version_unknown_and_makes_no_job(
    bracket: tuple[World, str],
) -> None:
    project, _ = bracket

    refused = open_job(project.open(), "9.9.9")

    assert not isinstance(refused, Job)
    assert (refused.code, refused.subject) == ("build.version_unknown", "9.9.9")
    assert _jobs(project.folder) == []


def test_a_tmp_folder_that_is_a_link_is_refused_and_nothing_is_written_through_it(
    bracket: tuple[World, str], tmp_path: Path
) -> None:
    project, version = bracket
    link = project.folder / JOBS
    link.parent.mkdir(exist_ok=True)
    if link.is_dir():
        shutil.rmtree(link)
    link.symlink_to(tmp_path)
    try:
        refused = open_job(project.open(), version)
    finally:
        link.unlink()

    assert not isinstance(refused, Job)
    assert refused.code == "build.path_refused"
    assert list(tmp_path.iterdir()) == []


def test_a_part_without_text_size_is_requested_without_it(tmp_path: Path) -> None:
    source = _source(tmp_path, "LMP-0001", "text_size = 8.0\n", "")

    parameters = _request(part_stages(source, _inputs(source), tmp_path / "out"), "LMP-0001")["parameters"]

    assert "text_size" not in parameters
    assert parameters["engraving"] == "LP"


def test_the_shade_s_integer_parameter_is_requested_as_an_integer_and_its_floats_as_floats(
    tmp_path: Path,
) -> None:
    """LMP-0004's ``grip_flutes = 20`` is a TOML integer and its ``knuckle_r = 9.0`` a TOML float; the request keeps
    each type, so the kernel gets ``20``, not ``20.0`` (bead bhn-ni4ib.43)."""
    source = _source(tmp_path)

    parameters = _request(part_stages(source, _inputs(source), tmp_path / "out"), "LMP-0004")["parameters"]

    assert (type(parameters["grip_flutes"]), parameters["grip_flutes"]) == (int, 20)
    assert (type(parameters["knuckle_r"]), parameters["knuckle_r"]) == (float, 9.0)


def test_a_different_manufactured_state_is_requested_with_its_tolerance_and_its_file(tmp_path: Path) -> None:
    declared = (
        'model = "model.py"\nmanufacture = { relationship = "different", state = "flat", reason = "elastic_bending", '
        "volume_rel_tolerance = 0.005 }\n"
    )
    source = _source(tmp_path, "LMP-0004", 'model = "model.py"\n', declared)
    out = tmp_path / "out"

    stages = part_stages(source, _inputs(source), out)

    request = _request(stages, "LMP-0004")
    assert request["manufacture"] == {"state": "flat", "tolerance": {"rel": 0.005}}
    assert request["outputs"]["manufactureStep"] == str(out / "parts" / "LMP-0004" / "manufacture.step")
    assert (out / "parts" / "LMP-0004").is_dir()
    assert "manufacture" not in _request(stages, "LMP-0001")


def test_each_part_is_dispatched_on_its_own_kernel(tmp_path: Path) -> None:
    source = _source(
        tmp_path, "LMP-0008", 'model = "model.py"\n', 'model = "model.py"\nkernel = "build123d"\n'
    )
    model = source / "parts" / "LMP-0008" / "model.py"
    model.write_text(
        model.read_text().replace("import cadquery as cq", "import build123d as cq")
    )  # a model of its kernel (bead bhn-l7ke0)

    stages = part_stages(source, _inputs(source), tmp_path / "out").stages

    assert [part.pn for part in stages[KernelName.build123d].parts] == ["LMP-0008"]
    assert [part.pn for part in stages[KernelName.cadquery].parts] == [
        "LMP-0001",
        "LMP-0003",
        "LMP-0004",
        "LMP-0009",
        "LMP-0010",
    ]
    assert stages[KernelName.build123d].font is None


def test_a_part_on_a_kernel_no_provider_builds_is_refused_alone(tmp_path: Path) -> None:
    source = _source(
        tmp_path, "LMP-0008", 'model = "model.py"\n', 'model = "model.py"\nkernel = "opencascade"\n'
    )

    stages = part_stages(source, _inputs(source), tmp_path / "out")

    assert [(each.code, each.subject) for each in stages.findings] == [("build.kernel_unknown", "LMP-0008")]
    assert "LMP-0008" not in [part.pn for stage in stages.stages.values() for part in stage.parts]


def test_a_binding_to_an_input_the_job_didn_t_stage_is_refused(tmp_path: Path) -> None:
    source = _source(tmp_path)

    stages = part_stages(source, {}, tmp_path / "out")

    assert [(each.code, each.subject) for each in stages.findings] == [("build.input_unbound", "LMP-0001")]


def test_a_part_past_the_protocol_s_bound_of_parameters_is_refused_alone(tmp_path: Path) -> None:
    many = "".join(f"p{index} = 1.0\n" for index in range(1001))
    source = _source(tmp_path, "LMP-0008", "[parameters]\n", f"[parameters]\n{many}")

    stages = part_stages(source, _inputs(source), tmp_path / "out")

    assert [(each.code, each.subject) for each in stages.findings] == [("build.request_invalid", "LMP-0008")]
    assert "the count of parameters has 1007 entries, and at most 1000" in stages.findings[0].message
    assert stages.findings[0].pointer == "/parameters"
    assert "LMP-0001" in [part.pn for stage in stages.stages.values() for part in stage.parts]


def _bracket_with_input(tmp_path: Path, extra: str = "") -> World:
    """A fresh one-part project whose ``[build.inputs]`` names ``lib/profile.dat``, with ``extra`` appended to its
    ``benchhand.toml``, committed."""
    project = world(tmp_path)
    (project.folder / "lib").mkdir()
    (project.folder / PROFILE).write_bytes(b"profile bytes\n")
    settings = project.folder / "benchhand.toml"
    settings.write_text(f'{settings.read_text()}\n[build.inputs]\nprofile = "{PROFILE}"\n{extra}')
    return project


PROFILE = "lib/profile.dat"


def _saved_version(project: World) -> str:
    return saved(project.save("with its input")).version


def test_open_job_refuses_a_replaced_linked_worktree(tmp_path: Path) -> None:
    """A handle outlives ``git worktree move``: with a new worktree B at A's old path, A's handle sees B's folder,
    whose worktree id isn't the handle's, so no job is made in B."""
    project = world(tmp_path)
    linked = tmp_path / "linked"
    project.git("worktree", "add", "-q", "-b", "side", str(linked))
    handle = open_project(linked)
    assert isinstance(handle, Opened)
    version = saved(save_version(handle, SaveRequest("in A", new_ulid(), library=project.library))).version
    project.git("worktree", "move", str(linked), str(tmp_path / "moved"))
    project.git("worktree", "add", "-q", "-b", "other", str(linked))
    assert isinstance(open_project(linked), Opened)

    refused = open_job(handle, version)

    assert not isinstance(refused, Job)
    assert refused.code == "project.stale_open"
    assert _jobs(linked) == []


def test_open_job_refuses_a_worktree_replaced_while_it_waits_for_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The site is checked again under the store lock: a worktree moved and replaced while the job waited for the
    lock makes no job in the replacement."""
    project = world(tmp_path)
    linked = tmp_path / "linked"
    project.git("worktree", "add", "-q", "-b", "side", str(linked))
    handle = open_project(linked)
    assert isinstance(handle, Opened)
    version = saved(save_version(handle, SaveRequest("in A", new_ulid(), library=project.library))).version
    real = job_module.hold_store_lock

    @contextlib.contextmanager
    def replaced_then_held(common_dir: Path, project_id: str) -> Iterator[Path]:
        project.git("worktree", "move", str(linked), str(tmp_path / "moved"))
        project.git("worktree", "add", "-q", "-b", "other", str(linked))
        assert isinstance(open_project(linked), Opened)
        with real(common_dir, project_id) as held:
            yield held

    monkeypatch.setattr(job_module, "hold_store_lock", replaced_then_held)
    refused = open_job(handle, version)

    assert not isinstance(refused, Job)
    assert refused.code == "project.stale_open"
    assert _jobs(linked) == []
    assert _jobs(tmp_path / "moved") == []


def _replace_jobs_folder(project: Path, job: Path) -> Path:
    """Move the folder that holds the job directory ``job`` away, and put an empty folder of the job's name at its
    old path; the replacement."""
    holder = job.parent
    holder.rename(project / "moved-away")
    replacement = holder / job.name
    replacement.mkdir(parents=True)
    return replacement


def test_a_job_s_materialisation_writes_nothing_through_a_folder_replaced_after_it_was_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = world(tmp_path)
    version = saved(project.save("first")).version
    real = job_module._create_job_folder
    replaced: list[Path] = []

    def made_then_replaced(*args: Any) -> Any:
        made = real(*args)
        (job,) = _jobs(project.folder)
        replaced.append(_replace_jobs_folder(project.folder, job))
        return made

    monkeypatch.setattr(job_module, "_create_job_folder", made_then_replaced)
    made = open_job(project.open(), version)

    assert isinstance(made, Job), made
    assert [list(each.iterdir()) for each in replaced] == [[]]
    assert (
        project.folder / "moved-away" / made.folder.name / "source" / "parts" / "P-0001" / "model.py"
    ).is_file()


def test_a_receipt_is_never_written_through_a_folder_replaced_after_the_job_was_made(tmp_path: Path) -> None:
    project = world(tmp_path)
    job = _job(project, saved(project.save("first")).version)
    replacement = _replace_jobs_folder(project.folder, job.folder)

    refused = write_receipt(job, checks_sha256="0" * 64)

    assert not isinstance(refused, Path)
    assert refused.code == "build.path_refused"
    assert list(replacement.iterdir()) == []


def test_a_second_save_never_captures_the_first_jobs_records(tmp_path: Path) -> None:
    """Job state is local state below ``.benchhand/tmp``, which no capture takes, even with a ``[source] extra``
    glob of ``tmp/**``."""
    project = world(tmp_path)
    settings = project.folder / "benchhand.toml"
    settings.write_text(f'{settings.read_text()}\n[source]\nextra = ["tmp/**"]\n')
    first = _job(project, saved(project.save("first")).version)
    assert isinstance(write_receipt(first, checks_sha256="0" * 64), Path)
    (project.folder / "parts" / "P-0001" / "model.py").write_text("# the bracket's model, edited\n")

    second = saved(project.save("second"))

    manifest = read_manifest(pygit2.Repository(str(project.root)), second.version_commit, ".")
    assert manifest is not None
    assert [
        path for path in manifest.source if "job-" in path or path.endswith(("owner.json", "receipt.json"))
    ] == []
    job = _job(project, second.version)
    assert [path.relative_to(job.source) for path in job.source.rglob("job-*")] == []
    untracked = project.git("status", "--porcelain", "--untracked-files=all").splitlines()
    assert [line for line in untracked if "job-" in line] == []


def _fifo_in_place(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the staged ``lib/profile.dat`` by a FIFO just before the job reads its inputs back."""
    real = job_module._staged_inputs

    def replaced(*args: Any) -> Any:
        for staged in project.glob(f"**/job-*/source/{PROFILE}"):
            staged.unlink()
            os.mkfifo(staged)
        return real(*args)

    monkeypatch.setattr(job_module, "_staged_inputs", replaced)


def _unlisted_document(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the manifest list as the input ``profile`` the job's staged copy of its own manifest, a version document
    the job stages but the manifest doesn't list as source, with the true sha256 of the staged bytes."""
    document = ".benchhand/version/manifest.json"
    real = job_module._staged_inputs

    def listed(source: int, manifest: Any) -> Any:
        (staged,) = project.glob(f"**/job-*/source/{document}")
        assert document not in manifest.source
        entry = VersionInput.model_validate(
            {"path": document, "sha256": hashlib.sha256(staged.read_bytes()).hexdigest()}
        )
        return real(source, manifest.model_copy(update={"inputs": {"profile": entry}}))

    monkeypatch.setattr(job_module, "_staged_inputs", listed)


def _with_inputs(monkeypatch: pytest.MonkeyPatch, inputs: dict[str, Any], source: dict[str, str]) -> None:
    """Have the job read a manifest that is schema-valid but lists ``inputs`` and adds ``source``."""
    real = job_module.read_manifest

    def changed(*args: Any) -> Any:
        manifest = real(*args)
        assert manifest is not None
        return manifest.model_copy(
            update={
                "inputs": {name: VersionInput.model_validate(each) for name, each in inputs.items()},
                "source": {**manifest.source, **source},
            }
        )

    monkeypatch.setattr(job_module, "read_manifest", changed)


@pytest.mark.parametrize("case", ["outside", "absent", "unlisted", "fifo", "too_large"])
def test_a_manifest_input_must_name_a_bounded_regular_file_in_the_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """An input's path must be one the manifest lists as the version's source, read back as a regular file within
    the bound; a file outside the job with the stated digest, an absent entry, a version document the job stages with
    its true digest but the manifest doesn't list as source, a FIFO and a file past the bound are each
    ``build.input_mismatch``, and no job is left."""
    project = _bracket_with_input(tmp_path)
    version = _saved_version(project)
    digest = hashlib.sha256((project.folder / PROFILE).read_bytes()).hexdigest()
    if case == "outside":
        sandbox = tmp_path / "sandbox.dat"
        sandbox.write_bytes(b"profile bytes\n")
        _with_inputs(monkeypatch, {"profile": {"path": str(sandbox), "sha256": digest}}, {})
    elif case == "absent":
        missing = "0" * 64
        _with_inputs(
            monkeypatch,
            {"profile": {"path": "lib/absent.dat", "sha256": missing}},
            {"lib/absent.dat": missing},
        )
    elif case == "unlisted":
        _unlisted_document(project.folder, monkeypatch)
    elif case == "fifo":
        _fifo_in_place(project.folder, monkeypatch)
    else:
        monkeypatch.setattr(job_module, "MAX_INPUT_BYTES", 4, raising=False)

    refused = open_job(project.open(), version)

    assert not isinstance(refused, Job)
    assert (refused.code, refused.subject) == ("build.input_mismatch", "profile")
    assert _jobs(project.folder) == []


def _fd_path(fd: int) -> str:
    """The path ``fd`` was opened at: ``/proc/self/fd`` on Linux, ``F_GETPATH`` on macOS; empty when neither tells."""
    getpath = getattr(fcntl, "F_GETPATH", None)
    try:
        if getpath is not None:
            return os.fsdecode(fcntl.fcntl(fd, getpath, bytes(1024)).split(b"\0", 1)[0])
        return os.readlink(f"/proc/self/fd/{fd}")
    except OSError:
        return ""


class _ShortWrites:
    """``os.write`` that writes half of the first write to a file whose name ends in ``name`` (or its temporary
    file), then fails the next with ENOSPC, once."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.calls = 0
        self.real = os.write

    def _target(self, fd: int) -> bool:
        shown = os.path.basename(_fd_path(fd))
        return bool(shown) and (shown == self.name or shown.startswith(f".{self.name}."))

    def __call__(self, fd: int, data: Any) -> int:
        if self.calls >= 2 or not self._target(fd):
            return self.real(fd, data)
        self.calls += 1
        if self.calls == 1:
            return self.real(fd, bytes(data)[: max(1, len(data) // 2)])
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def _whole_or_absent(folder: Path, name: str) -> None:
    for path in folder.glob(f"**/job-*/{name}"):
        json.loads(path.read_bytes())


def test_an_owner_record_is_whole_or_absent_after_a_short_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = world(tmp_path)
    version = saved(project.save("first")).version
    opened = project.open()
    short = _ShortWrites("owner.json")
    monkeypatch.setattr(os, "write", short)

    with pytest.raises(OSError, match="No space"):
        open_job(opened, version)

    monkeypatch.undo()
    assert short.calls == 2
    _whole_or_absent(project.folder, "owner.json")
    assert _jobs(project.folder) == []


def test_a_receipt_is_whole_or_absent_after_a_short_write_and_a_retry_publishes_it_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = world(tmp_path)
    job = _job(project, saved(project.save("first")).version)
    short = _ShortWrites("receipt.json")
    monkeypatch.setattr(os, "write", short)

    with pytest.raises(OSError, match="No space"):
        write_receipt(job, checks_sha256="0" * 64)

    monkeypatch.undo()
    assert short.calls == 2
    assert not (job.folder / "receipt.json").exists()
    written = write_receipt(job, checks_sha256="0" * 64)
    assert isinstance(written, Path), written
    expected = {
        "job_id": job.job_id,
        "project_id": job.project_id,
        "checks_sha256": "0" * 64,
        "recipe": {"version_commit": str(job.version_commit), "inputs": {}},
        "expected": [],
        "outputs": [],
        "parts": [],
    }
    assert json.loads(written.read_bytes()) == expected
    with pytest.raises(FileExistsError):
        write_receipt(job, checks_sha256="0" * 64)
    assert json.loads(written.read_bytes()) == expected


def test_a_part_cannot_consume_another_jobs_bound_input(tmp_path: Path) -> None:
    """The planner binds each part to its own job's staging: a ref of another job's staged font, under the same
    input name, is ``build.input_unbound``, and the part isn't sent."""
    own = _source(tmp_path / "a")
    other = _source(tmp_path / "b")
    (other / FONT).write_bytes(b"another job's font")

    mixed = part_stages(own, _inputs(other), tmp_path / "out-mixed")
    mine = part_stages(own, _inputs(own), tmp_path / "out-own")

    assert [(each.code, each.subject) for each in mixed.findings] == [("build.input_unbound", "LMP-0001")]
    assert "LMP-0001" not in [part.pn for stage in mixed.stages.values() for part in stage.parts]
    assert _request(mine, "LMP-0001")["inputs"]["font_path"]["path"] == str(own / FONT)


def test_a_job_materialises_the_version_s_source_and_documents_alone(tmp_path: Path) -> None:
    """A tracked file the manifest doesn't list as source, such as the README beside the project, isn't staged."""
    project = world(tmp_path)
    job = _job(project, saved(project.save("first")).version)

    assert (project.folder / "README.txt").is_file()
    assert not (job.source / "README.txt").exists()
    assert (job.source / "parts" / "P-0001" / "model.py").is_file()
    assert (job.source / ".benchhand" / "version" / "manifest.json").is_file()


def test_a_version_with_more_inputs_than_a_receipt_holds_is_refused_before_any_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _bracket_with_input(tmp_path)
    version = _saved_version(project)
    digest = hashlib.sha256((project.folder / PROFILE).read_bytes()).hexdigest()
    many = {f"p{index}": {"path": PROFILE, "sha256": digest} for index in range(1001)}
    _with_inputs(monkeypatch, many, {})

    refused = open_job(project.open(), version)

    assert not isinstance(refused, Job)
    assert refused.code == "build.recipe_invalid"
    assert _jobs(project.folder) == []


def test_a_stage_past_the_protocol_s_bounds_refuses_its_parts_alone(tmp_path: Path) -> None:
    source = _source(tmp_path)

    stages = part_stages(source, _inputs(source), tmp_path / "out", workers=65)

    assert stages.stages == {}
    assert {each.code for each in stages.findings} == {"build.request_invalid"}
    assert {each.subject for each in stages.findings} >= {"LMP-0001", "LMP-0008"}


@pytest.fixture(scope="module")
def retiring(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """A one-part project of its own, saved once, whose jobs the retirement tests make."""
    found = world(tmp_path_factory.mktemp("retiring"))
    return found, saved(found.save("the bracket")).version


OURS = b'{"report": "this build\'s"}\n'
THEIRS = b"another writer's report\n"
REPORT = "report/report.json"


def _held(data: bytes) -> tuple[str, int]:
    return hashlib.sha256(data).hexdigest(), len(data)


def test_retire_removes_the_jobs_own_file_and_leaves_another_writers_with_its_inode(
    retiring: tuple[World, str],
) -> None:
    """Bead bhn-tt5n3: a file the job published is retired; another writer's file at the same role, judged after
    the move, not before it, is renamed back with its inode, and no trash name is left."""
    job = _job(*retiring)
    assert job_module.publish_in_job(job, REPORT, OURS) == job.folder / REPORT

    assert job_module.retire_own_in_job(job, REPORT, _held(OURS)) is True
    assert not (job.folder / REPORT).exists()

    (job.folder / REPORT).write_bytes(THEIRS)
    inode = (job.folder / REPORT).stat().st_ino

    assert job_module.retire_own_in_job(job, REPORT, _held(OURS)) is False
    assert (job.folder / REPORT).read_bytes() == THEIRS
    assert (job.folder / REPORT).stat().st_ino == inode
    assert sorted(path.name for path in (job.folder / "report").iterdir()) == ["report.json"]
    assert job_module.retire_own_in_job(job, "report/none.json", _held(OURS)) is False


def test_retire_puts_another_writers_file_back_by_a_link_where_there_is_no_no_replace_rename(
    retiring: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    job = _job(*retiring)
    (job.folder / "report").mkdir(exist_ok=True)
    (job.folder / REPORT).write_bytes(THEIRS)
    inode = (job.folder / REPORT).stat().st_ino
    monkeypatch.setattr(job_module, "rename_new_at", lambda *_: False)

    assert job_module.retire_own_in_job(job, REPORT, _held(OURS)) is False
    assert (job.folder / REPORT).stat().st_ino == inode
    assert sorted(path.name for path in (job.folder / "report").iterdir()) == ["report.json"]


def test_retire_keeps_another_writers_file_under_its_trash_name_when_a_third_took_the_role_meanwhile(
    retiring: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither writer's file is removed or written over: the third keeps the role, the second its bytes."""
    job = _job(*retiring)
    (job.folder / "report").mkdir(exist_ok=True)
    (job.folder / REPORT).write_bytes(THEIRS)
    holds = job_module._holds  # noqa: SLF001

    def third_first(folder: int, name: str, held: tuple[str, int]) -> bool:
        (job.folder / REPORT).write_bytes(b"a third writer's report\n")
        return holds(folder, name, held)

    monkeypatch.setattr(job_module, "_holds", third_first)

    assert job_module.retire_own_in_job(job, REPORT, _held(OURS)) is False
    assert (job.folder / REPORT).read_bytes() == b"a third writer's report\n"
    (kept,) = (job.folder / "report").glob(".report.json.*.retired")
    assert kept.read_bytes() == THEIRS
