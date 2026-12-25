# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Attach: a build of every part becomes ``<P>/builds/<V>`` or ``<P>/build-failed/<V>/<ulid>`` (design-v8.7 §5
Attach, §3 Large files, §9 Part cache Binding, §14 M4.3; bead bhn-hdcaj.3).

The builds are the saved lamp-fdm built by the real ``build_version`` on the in-process kernel of
``kernel/test_build_lock.py``, which keeps a launch record so the build writes its environment lock, with the
preflight accessor of ``kernel/test_build_reuse.py``, which keys reuse: such a build is whole, and its
``outputs_present`` passes. Each test then runs the real :func:`~benchhand_core.kernel.attach.attach` and reads the
git refs and the build commit back. The kill tests fork a child that runs one attach with a pause point armed
(:mod:`benchhand_core.project.pause`) and stop it there with ``SIGKILL``, which runs no cleanup."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import time
import traceback
from collections.abc import Callable
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.build_failed_schema import BuildFailedLog
from benchhand_contracts.models.store.large_pointer_schema import LargePointer
from benchhand_core.kernel import attach as attaching
from benchhand_core.kernel.attach import (
    ATTACH_KEPT,
    ATTACHED,
    FAILED,
    FAILED_LOG,
    KEPT,
    WRONG_VERSION,
    Attached,
    AttachedBuild,
    attach,
    attached_build,
    build_ref,
    failed_refs,
)
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.part_cache import PartCache, evict
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, pause, signal_file
from benchhand_core.project.refs import REF_ROOT
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from git_support import git
from project.save_support import World, saved, world

from kernel.test_build_lock import Launching
from kernel.test_build_reuse import Accessor

_WAIT_SECONDS = 30.0
_POLL_SECONDS = 0.01


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path, lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def _build(
    project: World,
    version: str,
    kernel: Launching | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> BuildDone:
    kernel = Launching() if kernel is None else kernel
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(version, new_ulid(), cancelled=cancelled, processes=processes)
    done = build_version(project.open(), kernel, call, Accessor())
    assert isinstance(done, BuildDone), done
    return done


def _attached(project: World, done: BuildDone) -> Attached:
    outcome = attach(project.open(), done)
    assert isinstance(outcome, Attached), outcome
    return outcome


def _store(project: World) -> Store:
    store = find_store(project.folder)
    assert isinstance(store, Store)
    return store


def _whole(project: World, commit: pygit2.Oid) -> AttachedBuild:
    found = attached_build(_store(project), project.open().project_id, commit)
    assert isinstance(found, AttachedBuild), found
    return found


def _project_refs(project: World) -> dict[str, str]:
    """Every ``<P>/builds`` and ``<P>/build-failed`` ref, with the commit it names."""
    prefix = f"{REF_ROOT}{project.open().project_id}/"
    repo = pygit2.Repository(str(project.root))
    return {
        name: str(repo.references[name].target)
        for name in repo.references
        if name.startswith((f"{prefix}builds/", f"{prefix}build-failed/"))
    }


def _tree_bytes(project: World, commit: pygit2.Oid, path: str) -> bytes:
    repo = pygit2.Repository(str(project.root))
    found = repo.get(commit)
    assert isinstance(found, pygit2.Commit)
    blob = repo.get(found.tree[path].id)
    assert isinstance(blob, pygit2.Blob)
    return blob.data


def _log(project: World, commit: pygit2.Oid) -> BuildFailedLog:
    return BuildFailedLog.model_validate_json(_tree_bytes(project, commit, FAILED_LOG))


def test_a_whole_build_is_attached_as_the_build_of_its_version_commit_and_leaves_the_queue(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The build commit's only parent is V, its receipt names V, and it holds the receipt's checks and every output
    the receipt lists with its sha256; the next open queues nothing."""
    project, version, commit = lamp
    assert project.open().queued == (version,)

    outcome = _attached(project, _build(project, version))

    name = build_ref(project.open().project_id, commit)
    assert (outcome.outcome, outcome.ref) == (ATTACHED, name)
    assert _project_refs(project) == {name: str(outcome.commit)}
    repo = pygit2.Repository(str(project.root))
    built = repo.get(outcome.commit)
    assert isinstance(built, pygit2.Commit)
    assert built.parent_ids == [commit]
    found = _whole(project, commit)
    assert found.receipt["recipe"]["version_commit"] == str(commit)
    checks = json.loads(_tree_bytes(project, outcome.commit, "checks.json"))["checks"]
    present = next(each for each in checks if each["check"] == "outputs_present")
    assert present["status"] == "pass"
    assert found.outputs == {row["role"]: row["sha256"] for row in found.receipt["outputs"]}
    assert "report/report.pdf" in found.outputs and "env/lock.txt" in found.outputs
    assert project.open().queued == ()


def test_a_second_whole_build_of_the_version_keeps_the_first_and_is_discarded(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp
    first = _attached(project, _build(project, version))

    second = _attached(project, _build(project, version))

    assert (second.outcome, second.ref, second.commit) == (KEPT, first.ref, first.commit)
    assert [each.code for each in second.findings] == [ATTACH_KEPT]
    assert _project_refs(project) == {first.ref: str(first.commit)}


def test_a_build_ref_naming_anything_but_a_whole_build_of_its_version_is_wrong_version_and_left_as_it_is(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """builds/<V1> naming the whole build of another version, V2, or V1's own version commit is
    ``build.wrong_version``: nothing is attached, no failed build is recorded, and the ref keeps what it names."""
    project, first, commit = lamp
    (project.folder / "spec.md").write_text("# Lamp\n\nA second version.\n")
    second = saved(project.save("the second"))
    other = _attached(project, _build(project, second.version))
    repo = pygit2.Repository(str(project.root))
    name = build_ref(project.open().project_id, commit)

    for wrong in (other.commit, commit):
        repo.references.create(name, wrong, force=True)
        outcome = attach(project.open(), _build(project, first))

        assert isinstance(outcome, Finding) and outcome.code == WRONG_VERSION, outcome
        assert _project_refs(project) == {name: str(wrong), other.ref: str(other.commit)}
        found = attached_build(_store(project), project.open().project_id, commit)
        assert isinstance(found, Finding) and found.code == WRONG_VERSION


def test_a_build_missing_a_planned_output_is_recorded_as_failed_and_a_retry_attaches_a_whole_build(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A build whose environment lock is ``output.missing`` gets ``build-failed/<V>/<ulid>``, a commit with parent V
    holding its log, receipt and checks; ``builds/<V>`` stays absent and the version leaves the queue. A whole
    build retried after it attaches, and the failed build's ref stays."""
    project, version, commit = lamp
    unlocked = Launching(environments={})

    failed = _attached(project, _build(project, version, unlocked))

    assert failed.outcome == FAILED
    assert failed_refs(_store(project).repo, project.open().project_id, commit) == [failed.ref]
    assert _project_refs(project) == {failed.ref: str(failed.commit)}
    repo = pygit2.Repository(str(project.root))
    recorded = repo.get(failed.commit)
    assert isinstance(recorded, pygit2.Commit)
    assert recorded.parent_ids == [commit]
    assert len(recorded.tree) == 3
    assert all(name in recorded.tree for name in (FAILED_LOG, "receipt.json", "checks.json"))
    log = _log(project, failed.commit)
    assert (log.version, log.version_commit) == (version, str(commit))
    assert "output.missing" in {each.code for each in log.findings}
    assert project.open().queued == ()

    retried = _attached(project, _build(project, version))

    assert retried.outcome == ATTACHED
    assert _project_refs(project) == {failed.ref: str(failed.commit), retried.ref: str(retried.commit)}
    _whole(project, commit)


def test_a_report_removed_from_the_job_directory_before_attach_is_never_attached(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """``report/report.pdf`` removed after the build's receipt and before its attach: the job directory no longer
    holds the build its receipt lists, so it is recorded as failed with ``build.evidence_missing``, and a retry
    attaches."""
    project, version, commit = lamp
    done = _build(project, version)
    (done.job.folder / "report" / "report.pdf").unlink()

    failed = _attached(project, done)

    assert failed.outcome == FAILED
    assert "build.evidence_missing" in {each.code for each in _log(project, failed.commit).findings}
    assert build_ref(project.open().project_id, commit) not in _project_refs(project)
    assert _attached(project, _build(project, version)).outcome == ATTACHED


def test_a_part_that_failed_is_recorded_as_failed_with_the_part_s_error(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, commit = lamp
    done = _build(project, version, Launching(failing={"LMP-0003"}))
    assert done.failed

    failed = _attached(project, done)

    assert failed.outcome == FAILED
    assert "LMP-0003" in {each.subject for each in _log(project, failed.commit).findings}
    assert build_ref(project.open().project_id, commit) not in _project_refs(project)


def test_a_cancelled_build_writes_no_ref_and_its_version_stays_queued(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A build whose job accepted a cancel is neither attached nor recorded as failed, so the next open queues it."""
    project, version, _ = lamp
    done = _build(project, version, cancelled=lambda: True)

    assert attach(project.open(), done, cancelled=True) is None
    assert _project_refs(project) == {}
    assert project.open().queued == (version,)


def test_a_version_whose_tag_moved_since_its_build_is_wrong_version_and_nothing_is_written(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp
    done = _build(project, version)
    (project.folder / "spec.md").write_text("# Lamp\n\nA second version.\n")
    second = saved(project.save("the second"))
    repo = pygit2.Repository(str(project.root))
    tag = repo.references[f"refs/tags/v{version}"]
    other = repo.references[f"refs/tags/v{second.version}"].target
    tag.set_target(other)

    outcome = attach(project.open(), done)

    assert isinstance(outcome, Finding) and outcome.code == WRONG_VERSION, outcome
    assert _project_refs(project) == {}


def test_an_attached_build_of_reused_parts_stays_whole_after_every_entry_is_evicted_and_git_gc_prunes(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The second build reuses every part from the first's part-cache entries; once it is attached, every entry is
    evicted, every job directory removed and ``git gc --prune=now`` run, and the build commit still holds each
    output its receipt lists, the reused parts' among them, with its sha256, and its checks still pass
    ``outputs_present``."""
    project, version, commit = lamp
    _build(project, version)
    done = _build(project, version)
    assert {row["state"] for row in done.rows} == {"reused"}
    outcome = _attached(project, done)
    store = _store(project)
    project_id = project.open().project_id

    evicted = evict(PartCache.of(store, project_id), keep=0)
    shutil.rmtree(project.folder / ".benchhand" / "tmp")
    git(project.root, "gc", "-q", "--prune=now")

    assert evicted.count > 0
    assert not any((project_store_dir(store, project_id) / "part-cache").glob("*/entry.json"))
    found = _whole(project, commit)
    reused = [row for row in found.receipt["outputs"] if row["producer"].startswith("part-cache/")]
    assert reused and all(found.outputs[row["role"]] == row["sha256"] for row in reused)
    checks = json.loads(_tree_bytes(project, outcome.commit, "checks.json"))["checks"]
    assert next(each for each in checks if each["check"] == "outputs_present")["status"] == "pass"


def test_a_large_output_is_installed_under_the_project_s_large_files_and_its_role_holds_a_pointer(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the large-file threshold lowered, each output at or over it is ``<C>/large/<sha256>`` with its bytes and
    the build tree holds a ``store/large-pointer`` at its role; one removed from ``<C>/large/`` leaves the build not
    whole, and nothing else is deleted."""
    project, version, commit = lamp
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    done = _build(project, version)

    outcome = _attached(project, done)

    store = _store(project)
    large = project_store_dir(store, project.open().project_id) / "large"
    rows = [row for row in _whole(project, commit).receipt["outputs"] if row["size"] >= 4096]
    assert rows
    for row in rows:
        pointer = LargePointer.model_validate_json(_tree_bytes(project, outcome.commit, row["role"]))
        assert (pointer.sha256, pointer.size) == (row["sha256"], row["size"])
        assert hashlib.sha256((large / row["sha256"]).read_bytes()).hexdigest() == row["sha256"]
    small = next(row for row in _whole(project, commit).receipt["outputs"] if row["size"] < 4096)
    assert hashlib.sha256(_tree_bytes(project, outcome.commit, small["role"])).hexdigest() == small["sha256"]

    (large / rows[0]["sha256"]).unlink()

    found = attached_build(store, project.open().project_id, commit)
    assert isinstance(found, Finding) and found.code == WRONG_VERSION
    assert {path.name for path in large.iterdir()} == {row["sha256"] for row in rows[1:]}
    assert _project_refs(project) == {outcome.ref: str(outcome.commit)}


# Kills


class _Child:
    """A forked process that attaches ``done`` with the pause point ``point`` armed, and the fault point of a ref
    create mapped to the pause of the same name."""

    def __init__(self, project: World, done: BuildDone, point: str) -> None:
        self.pauses = project.root.parent / f"pauses-{new_ulid()}"
        self.pauses.mkdir()
        opened = project.open()
        pid = os.fork()
        if pid == 0:  # the child: attach, and leave without any of pytest's cleanup
            status = 0
            try:
                os.environ[PAUSE_DIR] = str(self.pauses)
                os.environ[PAUSE_AT] = point
                with fault_hook(pause):
                    attach(opened, done)
            except BaseException:
                (self.pauses / "error").write_text(traceback.format_exc())
                status = 1
            finally:
                os._exit(status)
        self.pid = pid

    def kill_at(self, point: str) -> None:
        ready = signal_file(self.pauses, point, "ready")
        deadline = time.monotonic() + _WAIT_SECONDS
        while not ready.exists():
            done, _ = os.waitpid(self.pid, os.WNOHANG)
            error = self.pauses / "error"
            assert not done, f"the child left before {point}: {error.read_text() if error.exists() else ''}"
            assert time.monotonic() < deadline, f"the child never reached {point}"
            time.sleep(_POLL_SECONDS)
        os.kill(self.pid, signal.SIGKILL)
        os.waitpid(self.pid, 0)
        shutil.rmtree(self.pauses)


@pytest.mark.parametrize(
    ("point", "ref_left", "retried"),
    [
        pytest.param("attach.written", False, ATTACHED, id="before B1"),
        pytest.param("attach.synced", False, ATTACHED, id="after B1, before the ref"),
        pytest.param("ref.created", True, KEPT, id="after the ref, before B2"),
        pytest.param("attach.done", True, KEPT, id="after B2"),
    ],
)
def test_an_attach_killed_at_each_step_leaves_no_build_or_a_whole_one_and_a_retry_succeeds(
    lamp: tuple[World, str, pygit2.Oid], point: str, ref_left: bool, retried: str
) -> None:
    """A kill before the ref leaves no ref, and the next open queues the version again; a kill once the ref exists
    leaves a whole build, and the next open queues nothing. A retry attaches, or keeps that build, and there is
    exactly one ``builds/<V>``."""
    project, version, commit = lamp
    name = build_ref(project.open().project_id, commit)

    _Child(project, _build(project, version), point).kill_at(point)

    assert (name in _project_refs(project)) is ref_left
    if ref_left:
        _whole(project, commit)
    assert project.open().queued == (() if ref_left else (version,))
    outcome = _attached(project, _build(project, version))
    assert outcome.outcome == retried
    assert list(_project_refs(project)) == [name]
    assert _whole(project, commit).commit == outcome.commit
    assert project.open().queued == ()
