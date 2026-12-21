# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The whole storage path on a copy of the lamp-arm record, in-process (spec 003, quickstart scenario 10; bead
bhn-x94n; task-review T7).

One session, in a git repository with a hand-written top-level `.gitignore` (with a `*.step` rule) and a supplier STEP
added under `design/parts/`: the storage setup, three builds by the staged-build writer, three staged check runs, a
seal, a change to the record, verification through the `version.verify` tool, ten seals in all, a clone that is
verified, a collection, and the logs folder deleted. A second session runs the same steps with `state.sqlite`
deleted before each one. Each test reads what one of the sessions left behind. Phase 2 has no kernel provider, so the
builds are written by the writer, not by a kernel."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, VersionPart
from benchhand_core.middleware import Envelope
from benchhand_core.record.validate import validate
from benchhand_core.storage.collection import CollectionResult, collect
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.project_setup import SetupResult, setup
from benchhand_core.storage.seal import SealOutcome, seal
from benchhand_core.storage.staged_results import StagedResult, write_staged_result
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.state import StateDatabase, storage_registry
from record_support import convert
from storage.test_version_verify_tool import call as verify_call

LAMP_ARM_HW = Path(__file__).resolve().parents[4] / "reference" / "examples" / "lamp-arm" / "hw"
_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")

TOP_GITIGNORE = b"# The user's own rules, which benchhand never edits.\n*.step\n*.log\n__pycache__/\n"
SUPPLIER_STEP = "parts/LMP-0010/sources/lampholder-insert.step"
STEP = (
    b"ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('brass heat-set insert M10x1'),'2;1');\nENDSEC;\n"
    b"DATA;\nENDSEC;\nEND-ISO-10303-21;\n"
)
MADE = ("LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004")  # the make parts of lamp-arm, each with an STL
SEALS = 10
LABELS = tuple(f"v{n}" for n in range(1, SEALS + 1))
FINISH = b"finish: Deburr; no sharp edges\n"
CHANGED_FINISH = b"finish: Deburr; break every edge 0.5 mm\n"
STATE = ".benchhand/state.sqlite"


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *_IDENTITY, *args], capture_output=True, check=True)
    return done.stdout.decode()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _files(folder: Path) -> dict[str, bytes]:
    """Every file below `folder` by its path relative to `folder`, with its bytes."""
    if not folder.is_dir():
        return {}
    return {
        path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()
    }


@dataclass(frozen=True)
class Step:
    """One step of a session: whether `state.sqlite` was deleted before it, and each file of the sealed tree,
    `design/decisions/` or `.benchhand/logs/` that stood before the deletion and was gone or changed after the step
    (a log that only grew is kept)."""

    name: str
    database_deleted: bool
    lost: tuple[str, ...]


@dataclass
class Session:
    """One run of the whole path, and what each step left."""

    root: Path
    scratch: Path
    drop_database: bool
    steps: list[Step] = field(default_factory=list)
    seals: list[SealOutcome] = field(default_factory=list)
    seal_seconds: list[float] = field(default_factory=list)
    verify_seconds: list[float] = field(default_factory=list)
    # The top-level .gitignore after setup and after each seal.
    gitignores: list[bytes] = field(default_factory=list)
    decisions: dict[str, bytes] = field(default_factory=dict)  # design/decisions/ as converted
    design_before: dict[str, bytes] = field(default_factory=dict)
    design_after: dict[str, bytes] = field(default_factory=dict)
    validation: list[Any] = field(default_factory=list)
    porcelain: list[str] = field(default_factory=list)
    verified: list[Envelope] = field(default_factory=list)
    clone_verified: list[Envelope] = field(default_factory=list)
    collected: CollectionResult | None = None
    orphan: str = ""
    logs_before_deletion: dict[str, bytes] = field(default_factory=dict)
    other_before_deletion: dict[str, bytes] = field(default_factory=dict)
    other_after_deletion: dict[str, bytes] = field(default_factory=dict)
    logs_after_deletion: dict[str, bytes] = field(default_factory=dict)

    @property
    def layout(self) -> ProjectLayout:
        return ProjectLayout(self.root)

    @property
    def clone(self) -> Path:
        return self.scratch / "clone"

    def kept(self, *, logs: bool = True) -> dict[str, bytes]:
        """What SC-006 says a deleted database loses none of: sealed versions, decisions and logs."""
        zones = [".benchhand/sealed", "design/decisions", *([".benchhand/logs"] if logs else [])]
        return {f"{zone}/{path}": data for zone in zones for path, data in _files(self.root / zone).items()}

    def _drop(self) -> bool:
        """Delete `state.sqlite` and its sidecars, opened first so that there is always a file to delete; whether
        one was there."""
        opening = storage_registry().open(self.layout)
        if isinstance(opening.state, StateDatabase):
            opening.state.close()
        database = self.root / STATE
        existed = database.is_file()
        for suffix in ("", "-wal", "-shm"):
            Path(f"{database}{suffix}").unlink(missing_ok=True)
        return existed

    def step[T](self, name: str, action: Callable[[], T], ok: Callable[[T], bool], *, logs: bool = True) -> T:
        """Run one step, after deleting the database in the dropping session; a step that doesn't succeed stops
        the session."""
        before = self.kept(logs=logs)
        deleted = self._drop() if self.drop_database else False
        result = action()
        after = self.kept(logs=logs)
        lost = tuple(
            sorted(
                path
                for path, data in before.items()
                if not (
                    after.get(path) == data
                    or (path.startswith(".benchhand/logs/") and _grew(after, path, data))
                )
            )
        )
        self.steps.append(Step(name, deleted, lost))
        assert ok(result), (name, result)
        return result

    def timed[T](self, times: list[float], action: Callable[[], T]) -> Callable[[], T]:
        def run() -> T:
            start = time.perf_counter()
            try:
                return action()
            finally:
                times.append(time.perf_counter() - start)

        return run


def _grew(after: dict[str, bytes], path: str, data: bytes) -> bool:
    now = after.get(path)
    return now is not None and now.startswith(data)


def _passed(shown: Envelope) -> bool:
    return shown.status is EnvelopeStatus.ok and shown.verdict is Verdict.pass_


def _sealed(outcome: object) -> bool:
    return isinstance(outcome, SealOutcome)


def _built(digest: str) -> bool:
    return len(digest) == 64


def _written(result: StagedResult) -> bool:
    return result.folder.is_dir()


def _project(session: Session) -> None:
    """The lamp-arm record converted into `design/`, a supplier STEP, the user's `.gitignore` and a first commit."""
    convert(LAMP_ARM_HW, session.root)
    (session.root / "design" / SUPPLIER_STEP).write_bytes(STEP)
    (session.root / ".gitignore").write_bytes(TOP_GITIGNORE)
    session.decisions = _files(session.root / "design/decisions")
    _git(session.root, "init", "-q", "-b", "main")
    _git(session.root, "add", "-A")
    _git(session.root, "commit", "-q", "-m", "the lamp-arm record")


def _build(session: Session, n: int) -> str:
    """Build `n` of the record as it stands, by the staged-build writer: one text report and an STL per make part."""
    layout = session.layout
    store = FilesystemObjectStore(layout)
    writer = BuildWriter.start(layout, f"job-{n}")
    writer.write_output("metrics/report.json", json.dumps({"build": n, "parts": len(MADE)}).encode())
    for pn in MADE:
        source = session.scratch / f"{pn}.stl"
        source.write_bytes(f"solid {pn}\nendsolid {pn}\n".encode())
        writer.link_binary(store.put(source), f"parts/{pn}.stl")
    parts = {pn: VersionPart(outputs=[f"parts/{pn}.stl"]) for pn in MADE}
    completed = datetime(2026, 11, 28, 9, tzinfo=UTC) + timedelta(minutes=n)
    return writer.complete(snapshot(layout.root), parts, completed_at=completed)


def _check(session: Session, n: int, digest: str, subject: str) -> StagedResult:
    """A check run on build `n`, its result written by the staged-result writer."""
    product = (session.root / "design/product.yaml").read_bytes()
    return write_staged_result(
        session.layout,
        FilesystemObjectStore(session.layout),
        job_id=f"job-{n}",
        build_digest=digest,
        kind=BundleKind.checks,
        subject=subject,
        files={"result.json": json.dumps({"subject": subject, "status": "pass"}).encode()},
        inputs={"design/product.yaml": _sha256(product)},
    )


def _seal(session: Session, n: int) -> None:
    outcome = session.step(
        f"seal-{n}", session.timed(session.seal_seconds, lambda: seal(session.layout)), _sealed
    )
    assert isinstance(outcome, SealOutcome)
    session.seals.append(outcome)
    session.gitignores.append((session.root / ".gitignore").read_bytes())


def _verify(session: Session, name: str, label: str) -> None:
    shown = session.step(
        name,
        session.timed(session.verify_seconds, lambda: verify_call(session.root, {"version": label})),
        _passed,
    )
    session.verified.append(shown)


def _edit(path: Path, old: bytes, new: bytes) -> bool:
    data = path.read_bytes()
    path.write_bytes(data.replace(old, new, 1))
    return old in data


def _first_seal(session: Session) -> None:
    """Setup, three builds, three check runs (two on the build the seal takes) and the first seal."""
    result = session.step("setup", lambda: setup(session.layout), lambda r: isinstance(r, SetupResult))
    assert isinstance(result, SetupResult)
    session.gitignores.append((session.root / ".gitignore").read_bytes())
    session.design_before = _files(session.root / "design")
    digests = {n: session.step(f"build-{n}", lambda n=n: _build(session, n), _built) for n in (1, 2, 3)}
    session.step("check-1", lambda: _check(session, 1, digests[1], "LMP-0001"), _written)
    session.step("check-2", lambda: _check(session, 3, digests[3], "LMP-0001"), _written)
    session.step("check-3", lambda: _check(session, 3, digests[3], "LMP-0004"), _written)
    _seal(session, 1)
    session.design_after = _files(session.root / "design")


def _change_and_seal(session: Session) -> None:
    """A change to the record, validated, v1 verified after it, and nine more seals, each of a new build."""
    _verify(session, "verify-v1", "v1")
    part = session.root / "design/parts/LMP-0001/part.yaml"
    session.step("change", lambda: _edit(part, FINISH, CHANGED_FINISH), bool)
    session.validation = session.step("validate", lambda: validate(session.root), lambda _found: True)
    _verify(session, "verify-v1-after-change", "v1")
    model = session.root / "design/parts/LMP-0002/model.py"
    for n in range(2, SEALS + 1):
        if n % 3 == 0:
            session.step(f"change-{n}", lambda n=n: _edit(model, b"\n", f"\n# revision {n}\n".encode()), bool)
        session.step(f"build-{n + 2}", lambda n=n: _build(session, n + 2), _built)
        _seal(session, n)
        _verify(session, f"verify-v{n}", f"v{n}")


def _porcelain(root: Path) -> list[str]:
    """What git offers to add or commit, one path per entry, untracked files each by name."""
    raw = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    return sorted(entry[3:] for entry in raw.split("\0") if entry)


def _clone_and_verify(session: Session) -> None:
    session.porcelain = _porcelain(session.root)
    _git(session.root, "add", "-A")
    _git(session.root, "commit", "-q", "-m", "ten sealed versions")
    session.step(
        "clone",
        lambda: _git(session.scratch, "clone", "-q", str(session.root), "clone"),
        lambda _out: (session.clone / ".benchhand/sealed").is_dir(),
    )
    for label in LABELS:
        shown = session.step(
            f"verify-clone-{label}",
            lambda label=label: verify_call(session.clone, {"version": label}),
            _not_failed,
        )
        session.clone_verified.append(shown)


def _not_failed(shown: Envelope) -> bool:
    return shown.status is EnvelopeStatus.ok and shown.verdict is not Verdict.fail


def _orphan(session: Session) -> str:
    """An object no manifest names, 25 hours old, for the collection to remove."""
    source = session.scratch / "orphan.stl"
    source.write_bytes(b"solid orphan\nendsolid orphan\n")
    sha256 = FilesystemObjectStore(session.layout).put(source)
    old = time.time() - 25 * 3600
    os.utime(session.layout.object_file(sha256), (old, old))
    return sha256


def _collect_and_delete_logs(session: Session) -> None:
    session.orphan = _orphan(session)
    session.collected = session.step(
        "collect",
        lambda: collect(session.layout),
        lambda r: not [f for f in r.findings if f.severity.value == "error"],
    )
    _verify(session, "verify-after-collect", "v1")
    logs = session.root / ".benchhand/logs"
    session.logs_before_deletion = _files(logs)
    session.other_before_deletion = _outside_logs(session.root)
    session.step("delete-logs", lambda: shutil.rmtree(logs), lambda _r: not logs.exists(), logs=False)
    _verify(session, "verify-after-logs", f"v{SEALS}")
    session.other_after_deletion = _outside_logs(session.root)
    session.logs_after_deletion = _files(logs)


def _outside_logs(root: Path) -> dict[str, bytes]:
    """Every project file but the logs, the database (which a call may write) and the lock."""
    skipped = (".benchhand/logs/", ".git/", STATE, ".benchhand/lock")
    return {path: data for path, data in _files(root).items() if not path.startswith(skipped)}


def _run(scratch: Path, *, drop_database: bool) -> Session:
    scratch = scratch.resolve()
    session = Session(scratch / "lamp-arm", scratch, drop_database)
    with pytest.MonkeyPatch.context() as patch:
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
            patch.delenv(name, raising=False)  # a developer's own git settings must not leak in
        _project(session)
        _first_seal(session)
        _change_and_seal(session)
        _clone_and_verify(session)
        _collect_and_delete_logs(session)
    return session


@pytest.fixture(scope="module")
def session(tmp_path_factory: pytest.TempPathFactory) -> Session:
    return _run(tmp_path_factory.mktemp("lifecycle"), drop_database=False)


@pytest.fixture(scope="module")
def dropping(tmp_path_factory: pytest.TempPathFactory) -> Session:
    """The same session with `state.sqlite` deleted before every step."""
    return _run(tmp_path_factory.mktemp("lifecycle-dropping"), drop_database=True)


def _manifest(root: Path, label: str) -> dict[str, Any]:
    return json.loads((root / f".benchhand/sealed/versions/{label}/manifest.json").read_bytes())


def _generated_binaries(root: Path) -> list[str]:
    """Every generated binary the sealed versions list, by project-relative path (`record/` is never one)."""
    return sorted(
        f".benchhand/sealed/versions/{label}/{key}"
        for label in LABELS
        for key in _manifest(root, label).get("binaries") or ()
        if not key.startswith("record/")
    )


def _bundles(shown: Envelope) -> list[dict[str, str]]:
    assert shown.payload is not None
    return shown.payload["bundles"]


# --- SC-001: the record zone gains nothing --------------------------------------------------------------------------


def test_three_builds_three_check_runs_and_a_seal_add_no_file_to_design(session: Session) -> None:
    assert [step.name for step in session.steps[1:8]] == [
        "build-1",
        "build-2",
        "build-3",
        "check-1",
        "check-2",
        "check-3",
        "seal-1",
    ]
    assert len(session.design_before) == 41
    assert session.design_after == session.design_before
    assert [(e.kind.value, e.subject) for e in session.seals[0].carried] == [
        ("checks", "LMP-0001"),
        ("checks", "LMP-0004"),
    ]
    assert [(e.subject, e.reason.value) for e in session.seals[0].not_carried] == []
    assert session.seals[0].staging_removed == ("job-1", "job-2", "job-3")


# --- SC-003: the user's .gitignore and what git offers -----------------------------------------------------------


def test_setup_and_ten_seals_leave_the_top_level_gitignore_byte_identical(session: Session) -> None:
    assert [outcome.version for outcome in session.seals] == list(LABELS)
    assert session.gitignores == [TOP_GITIGNORE] * (1 + SEALS)


def test_git_offers_under_benchhand_only_sealed_text_record_snapshots_and_the_two_managed_files(
    session: Session,
) -> None:
    offered = [path for path in session.porcelain if path.startswith(".benchhand/")]
    binaries = _generated_binaries(session.root)
    sealed = sorted(f".benchhand/sealed/{path}" for path in _files(session.root / ".benchhand/sealed"))
    snapshots = [path for path in offered if "/record/" in path]

    assert offered == sorted(
        [".benchhand/.gitattributes", ".benchhand/.gitignore", *set(sealed) - set(binaries)]
    )
    assert len(binaries) == 40
    assert set(offered) & set(binaries) == set()
    assert len(snapshots) == 41 * SEALS
    assert f".benchhand/sealed/versions/v1/record/{SUPPLIER_STEP}" in offered
    assert f".benchhand/sealed/versions/v{SEALS}/record/{SUPPLIER_STEP}" in offered
    assert len(offered) == 2 + len(sealed) - 40


# --- SC-002: a clone verifies its text and reports each absent binary as not assessed ----------------------------


def test_the_clone_verifies_every_version_text_and_record_snapshot_and_no_absent_binary_passes(
    session: Session,
) -> None:
    verdicts = [bundle for shown in session.clone_verified for bundle in _bundles(shown)]
    absent = sorted(str(f.path) for shown in session.clone_verified for f in shown.findings)

    assert [shown.verdict for shown in session.clone_verified] == [Verdict.not_assessed] * SEALS
    assert verdicts == [
        {"path": ".benchhand/sealed/versions/v1", "verdict": "not_assessed"},
        {"path": ".benchhand/sealed/checks/v1/LMP-0001", "verdict": "pass"},
        {"path": ".benchhand/sealed/checks/v1/LMP-0004", "verdict": "pass"},
        *({"path": f".benchhand/sealed/versions/{label}", "verdict": "not_assessed"} for label in LABELS[1:]),
    ]
    assert {(f.code, f.severity.value) for shown in session.clone_verified for f in shown.findings} == {
        ("version.bytes_absent", "info")
    }
    assert absent == _generated_binaries(session.root)
    assert len(absent) == 40


def test_the_clone_holds_and_verifies_the_supplier_step_of_every_version_despite_the_users_step_rule(
    session: Session,
) -> None:
    stamped = [
        {entry["path"]: entry["sha256"] for entry in shown.model_dump(mode="json")["provenance"]["inputs"]}
        for shown in session.clone_verified
    ]

    assert not (session.clone / "design" / SUPPLIER_STEP).exists()  # the user's `*.step` rule kept it out
    for label, inputs in zip(LABELS, stamped, strict=True):
        path = f".benchhand/sealed/versions/{label}/record/{SUPPLIER_STEP}"
        assert (session.clone / path).read_bytes() == STEP
        assert inputs[path] == _sha256(STEP)
    assert sum(1 for inputs in stamped for path in inputs if "/record/" in path) == 41 * SEALS


# --- FR-020: a sealed version after a change, and the change validated -------------------------------------------


def test_the_version_verifies_after_the_record_changes_and_the_change_validates_under_the_current_rules(
    session: Session,
) -> None:
    [before, after] = session.verified[:2]
    v1 = session.root / ".benchhand/sealed/versions/v1/record/parts/LMP-0001/part.yaml"

    assert FINISH in v1.read_bytes()
    assert CHANGED_FINISH in (session.root / "design/parts/LMP-0001/part.yaml").read_bytes()
    assert (_passed(before), _passed(after)) == (True, True)
    assert session.validation == []
    assert [shown.verdict for shown in session.verified] == [Verdict.pass_] * (SEALS + 3)


# --- The collection -----------------------------------------------------------------------------------------------


def test_the_collection_removes_only_the_old_orphan_and_every_version_still_verifies(
    session: Session,
) -> None:
    named = {
        manifest["files"][key]
        for manifest in (_manifest(session.root, label) for label in LABELS)
        for key in manifest["binaries"]
    }

    assert session.collected is not None
    assert len(named) == len(MADE)
    assert all(session.layout.object_file(sha256).is_file() for sha256 in named)
    assert session.collected.removed == (session.orphan,)
    assert not session.layout.object_file(session.orphan).exists()
    assert _passed(session.verified[-2])


# --- SC-006: the state database is disposable ---------------------------------------------------------------------


def test_deleting_the_database_before_every_step_loses_no_version_decision_or_log_and_each_next_call_succeeds(
    dropping: Session,
) -> None:
    assert [step.name for step in dropping.steps if step.lost] == []
    assert [step.name for step in dropping.steps if not step.database_deleted] == []
    assert len(dropping.steps) == 57
    assert [outcome.version for outcome in dropping.seals] == list(LABELS)
    assert [shown.verdict for shown in dropping.verified] == [Verdict.pass_] * (SEALS + 3)
    assert [shown.verdict for shown in dropping.clone_verified] == [Verdict.not_assessed] * SEALS
    assert _files(dropping.root / "design/decisions") == dropping.decisions
    assert len(dropping.decisions) == 7
    # The rows of the two staged results went with the database, so the seal lists them instead of carrying them.
    assert [(e.subject, e.reason.value) for e in dropping.seals[0].not_carried] == [
        ("LMP-0001", "writer_unverified"),
        ("LMP-0004", "writer_unverified"),
    ]


def test_the_database_deleted_session_keeps_every_version_the_plain_session_keeps(
    session: Session, dropping: Session
) -> None:
    def sealed_versions(run: Session) -> dict[str, bytes]:
        return {
            path: data
            for path, data in _files(run.root / ".benchhand/sealed/versions").items()
            if not path.endswith(".claim.json")
        }

    assert sealed_versions(dropping).keys() == sealed_versions(session).keys()
    assert len(sealed_versions(session)) == 48 * SEALS


# --- FR-044: deleting the logs costs only their history -----------------------------------------------------------


def test_deleting_the_logs_loses_only_their_history_and_the_next_call_succeeds(session: Session) -> None:
    before = session.logs_before_deletion
    after = session.logs_after_deletion

    assert all(re.fullmatch(r"audit/[0-9]{4}-[0-9]{2}-[0-9]{2}\.jsonl", path) for path in (*before, *after))
    assert sum(len(data.splitlines()) for data in before.values()) == SEALS + 2  # each verify call before
    assert session.other_after_deletion == session.other_before_deletion
    assert _passed(session.verified[-1])
    assert sum(len(data.splitlines()) for data in after.values()) == 1  # the call after


# --- The timings for the phase doc ----------------------------------------------------------------------------------


def test_the_seal_and_verify_timings_are_printed(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    seals, verifies = session.seal_seconds, session.verify_seconds
    lines = [
        f"lamp-arm, {len(MADE)} STLs per build: {len(seals)} seals, "
        f"min {min(seals):.3f} s, max {max(seals):.3f} s, mean {sum(seals) / len(seals):.3f} s",
        f"version.verify of one version: {len(verifies)} calls, "
        f"min {min(verifies):.3f} s, max {max(verifies):.3f} s, mean {sum(verifies) / len(verifies):.3f} s",
    ]
    with capsys.disabled():
        print("\n" + "\n".join(lines))

    assert (len(seals), len(verifies)) == (SEALS, SEALS + 3)
    assert all(seconds > 0 for seconds in (*seals, *verifies))
