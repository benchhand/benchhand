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

import contextlib
import hashlib
import json
import os
import shutil
import signal
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.build_failed_schema import BuildFailedLog
from benchhand_contracts.models.store.large_pointer_schema import LargePointer
from benchhand_core.kernel import attach as attaching
from benchhand_core.kernel.attach import (
    ATTACH_KEPT,
    ATTACHED,
    EVIDENCE_MISSING,
    FAILED,
    FAILED_LOG,
    KEPT,
    LARGE_OCCUPIED,
    OUTPUT_CHANGED,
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
from benchhand_core.release.view import Prepared, prepare
from git_support import git
from pause_support import wait_until_ready
from project.save_support import World, saved, world

from kernel.test_build_document import BOX, DOCUMENT, IDENTITY, ROLE, FakeFreeCAD, document_check, sha256
from kernel.test_build_lock import LAUNCHED, Launching, launched
from kernel.test_build_reuse import Accessor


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


def _files(project: World, commit: pygit2.Oid) -> dict[str, bytes]:
    """Every file of the commit's tree, by path."""
    repo = pygit2.Repository(str(project.root))
    found = repo.get(commit)
    assert isinstance(found, pygit2.Commit)
    files: dict[str, bytes] = {}
    pending: list[tuple[str, pygit2.Tree]] = [("", found.tree)]
    while pending:
        prefix, tree = pending.pop()
        for entry in tree:
            child = repo.get(entry.id)
            if isinstance(child, pygit2.Tree):
                pending.append((f"{prefix}{entry.name}/", child))
            else:
                assert isinstance(child, pygit2.Blob)
                files[f"{prefix}{entry.name}"] = child.data
    return files


def _forged(project: World, files: dict[str, bytes], parent: pygit2.Oid) -> pygit2.Oid:
    """A commit with parent ``parent`` holding ``files``, as a hand-made build ref might name."""
    repo = pygit2.Repository(str(project.root))
    index = pygit2.Index()
    for path, data in files.items():
        index.add(pygit2.IndexEntry(path, repo.create_blob(data), pygit2.enums.FileMode.BLOB))
    signature = pygit2.Signature("someone", "someone@localhost")
    return repo.create_commit(
        None, signature, signature, "a hand-made build\n", index.write_tree(repo), [parent]
    )


def _job_files(done: BuildDone) -> dict[str, bytes]:
    """The job's receipt, its checks and every output its receipt lists, as the job directory holds them."""
    folder = done.job.folder
    receipt = json.loads((folder / "receipt.json").read_bytes())
    files = {name: (folder / name).read_bytes() for name in ("receipt.json", "checks.json")}
    return files | {row["role"]: (folder / row["role"]).read_bytes() for row in receipt["outputs"]}


def _large(project: World) -> Path:
    return project_store_dir(_store(project), project.open().project_id) / "large"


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


def test_a_kept_attempt_leaves_the_release_view_on_the_first_build_s_checks(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The design-freeze guide reads the build evidence of a `kept` attempt from `release.prepare`, not from the
    attempt (PR #1689 review r1): the second build reads a print back as unknown and is discarded, and the release
    view, still of the first build, holds that pair as the first build's pass, with no waiver to ask for."""
    project, version, _ = lamp
    first = _attached(project, _build(project, version))
    readback = [
        each
        for each in json.loads(_tree_bytes(project, first.commit, "checks.json"))["checks"]
        if each["check"] == "fdm.print_readback"
    ]
    pn = readback[0]["subject"]
    assert readback[0]["status"] == "pass"
    unknown = {"pn": pn, "status": "unknown", "failures": [], "reason": "readback.oracle_missing"}
    evict(
        PartCache.of(_store(project), project.open().project_id), keep=0
    )  # so the second build exports again

    done = _build(project, version, Launching(readback={pn: unknown}))
    second = _attached(project, done)

    attempt = {(each.check, each.subject): each.status.value for each in done.checks}
    assert attempt[("fdm.print_readback", pn)] == "unknown"
    assert second.outcome == KEPT
    prepared = prepare(project.open(), version)
    assert isinstance(prepared, Prepared), prepared
    assert prepared.view.build_commit == str(first.commit)
    pair = ("fdm.print_readback", pn)
    covered = {(each.check, each.subject) for result in prepared.view.checks for each in result.covers}
    unsettled = {(each.check, each.subject) for each in [*prepared.view.waivable, *prepared.view.failed]}
    assert pair not in covered | unsettled, "the view read the discarded attempt's unknown readback"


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

    # PR #1381 review r1 (P2): a symbolic ref, here to V2's whole build, is wrong_version too, never an assertion.
    repo.references.delete(name)
    repo.references.create(name, other.ref)
    outcome = attach(project.open(), _build(project, first))

    assert isinstance(outcome, Finding) and outcome.code == WRONG_VERSION, outcome
    assert repo.references[name].target == other.ref


@pytest.mark.parametrize(
    "case", ["an unlocked build's records and outputs", "a whole build and one more file"]
)
def test_a_build_ref_naming_a_commit_that_isn_t_a_whole_build_of_its_version_is_wrong_version_and_left_as_it_is(
    lamp: tuple[World, str, pygit2.Oid], case: str
) -> None:
    """PR #1381 review r1 (P0): ``builds/<V>`` names a commit with parent V that holds the receipt, the checks and
    every output its receipt lists. Of an unlocked build, whose receipt leaves out ``env/lock.txt`` and whose
    ``outputs_present`` fails, or with a file its receipt doesn't list, it isn't a whole build of V: a whole build
    retried is ``build.wrong_version`` and the ref keeps what it names."""
    project, version, commit = lamp
    if case == "an unlocked build's records and outputs":
        files = _job_files(_build(project, version, Launching(environments={})))
        assert "env/lock.txt" not in files
    else:
        files = _job_files(_build(project, version)) | {"notes.txt": b"not the build's\n"}
    forged = _forged(project, files, commit)
    name = build_ref(project.open().project_id, commit)
    pygit2.Repository(str(project.root)).references.create(name, forged)

    outcome = attach(project.open(), _build(project, version))

    assert isinstance(outcome, Finding) and outcome.code == WRONG_VERSION, outcome
    assert _project_refs(project) == {name: str(forged)}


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


def test_a_build_whose_release_list_leaves_outputs_present_out_is_failed_naming_the_entry_to_add(
    tmp_path: Path,
) -> None:
    """Bead bhn-uapln: with outputs_present left out of [release], its result is ``check.excluded``, so nothing
    shows the build is whole and attach records it as failed. The log's finding is ``check.excluded`` on
    flow.toml and names the entry to add, not an ``output.missing`` that names no output."""
    project = world(tmp_path, lamp=True)
    flow_file = project.folder / "flow.toml"
    flow_file.write_text(flow_file.read_text().replace('"outputs_present", ', ""))
    version = saved(project.save("the lamp, outputs_present left out"))

    failed = _attached(project, _build(project, version.version))

    assert failed.outcome == FAILED
    found = [(each.code, each.path) for each in _log(project, failed.commit).findings]
    assert found == [("check.excluded", "flow.toml")]
    message = _log(project, failed.commit).findings[0].message
    assert '"outputs_present"' in message and "[release]" in message


def test_a_placed_bought_part_with_no_geometry_leaves_the_assembly_incomplete_and_no_kept_build(
    tmp_path: Path,
) -> None:
    """A bought part the assembly places and whose part.toml names neither a model nor a STEP file is left out of
    the part plan, so the assembly refuses its occurrence with ``build.assembly_incomplete`` and the version gets no
    ``builds/`` ref. With its model back, the next version's build attaches."""
    project = world(tmp_path, lamp=True)
    part = project.folder / "parts" / "LMP-0008" / "part.toml"
    whole = part.read_text(encoding="utf-8")
    part.write_text(whole.replace('model = "model.py"\n', ""), encoding="utf-8")
    bare = saved(project.save("the bushing named, with no geometry"))

    done = _build(project, bare.version)
    failed = _attached(project, done)

    assert "build.assembly_incomplete" in [each.code for each in done.errors]
    assert (done.assembly, failed.outcome) == ("not_run", FAILED)
    assert _project_refs(project) == {failed.ref: str(failed.commit)}

    part.write_text(whole, encoding="utf-8")
    modelled = saved(project.save("the bushing modelled again"))
    attached = _attached(project, _build(project, modelled.version))

    assert attached.outcome == ATTACHED
    _whole(project, modelled.version_commit)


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


def test_a_receipt_replaced_after_the_credit_check_is_never_the_one_attached(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1381 review r1 (P0): after the credit check read the receipt and before the locked copy, the receipt is
    replaced by one with the same ids and checks that lists no ``report/report.pdf``, and the PDF is removed. The
    locked copy isn't the receipt that was checked, so the build is recorded as failed with
    ``build.output_changed``, and no ``builds/<V>`` is written."""
    project, version, commit = lamp
    done = _build(project, version)
    folder = done.job.folder
    receipt = json.loads((folder / "receipt.json").read_bytes())
    receipt["outputs"] = [row for row in receipt["outputs"] if row["role"] != "report/report.pdf"]
    hold = attaching.hold_store_lock

    @contextlib.contextmanager
    def swapped(*args: object, **kwargs: object) -> Iterator[None]:
        (folder / "receipt.json").unlink()
        (folder / "receipt.json").write_text(json.dumps(receipt))
        (folder / "report" / "report.pdf").unlink()
        with hold(*args, **kwargs):  # type: ignore[arg-type]
            yield

    monkeypatch.setattr(attaching, "hold_store_lock", swapped)

    failed = _attached(project, done)

    assert failed.outcome == FAILED
    assert OUTPUT_CHANGED in {each.code for each in _log(project, failed.commit).findings}
    assert build_ref(project.open().project_id, commit) not in _project_refs(project)


def test_a_receipt_that_dropped_the_lock_with_its_row_before_the_credit_check_is_never_attached(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1381 delta review (P0): ``env/lock.txt`` and its receipt row are removed after the build and before its
    credit check, so every output the receipt lists is still its bytes. The checks still find the lock, which the
    build planned, and the receipt no longer lists it: the build isn't whole, it is recorded as failed with
    ``build.evidence_missing``, and no ``builds/<V>`` is written."""
    project, version, commit = lamp
    done = _build(project, version)
    assert "env/lock.txt" in done.planned
    folder = done.job.folder
    receipt = json.loads((folder / "receipt.json").read_bytes())
    receipt["outputs"] = [row for row in receipt["outputs"] if row["role"] != "env/lock.txt"]
    (folder / "receipt.json").unlink()
    (folder / "receipt.json").write_text(json.dumps(receipt))
    (folder / "env" / "lock.txt").unlink()

    failed = _attached(project, done)

    assert failed.outcome == FAILED
    assert EVIDENCE_MISSING in {each.code for each in _log(project, failed.commit).findings}
    assert build_ref(project.open().project_id, commit) not in _project_refs(project)


def test_a_build_ref_whose_outputs_present_passes_over_no_outputs_isn_t_a_whole_build_and_is_left_as_it_is(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1381 delta review (P0): ``builds/<V>`` names a commit of an unlocked build's receipt and the outputs it
    lists, whose checks hold a schema-valid ``outputs_present`` that passes and found no output, and whose receipt
    names those checks. It holds no ``env/lock.txt``, which every build plans, so a whole build retried is
    ``build.wrong_version``, and the ref keeps what it names."""
    project, version, commit = lamp
    whole = json.loads((_build(project, version).job.folder / "checks.json").read_bytes())
    (passing,) = [each for each in whole["checks"] if each["check"] == "outputs_present"]
    passing["report"] = {"outputs": []}
    files = _job_files(_build(project, version, Launching(environments={})))
    assert "env/lock.txt" not in files
    checks = json.loads(files["checks.json"])
    checks["checks"] = [passing if each["check"] == "outputs_present" else each for each in checks["checks"]]
    files["checks.json"] = json.dumps(checks).encode()
    receipt = json.loads(files["receipt.json"])
    receipt["checks_sha256"] = hashlib.sha256(files["checks.json"]).hexdigest()
    files["receipt.json"] = json.dumps(receipt).encode()
    forged = _forged(project, files, commit)
    name = build_ref(project.open().project_id, commit)
    pygit2.Repository(str(project.root)).references.create(name, forged)

    outcome = attach(project.open(), _build(project, version))

    assert isinstance(outcome, Finding) and outcome.code == WRONG_VERSION, outcome
    assert "env/lock.txt" in outcome.message
    assert _project_refs(project) == {name: str(forged)}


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


def test_a_retry_never_fills_in_a_large_file_missing_from_the_attached_build(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1381 review r1 (P0): a large file of the attached build is removed, and a whole build with the same bytes
    is retried. The build at the ref is judged before anything is installed: it isn't whole, so the retry is
    ``build.wrong_version``, the ref keeps what it names and the file stays missing."""
    project, version, commit = lamp
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    first = _attached(project, _build(project, version))
    sha256 = next(row["sha256"] for row in _whole(project, commit).receipt["outputs"] if row["size"] >= 4096)
    (_large(project) / sha256).unlink()

    outcome = attach(project.open(), _build(project, version))

    assert isinstance(outcome, Finding) and outcome.code == WRONG_VERSION, outcome
    assert _project_refs(project) == {first.ref: str(first.commit)}
    assert not (_large(project) / sha256).exists()


def test_a_large_file_slot_holding_other_bytes_is_reported_and_never_overwritten(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1381 review r1 (P2): ``<C>/large/<sha256>`` already holds other bytes. Attach leaves the file as it is,
    answers ``build.large_occupied`` and writes no ref."""
    project, version, _ = lamp
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    done = _build(project, version)
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    sha256 = next(row["sha256"] for row in receipt["outputs"] if row["size"] >= 4096)
    _large(project).mkdir(parents=True, exist_ok=True)
    (_large(project) / sha256).write_bytes(b"other bytes\n")

    outcome = attach(project.open(), done)

    assert isinstance(outcome, Finding) and outcome.code == LARGE_OCCUPIED, outcome
    assert (_large(project) / sha256).read_bytes() == b"other bytes\n"
    assert _project_refs(project) == {}


def test_a_large_pointer_whose_size_is_a_string_isn_t_a_whole_build(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1381 review r1 (P2): a pointer is read strictly, as its schema says, so a quoted ``size`` isn't one."""
    project, version, commit = lamp
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    outcome = _attached(project, _build(project, version))
    role = next(row["role"] for row in _whole(project, commit).receipt["outputs"] if row["size"] >= 4096)
    files = _files(project, outcome.commit)
    pointer = json.loads(files[role])
    files[role] = json.dumps(pointer | {"size": str(pointer["size"])}).encode()
    pygit2.Repository(str(project.root)).references[outcome.ref].set_target(_forged(project, files, commit))

    found = attached_build(_store(project), project.open().project_id, commit)

    assert isinstance(found, Finding) and found.code == WRONG_VERSION, found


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
        error = self.pauses / "error"
        wait_until_ready(
            ready,
            lambda: bool(os.waitpid(self.pid, os.WNOHANG)[0]),
            lambda: f"the child left before {point}: {error.read_text() if error.exists() else ''}",
        )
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


def measured(pn: str, record: dict[str, Any]) -> None:
    """A ``Launching`` record with the measures of its one solid, at ``BOX`` and the identity, as a kernel of
    protocol 2.11.0 writes: what the FreeCAD document's expected tree is made from."""
    record["metrics"]["per_solid"] = [{"bounds_mm": BOX, "pose": IDENTITY}]


def whole_build(
    project: World,
    version: str,
    freecad: FakeFreeCAD | None = None,
    tamper: Callable[[str, dict[str, Any]], None] | None = None,
) -> BuildDone:
    """A build of the lamp with its process plugin and a launch record that holds the ``freecad`` provider, so every
    planned output is present when ``freecad`` credits the document (M4.3's whole build). ``tamper`` changes each
    record after its measures are added."""

    def records(pn: str, record: dict[str, Any]) -> None:
        measured(pn, record)
        if tamper is not None:
            tamper(pn, record)

    kernel = Launching(
        tamper=records, environments={**LAUNCHED, "freecad": launched("f" * 64)}, dispatched=["freecad"]
    )
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(version, new_ulid(), document=freecad or FakeFreeCAD(), processes=processes)
    done = build_version(project.open(), kernel, call, Accessor())
    assert isinstance(done, BuildDone), done
    return done


def test_a_document_removed_after_the_receipt_and_before_attach_is_never_attached_and_a_retry_attaches(
    tmp_path: Path,
) -> None:
    """M4.21, as M4.3 reads its PDF case: the FCStd removed after the build's receipt and before its attach. The job
    directory no longer holds what the receipt lists, so attach records the build under ``build-failed/`` with
    ``build.evidence_missing``, and ``builds/<V>`` stays absent; a retry attaches the document with its digest."""
    project = world(tmp_path, subfolder="lamp-fdm", lamp=True)
    version = saved(project.save("the lamp"))
    done = whole_build(project, version.version)
    assert document_check(done)["status"] == "pass"
    (done.job.folder / ROLE).unlink()

    failed = _attached(project, done)

    assert failed.outcome == FAILED
    assert "build.evidence_missing" in {each.code for each in _log(project, failed.commit).findings}
    refs = _project_refs(project)
    assert failed.ref in refs
    assert build_ref(project.open().project_id, version.version_commit) not in refs
    retried = _attached(project, whole_build(project, version.version))
    assert retried.outcome == ATTACHED
    assert _whole(project, version.version_commit).outputs[ROLE] == sha256(DOCUMENT)
