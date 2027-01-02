# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release gate credits only evidence that holds: a kept build's checks and outputs, rewritten as a reader
could find them, never earn a requirement measured credit or a payload it hasn't got (design-v8.7 §2 Requirements,
§2 Required outputs, §5 Release, §10; C-09; bead bhn-hdcaj.5, M4.5; PR #1405 r1).

Each case saves and builds a copy of ``tests/fixtures/lamp-fdm`` as ``test_release`` does, then replaces its kept
build with a commit of the same version whose ``checks.json``, receipt or tree differ, the receipt's
``checks_sha256`` naming the new checks, so :func:`~benchhand_core.kernel.attach.attached_build` still reads it
whole. The real :func:`~benchhand_core.release.view.prepare` and :func:`~benchhand_core.release.approve.approve`
then judge it."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.release.view_schema import ReleaseResult, RequirementCredit
from benchhand_contracts.models.store.approval_schema import ReleaseApproval
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from benchhand_core.kernel.attach import build_ref
from benchhand_core.preview.api import answer
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, pause, signal_file
from benchhand_core.project.ulid import new_ulid
from benchhand_core.release import view
from benchhand_core.release.approve import Approved, approve
from benchhand_core.release.pending import pending_ref
from benchhand_core.release.view import Prepared, prepare
from pause_support import wait_until_ready
from project.save_support import World

from release.test_release import _approval, _built, _code, _data, _prepared, _refs

_HEAD = "LMP-0004"
_REQ_101 = (
    '\n[REQ-101]\ntext = "The head weighs at most 50 g"\npriority = "must"\nquantity = "mass"\n'
    'limit = { max = 50, unit = "g" }\nverified_by = [{ check = "mass_target", subject = "LMP-0004" }]\n'
)

type Checks = list[dict[str, Any]]


def _infill_pct(folder: Path, pn: str, pct: int) -> None:
    part = folder / "parts" / pn / "part.toml"
    text = part.read_text()
    assert "[hints.fdm]\n" in text
    part.write_text(text.replace("[hints.fdm]\n", f"[hints.fdm]\ninfill_pct = {pct}\n", 1))


def _req_101(folder: Path) -> None:
    with (folder / "requirements.toml").open("a") as file:
        file.write(_REQ_101)


def _mass(grams: float, status: str = "pass", milestone: str = "build") -> dict[str, Any]:
    found: dict[str, Any] = {
        "milestone": milestone,
        "check": "mass_target",
        "subject": _HEAD,
        "status": status,
        "measured": {"quantity": "mass", "value": grams, "unit": "g"},
        "message": f"{_HEAD} weighs {grams:g} g",
    }
    if status != "pass":
        found["reason"] = "tolerance.missing"
    return found


def _head_mass(*rows: dict[str, Any]) -> Callable[[Checks], Checks]:
    """A checks edit that replaces the head's mass_target results with ``rows``."""

    def edit(checks: Checks) -> Checks:
        kept = [each for each in checks if (each["check"], each["subject"]) != ("mass_target", _HEAD)]
        return [*kept, *rows]

    return edit


def _tree(repo: pygit2.Repository, files: dict[str, tuple[pygit2.Oid, int]]) -> pygit2.Oid:
    """A tree of ``files``, each path with its blob and file mode, folders made as their paths need."""
    here: dict[str, tuple[pygit2.Oid, int]] = {}
    below: dict[str, dict[str, tuple[pygit2.Oid, int]]] = {}
    for path, entry in files.items():
        head, _, rest = path.partition("/")
        if rest:
            below.setdefault(head, {})[rest] = entry
        else:
            here[head] = entry
    builder = repo.TreeBuilder()
    for name, (oid, mode) in here.items():
        builder.insert(name, oid, mode)
    for name, inner in below.items():
        builder.insert(name, _tree(repo, inner), pygit2.enums.FileMode.TREE)
    return builder.write()


def _files(repo: pygit2.Repository, tree: pygit2.Tree, prefix: str = "") -> dict[str, tuple[pygit2.Oid, int]]:
    found: dict[str, tuple[pygit2.Oid, int]] = {}
    for entry in tree:
        child = repo.get(entry.id)
        if isinstance(child, pygit2.Tree):
            found.update(_files(repo, child, f"{prefix}{entry.name}/"))
        else:
            found[f"{prefix}{entry.name}"] = (entry.id, entry.filemode)
    return found


def _rebuild(
    project: World,
    version: str,
    *,
    checks: Callable[[Checks], Checks] | None = None,
    drop: str | None = None,
    message: str | None = None,
) -> pygit2.Oid:
    """Move the version's build ref to a new commit of the same version: its checks edited by ``checks``, the output
    at role ``drop`` gone from its tree, its receipt and its ``outputs_present``, and the receipt's checks_sha256
    naming the new checks."""
    opened = project.open()
    repo = pygit2.Repository(str(project.root))
    name = build_ref(opened.project_id, _prepared(project, version).pinned.commit)
    build = repo[repo.references[name].target].peel(pygit2.Commit)
    document = json.loads(_data(build.tree, "checks.json"))
    receipt = json.loads(_data(build.tree, "receipt.json"))
    if checks is not None:
        document["checks"] = checks(document["checks"])
    files = _files(repo, build.tree)
    if drop is not None:
        del files[drop]
        receipt["outputs"] = [each for each in receipt["outputs"] if each["role"] != drop]
        for each in document["checks"]:
            if each["check"] == "outputs_present":
                outputs = each["report"]["outputs"]
                each["report"]["outputs"] = [one for one in outputs if one["role"] != drop]
    checks_bytes = json.dumps(document).encode()
    receipt["checks_sha256"] = hashlib.sha256(checks_bytes).hexdigest()
    blob = pygit2.enums.FileMode.BLOB
    files["checks.json"] = (repo.create_blob(checks_bytes), blob)
    files["receipt.json"] = (repo.create_blob(json.dumps(receipt).encode()), blob)
    commit = repo.create_commit(
        None, build.author, build.committer, message or build.message, _tree(repo, files), build.parent_ids
    )
    repo.references[name].set_target(commit)
    return commit


def _result(prepared: Prepared, check: str, subject: str) -> ReleaseResult:
    return next(each for each in prepared.view.checks if (each.check.value, each.subject) == (check, subject))


def _pairs(found: list[Any]) -> set[tuple[str, str]]:
    return {(pair.check, pair.subject) for pair in found}


def test_an_upper_bound_above_a_maximum_is_unknown_never_a_failed_requirement(tmp_path: Path) -> None:
    """The review's P2 (PR #1817 r1): the head prints below 100 % infill, so its nominal 60 g is only an upper bound;
    the print may weigh under 50 g, so REQ-101 is unknown with ``requirement.bound_one_sided`` and waivable, never a
    fail from the same inconclusive number."""
    project, version = _built(tmp_path, _req_101)
    _rebuild(project, version, checks=_head_mass(_mass(60, "unknown")))
    prepared = _prepared(project, version)

    found = _result(prepared, "requirements_met", "REQ-101")
    assert (found.status.value, found.reason) == ("unknown", "requirement.bound_one_sided")
    assert found.credit is not RequirementCredit.measured
    assert ("requirements_met", "REQ-101") in _pairs(prepared.view.waivable)
    assert ("requirements_met", "REQ-101") not in _pairs(prepared.view.failed)


def _req_min(minimum: float, maximum: float | None = None) -> Callable[[Path], None]:
    bound = f"min = {minimum:g}" + ("" if maximum is None else f", max = {maximum:g}")

    def edit(folder: Path) -> None:
        with (folder / "requirements.toml").open("a") as file:
            file.write(_REQ_101.replace("max = 50", bound).replace("at most 50 g", "heavy enough"))

    return edit


@pytest.mark.parametrize(
    ("limit", "grams", "expected"),
    [
        pytest.param((50, None), 45, ("fail", "requirement.not_met"), id="a bound below the minimum fails"),
        pytest.param(
            (10, 70),
            45,
            ("unknown", "requirement.bound_one_sided"),
            id="a band failure inside the requirement",
        ),
    ],
)
def test_an_upper_bound_is_judged_by_the_requirement_s_limit_not_the_part_s_band(
    tmp_path: Path, limit: tuple[float, float | None], grams: float, expected: tuple[str, str]
) -> None:
    """The head's 45 g upper bound fails its own 54-66 g band (``mass_target`` is ``fail``). Under a requirement of at
    least 50 g the print, lighter still, fails it; under one of 10 to 70 g the band failure decides nothing, and an
    upper bound can't show the minimum is met."""
    project, version = _built(tmp_path, _req_min(*limit))
    _rebuild(project, version, checks=_head_mass(_mass(grams, "fail")))
    prepared = _prepared(project, version)

    found = _result(prepared, "requirements_met", "REQ-101")
    assert (found.status.value, found.reason) == expected


_SHADE = "LMP-0001"
_BOUNDED = {"quantity": "displacement", "comparison": "at_most", "value": 5, "unit": "mm"}


def _infill(folder: Path) -> None:
    """The head prints at 20 % infill and the shade solid."""
    _infill_pct(folder, _HEAD, 20)
    _infill_pct(folder, _SHADE, 100)


def _stiffness(subject: str, *, bounded: bool) -> dict[str, Any]:
    found: dict[str, Any] = {
        "milestone": "build",
        "check": "fea.stiffness",
        "subject": subject,
        "status": "pass",
        "message": f"{subject}: stiffness passed",
    }
    if bounded:
        found["limit"] = _BOUNDED
        found["measured"] = {"quantity": "displacement", "value": 1.5, "unit": "mm"}
    return found


def _legacy(checks: Checks) -> Checks:
    """The rows a build before PR #1817 published: an unbounded stiffness pass and a 58.2 g pass on the 20 %-infill
    head's 54-66 g band, beside a bounded stiffness pass and the solid shade's mass pass."""
    dropped = {("mass_target", _HEAD), ("mass_target", _SHADE)}
    kept = [each for each in checks if (each["check"], each["subject"]) not in dropped]
    band = {"quantity": "mass", "comparison": "within", "lower": 54, "upper": 66, "unit": "g"}
    shade = {**_mass(313), "subject": _SHADE, "message": f"{_SHADE} weighs 313 g"}
    return [
        *kept,
        {**_mass(58.2), "limit": band},
        shade,
        _stiffness(f"{_HEAD}/drop", bounded=False),
        _stiffness(f"{_SHADE}/drop", bounded=True),
    ]


def _reasons(found: list[Any]) -> dict[tuple[str, str], tuple[str, list[str]]]:
    return {
        (pair.check, pair.subject): (getattr(pair.status, "value", pair.status), list(pair.reasons))
        for pair in found
    }


def test_an_older_build_s_unbounded_passes_need_a_waiver_in_the_release_and_the_saved_preview(
    tmp_path: Path,
) -> None:
    """The review's P1 (PR #1817 r1): ``release.prepare`` reads the kept build through the same credit policy as the
    saved preview. An older build's stiffness pass with no limit and its mass pass on a 20 %-infill part's nominal
    mass are waivable, with ``limit.missing`` and ``mass.upper_bound``; the bounded stiffness pass and the solid
    part's mass pass still pass. The kept build's bytes stay as they were."""
    project, version = _built(tmp_path, _infill)
    commit = _rebuild(project, version, checks=_legacy)
    prepared = _prepared(project, version)

    waivable = _reasons(prepared.view.waivable)
    assert waivable[("fea.stiffness", f"{_HEAD}/drop")] == ("unknown", ["limit.missing"])
    assert waivable[("mass_target", _HEAD)] == ("unknown", ["mass.upper_bound"])
    passing = {("fea.stiffness", f"{_SHADE}/drop"), ("mass_target", _SHADE)}
    assert not passing & _pairs([*prepared.view.waivable, *prepared.view.failed])

    reply = answer(KeptBuilds(project.open()), f"/api/checks/{version}", "")
    assert reply.status == 200, reply.body[:300]
    served = {(row["check"], row["subject"]): row for row in json.loads(reply.body)["checks"]["checks"]}
    assert (
        served[("fea.stiffness", f"{_HEAD}/drop")]["status"],
        served[("fea.stiffness", f"{_HEAD}/drop")]["reason"],
    ) == ("unknown", "limit.missing")
    assert (served[("mass_target", _HEAD)]["status"], served[("mass_target", _HEAD)]["reason"]) == (
        "unknown",
        "mass.upper_bound",
    )
    assert {served[pair]["status"] for pair in passing} == {"pass"}

    repo = pygit2.Repository(str(project.root))
    stored = json.loads(_data(repo[commit].peel(pygit2.Commit).tree, "checks.json"))["checks"]
    assert {(row["check"], row["subject"]): row["status"] for row in stored}[("mass_target", _HEAD)] == "pass"


@pytest.mark.parametrize(
    ("rows", "counted"),
    [
        pytest.param(
            (_mass(45, milestone="save"),), "missing", id="a save-milestone pass in place of the build row"
        ),
        pytest.param(
            (_mass(45), _mass(45, "unknown")), "unknown", id="a build pass followed by a build unknown"
        ),
    ],
)
def test_a_wrong_milestone_or_a_contradicted_pass_earns_no_measured_credit(
    tmp_path: Path, rows: tuple[dict[str, Any], ...], counted: str
) -> None:
    project, version = _built(tmp_path, _req_101)
    _rebuild(project, version, checks=_head_mass(*rows))
    prepared = _prepared(project, version)

    found = _result(prepared, "requirements_met", "REQ-101")
    assert (found.status.value, found.reason) == ("unknown", "requirement.pair_unknown")
    assert found.credit is not RequirementCredit.measured
    build = _result(prepared, "build_checks", "project")
    covered = {
        (pair.check, pair.subject): getattr(pair.status, "value", pair.status) for pair in build.covers
    }
    assert covered[("mass_target", _HEAD)] == counted


def _without_requirements_met(folder: Path) -> None:
    """REQ-101, left out of the release list, on a head that prints solid, so its 45 g mass pass stands."""
    _req_101(folder)
    _infill_pct(folder, _HEAD, 100)
    flow = folder / "flow.toml"
    text = flow.read_text()
    listed = '"requirements_met", '
    assert listed in text
    flow.write_text(text.replace(listed, "", 1))


def _served_req_101(project: World, version: str) -> dict[str, Any]:
    """REQ-101's outcome as ``GET /api/requirements?version=<version>`` of ``serve`` gives it."""
    reply = answer(KeptBuilds(project.open()), "/api/requirements", f"version={version}")
    assert reply.status == 200, reply.body[:300]
    rows = {row["id"]: row for row in json.loads(reply.body)["requirements"]}
    return rows["REQ-101"]["outcome"]


def test_a_requirement_the_release_list_leaves_out_is_waived_never_credited_as_measured(
    tmp_path: Path,
) -> None:
    """The release gate and ``serve``'s ``/api/requirements`` count REQ-101 alike, before and after an approval
    that waives it: ``unknown`` with ``check.excluded``, never measured credit (PR #1439 r1, P0)."""
    project, version = _built(tmp_path, _without_requirements_met)
    _rebuild(project, version, checks=_head_mass(_mass(45)))
    prepared = _prepared(project, version)
    served_before = _served_req_101(project, version)

    found = _result(prepared, "requirements_met", "REQ-101")
    assert (found.status.value, found.reason) == ("unknown", "check.excluded")
    assert found.credit is not RequirementCredit.measured
    assert found.measured is not None and found.measured.value == 45
    approved = approve(project.open(), _approval(prepared))
    assert isinstance(approved, Approved), approved
    repo = pygit2.Repository(str(project.root))
    tree = repo[approved.commit].peel(pygit2.Commit).tree
    manifest = ReleaseManifest.model_validate_json(_data(tree, "manifest.json"))
    stored = next(each for each in manifest.release_checks if each.subject == "REQ-101")
    assert stored.reading.value == "waived" and stored.credit is not RequirementCredit.measured
    served_after = _served_req_101(project, version)
    for served in (served_before, served_after):
        assert (served["credit"], served.get("reason")) == ("unknown", "check.excluded")
        assert served["evaluation"]["measured"]["value"] == 45


def test_a_kept_build_whose_receipt_and_checks_both_leave_out_a_print_file_is_release_unplanned_entry(
    tmp_path: Path,
) -> None:
    project, version = _built(tmp_path)
    _rebuild(project, version, drop="print/LMP-0004.3mf")

    found = prepare(project.open(), version)

    assert _code(found) == "release.unplanned_entry"
    assert isinstance(found, Finding) and found.subject == "print/LMP-0004.3mf"


def _long_subject(folder: Path) -> None:
    with (folder / "requirements.toml").open("a") as file:
        file.write(_REQ_101.replace('subject = "LMP-0004"', f'subject = "{"x" * 401}"'))


def test_a_verified_by_subject_past_the_gate_view_s_bound_is_a_finding_not_a_crash(tmp_path: Path) -> None:
    project, version = _built(tmp_path, _long_subject)

    found = prepare(project.open(), version)

    assert _code(found) == "release.record_unreadable"
    assert isinstance(found, Finding) and "subject" in found.message


def test_a_digest_of_the_build_before_its_ref_moved_is_stale(tmp_path: Path) -> None:
    project, version = _built(tmp_path)
    prepared = _prepared(project, version)
    moved = _rebuild(project, version, message="benchhand: build again\n")

    assert str(moved) != prepared.view.build_commit
    found = approve(project.open(), _approval(prepared))

    assert _code(found) == "release.stale"
    assert _refs(project) == {}


def _kill_approve_at(project: World, prepared: Prepared, point: str) -> None:
    """Approve in a forked child that stops at ``point``, and kill it there."""
    pauses = project.root.parent / f"pauses-{new_ulid()}"
    pauses.mkdir()
    opened, approval = project.open(), _approval(prepared)
    pid = os.fork()
    if pid == 0:  # the child: approve, and leave without any of pytest's cleanup
        status = 0
        try:
            os.environ[PAUSE_DIR] = str(pauses)
            os.environ[PAUSE_AT] = point
            with fault_hook(pause):
                approve(opened, approval)
        except BaseException:
            (pauses / "error").write_text(traceback.format_exc())
            status = 1
        finally:
            os._exit(status)
    ready = signal_file(pauses, point, "ready")
    error = pauses / "error"
    wait_until_ready(
        ready,
        lambda: bool(os.waitpid(pid, os.WNOHANG)[0]),
        lambda: f"the child left before {point}: {error.read_text() if error.exists() else ''}",
    )
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    shutil.rmtree(pauses)


def test_an_approval_killed_after_its_ref_before_b2_reopens_as_release_interrupted_with_both_records(
    tmp_path: Path,
) -> None:
    project, version = _built(tmp_path)
    prepared = _prepared(project, version)

    _kill_approve_at(project, prepared, "ref.created")

    opened = project.open()
    name = pending_ref(opened.project_id, version)
    refs = _refs(project)
    assert list(refs) == [name]
    interrupted = [each for each in opened.findings if each.code == "release.interrupted"]
    assert len(interrupted) == 1 and f"release.compose({version})" in interrupted[0].message
    repo = pygit2.Repository(str(project.root))
    commit = repo[repo.references[name].target].peel(pygit2.Commit)
    stored = ReleaseApproval.model_validate_json(_data(commit.tree, "approval.json"))
    manifest = ReleaseManifest.model_validate_json(_data(commit.tree, "manifest.json"))
    assert stored.view_sha256 == manifest.view_sha256 == prepared.view_sha256
    assert _refs(project) == refs


def test_a_save_check_result_that_breaks_the_published_contract_is_release_record_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-iicsz: the reader holds each result of the version's ``checks.json`` to the ``process/check-result``
    schema, which the generated model lets a ``limit`` with no ``measured`` value through. Neither the save nor its
    pending record writes such a result now, so the blob the reader gets has one added, as an older save left it."""
    project, version = _built(tmp_path)
    real = view._blob
    broken = {
        "milestone": "save",
        "check": "mass_target",
        "subject": _HEAD,
        "status": "pass",
        "message": "the mass is within its band",
        "limit": {"quantity": "mass", "comparison": "within", "lower": 9.0, "upper": 11.0, "unit": "g"},
    }

    def blob(repo: pygit2.Repository, tree: pygit2.Tree, path: str, what: str, version: str) -> bytes:
        data = real(repo, tree, path, what, version)
        return json.dumps([*json.loads(data), broken]).encode() if what == "save checks" else data

    monkeypatch.setattr(view, "_blob", blob)

    found = prepare(project.open(), version)

    assert _code(found) == "release.record_unreadable"
    assert isinstance(found, Finding)
    assert found.message == f"{version}: its save checks can't be read as check results"


def test_a_save_blob_wrapped_in_a_build_document_is_release_record_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-iicsz: only a build's ``checks.json`` is a ``store/checks`` document (``attached_build`` validated
    it). A save's is a bare array, so a document there, with one passing row, must not earn ``save_checks: pass``."""
    project, version = _built(tmp_path)
    real = view._blob
    wrapped = {
        "checks": [
            {
                "milestone": "save",
                "check": "schema",
                "subject": "project",
                "status": "pass",
                "message": "valid",
            }
        ]
    }

    def blob(repo: pygit2.Repository, tree: pygit2.Tree, path: str, what: str, version: str) -> bytes:
        data = real(repo, tree, path, what, version)
        return json.dumps(wrapped).encode() if what == "save checks" else data

    monkeypatch.setattr(view, "_blob", blob)

    found = prepare(project.open(), version)

    assert _code(found) == "release.record_unreadable"
    assert isinstance(found, Finding)
    assert found.message == f"{version}: its save checks can't be read as check results"
