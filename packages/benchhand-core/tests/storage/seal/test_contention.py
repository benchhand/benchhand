# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A seal and a check result's admission in the two orders the project lock allows (bhn-4ryy0; SC-014), and seal races in processes of their own (bhn-phpm; SC-008, FR-008, FR-069)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage import seal, staged_results
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.staging import StagingError
from benchhand_core.storage.state import StateUnavailable, storage_registry
from benchhand_core.storage.version_verify import verify_versions
from repo_support import PACKAGES

from .support import STATE_FILES, _build, _check, _sealed, _staged_rows, _versions

# A seal and a check result's admission, in the two orders the project lock allows (bhn-4ryy0; SC-014). Each runs
# the real `seal()` and the real writer against one lock. The first operation pauses while it holds the lock, the
# second starts and is seen to contend for it (`_Contention`), and only then does the first go on.

LOCK_HELD_SECONDS = 30.0


class _Contention:
    """Stands in for the `time` of `lock.py`: `_take` sleeps only after a failed nonblocking `flock`, so `contended`
    is set only when some step really found the lock held."""

    monotonic = staticmethod(time.monotonic)

    def __init__(self) -> None:
        self.contended = threading.Event()

    def sleep(self, seconds: float) -> None:
        self.contended.set()
        time.sleep(seconds)


class _Run(threading.Thread):
    """`work()` on a thread of its own: its `answer`, or the `error` it raised."""

    def __init__(self, work: Callable[[], Any]) -> None:
        super().__init__(daemon=True)
        self._work = work
        self.answer: Any = None
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.answer = self._work()
        except BaseException as error:  # noqa: BLE001 - handed to the test thread by `join`
            self.error = error


def _finish(*runs: _Run) -> None:
    """Wait for every run, failing the test should one not end, or end with an unexpected error."""
    for run in runs:
        run.join(timeout=LOCK_HELD_SECONDS)
        assert not run.is_alive(), "a run did not end"


@pytest.fixture
def contention(monkeypatch: pytest.MonkeyPatch) -> _Contention:
    probe = _Contention()
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", LOCK_HELD_SECONDS)
    monkeypatch.setattr(lock_module, "time", probe)
    return probe


def test_a_seal_contending_with_a_writer_between_its_row_and_its_rename_carries_the_result(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch, contention: _Contention
) -> None:
    """SC-014, the writer first: the writer holds the lock between inserting the result's row and renaming its
    folder into place; the seal contends for the lock, and takes the build only after the rename, so the version
    carries the result."""
    digest = _build(layout, "job-1", result=False)
    inserted, release = threading.Event(), threading.Event()
    real = staged_results.rename_noreplace

    def paused(*arguments: Any) -> None:
        inserted.set()  # the row is in, the result isn't
        assert release.wait(timeout=LOCK_HELD_SECONDS)
        real(*arguments)

    monkeypatch.setattr(staged_results, "rename_noreplace", paused)
    writer = _Run(lambda: _check(layout, digest, "LMP-0001"))
    sealer = _Run(lambda: seal.seal(layout))
    try:
        writer.start()
        assert inserted.wait(timeout=LOCK_HELD_SECONDS)
        sealer.start()
        assert contention.contended.wait(timeout=LOCK_HELD_SECONDS), "the seal never met the held lock"
        assert sealer.is_alive(), "the seal ended while the writer held the lock"
    finally:
        release.set()
    _finish(writer, sealer)

    assert (writer.error, sealer.error) == (None, None)
    outcome = _sealed(sealer.answer)
    assert [(entry.subject, entry.staged_manifest_sha256) for entry in outcome.carried] == [
        ("LMP-0001", writer.answer)
    ]
    assert outcome.not_carried == ()
    assert (layout.sealed(BundleKind.checks) / "v1" / "LMP-0001").is_dir()


def test_a_writer_contending_with_a_seal_that_took_the_build_is_refused_build_taken(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch, contention: _Contention
) -> None:
    """SC-014, the seal first: the seal holds the lock after taking the build's results; the writer contends for
    the lock, and is refused `staging.build_taken` once the seal is done, so the version carries only what was
    admitted before the take."""
    digest = _build(layout, "job-1", result=False)
    admitted = _check(layout, digest, "LMP-0001")
    taken, release = threading.Event(), threading.Event()
    real = seal.take_results

    def paused(*arguments: Any) -> Any:
        taken_results = real(*arguments)
        taken.set()  # the results are taken, and the seal holds the lock still
        assert release.wait(timeout=LOCK_HELD_SECONDS)
        return taken_results

    monkeypatch.setattr(seal, "take_results", paused)
    sealer = _Run(lambda: seal.seal(layout))
    writer = _Run(lambda: _check(layout, digest, "LMP-0002"))
    try:
        sealer.start()
        assert taken.wait(timeout=LOCK_HELD_SECONDS)
        writer.start()
        assert contention.contended.wait(timeout=LOCK_HELD_SECONDS), "the writer never met the held lock"
        assert writer.is_alive()
        assert writer.error is None, "the writer was refused while the seal held the lock"
    finally:
        release.set()
    _finish(sealer, writer)

    assert sealer.error is None
    assert isinstance(writer.error, StagingError)
    assert writer.error.code == "staging.build_taken"
    outcome = _sealed(sealer.answer)
    assert [(entry.subject, entry.staged_manifest_sha256) for entry in outcome.carried] == [
        ("LMP-0001", admitted)
    ]
    assert not (layout.sealed(BundleKind.checks) / "v1" / "LMP-0002").exists()
    assert _staged_rows(layout) == [("checks", "LMP-0001")]


# Seal races (bhn-phpm; SC-008, FR-008, FR-069), each seal in a process of its own. There are no leases: the project
# lock alone decides which seal publishes. The holder pauses its seal at the version's publish, still under the
# lock, and the contender seals then, so the two always overlap. Each of the two outcomes SC-008 names runs once,
# with the state database present and with it unavailable (bhn-4ryy0): the contender's wait for the lock runs out
# while the holder holds it, or the contender gets the lock after the holder's cleanup.

SEAL_IN_PROCESS = PACKAGES / "benchhand-core" / "tests" / "fixtures/seal_in_process.py"


ROUND = 1


OUTWAIT_LOCK_SECONDS = 30.0


RACE_WAIT_SECONDS = 60.0


REAP_SECONDS = 10.0


HOLDER = "holder"


CONTENDER = "contender"


CONTENDER_POLLED_SECONDS = 0.4


WINNER_WARNINGS = frozenset({"ignores.restored", "storage.durability_unconfirmed"})


@contextlib.contextmanager
def _sealers(
    layout: ProjectLayout, folder: Path, lock_wait_seconds: float | None = None
) -> Iterator[dict[str, subprocess.Popen[bytes]]]:
    """The holder and the contender, two processes of `seal_in_process.py` on `layout`, stopped on leaving. The
    contender waits `lock_wait_seconds` for the lock when given, else the fixture's short wait."""
    children: dict[str, subprocess.Popen[bytes]] = {}
    try:
        for name in (HOLDER, CONTENDER):
            config = {
                "root": str(layout.root),
                "folder": str(folder),
                "name": name,
                "rounds": ROUND,
                "role": name,
            }
            if lock_wait_seconds is not None:
                config["lock_wait_seconds"] = lock_wait_seconds
            children[name] = subprocess.Popen([sys.executable, str(SEAL_IN_PROCESS), json.dumps(config)])
        yield children
    finally:
        _stop(children)


def _stop(children: dict[str, subprocess.Popen[bytes]]) -> None:
    """Kill every child started, then reap each within `REAP_SECONDS`; any left unreaped fails the test after the
    last wait. A child already reaped is left as it is."""
    for child in children.values():
        child.kill()
    unreaped: list[str] = []
    for name, child in children.items():
        try:
            child.wait(timeout=REAP_SECONDS)
        except subprocess.TimeoutExpired:
            unreaped.append(name)
    assert unreaped == [], f"not reaped within {REAP_SECONDS} s: {unreaped}"


def _wait_for(marker: Path, child: subprocess.Popen[bytes], name: str, number: int) -> None:
    """Wait for the `marker` the `name` process makes in round `number`, failing at once should that process exit."""
    deadline = time.monotonic() + RACE_WAIT_SECONDS
    while not marker.exists():
        if child.poll() is not None:
            assert marker.exists(), (
                f"round {number}: the {name} exited ({child.returncode}) before {marker.name}"
            )
        assert time.monotonic() < deadline, f"round {number}: no {marker.name} within {RACE_WAIT_SECONDS} s"
        time.sleep(0.005)


def _answer(
    folder: Path, children: dict[str, subprocess.Popen[bytes]], name: str, number: int
) -> dict[str, Any]:
    result = folder / f"result-{name}-{number}.json"
    _wait_for(result, children[name], name, number)
    return json.loads(result.read_text())


def _race_folder(layout: ProjectLayout, tmp_path: Path) -> Path:
    """A folder for the sealers' signal files, with one staged build and its check in the project."""
    folder = tmp_path / "race"
    folder.mkdir()
    _stage_one_build_with_a_check(layout)
    return folder


def _assert_winner(winner: Any, carried: list[str], not_carried: list[list[str]], codes: list[str]) -> None:
    """The winning seal published `v1`, carried `carried`, listed `not_carried`, and raised the finding `codes`."""
    assert (winner["version"], winner["carried"], winner["not_carried"], _codes(winner)) == (
        "v1",
        carried,
        not_carried,
        codes,
    )


def _start_round(folder: Path, children: dict[str, subprocess.Popen[bytes]], number: int) -> None:
    """Round `number`: both sealers are ready, the holder goes and is holding the lock, and the contender goes."""
    for name in (HOLDER, CONTENDER):
        _wait_for(folder / f"ready-{name}-{number}", children[name], name, number)
    (folder / f"go-{HOLDER}-{number}").touch()
    _wait_for(folder / f"holding-{number}", children[HOLDER], HOLDER, number)
    (folder / f"go-{CONTENDER}-{number}").touch()


def _race(folder: Path, children: dict[str, subprocess.Popen[bytes]], number: int) -> tuple[Any, Any]:
    """Round `number`: the holder seals and pauses at its publish, holding the project lock; the contender seals
    then, and the holder goes on once the contender has answered. What the holder and the contender answered."""
    _start_round(folder, children, number)
    contender = _answer(folder, children, CONTENDER, number)
    assert (folder / f"contending-{number}").exists()
    assert not (folder / f"result-{HOLDER}-{number}.json").exists()
    (folder / f"release-{number}").touch()
    return _answer(folder, children, HOLDER, number), contender


def _race_through_cleanup(
    folder: Path, children: dict[str, subprocess.Popen[bytes]], number: int
) -> tuple[Any, Any]:
    """Round `number` as in `_race`, but the contender, which waits for the lock as long as it takes, is seen
    waiting for it before the holder goes on, and gets it after the holder's cleanup. What the holder and the
    contender answered."""
    _start_round(folder, children, number)
    _wait_for(folder / f"contending-{number}", children[CONTENDER], CONTENDER, number)
    assert not (folder / f"result-{CONTENDER}-{number}.json").exists()
    (folder / f"release-{number}").touch()
    return _answer(folder, children, HOLDER, number), _answer(folder, children, CONTENDER, number)


def _assert_refused_busy_while_held(contender: dict[str, Any]) -> None:
    assert contender["refused"] == ["storage.busy"]
    assert contender["elapsed"] >= CONTENDER_POLLED_SECONDS


def _codes(winner: dict[str, Any]) -> list[str]:
    """The winner's finding codes but the `WINNER_WARNINGS`."""
    return [code for code in winner["findings"] if code not in WINNER_WARNINGS]


@contextlib.contextmanager
def _state_database_unavailable(
    layout: ProjectLayout, children: dict[str, subprocess.Popen[bytes]]
) -> Iterator[None]:
    """`state.sqlite` and its sidecars moved aside and a folder at its path, so that no process can open the
    database, whoever it runs as; the opening is checked to say so. On leaving, each file moved goes back; on a
    failure the `children` are stopped first, so that none sees the database come back."""
    aside = layout.machine / "state-aside"
    aside.mkdir()
    moved: list[str] = []
    try:
        for name in STATE_FILES:
            if (layout.machine / name).exists():
                (layout.machine / name).rename(aside / name)
                moved.append(name)
        layout.state_database.mkdir()
        assert isinstance(storage_registry().open(layout).state, StateUnavailable)
        yield
    except BaseException:
        _stop(children)
        raise
    finally:
        if layout.state_database.is_dir():
            layout.state_database.rmdir()
        for name in moved:
            (aside / name).rename(layout.machine / name)
        aside.rmdir()


def _assert_no_version_overwritten_or_unverified(layout: ProjectLayout, published: dict[str, str]) -> None:
    """Label `v1` holds the manifest its one winner published, and every version verifies."""
    labels = [f"v{ROUND}"]
    assert sorted(published) == sorted(labels)
    assert [entry for entry in _versions(layout) if not entry.endswith(".claim.json")] == sorted(labels)
    assert {
        label: hashlib.sha256(
            (layout.sealed_root / "versions" / label / "manifest.json").read_bytes()
        ).hexdigest()
        for label in labels
    } == published
    assert verify_versions(layout) == ()


def _stage_one_build_with_a_check(layout: ProjectLayout) -> None:
    digest = _build(layout, f"job-{ROUND}", minute=ROUND, result=False)
    _check(layout, digest, "LMP-0001", job_id=f"job-{ROUND}")


def test_race_a_seal_while_another_holds_the_lock_is_refused_busy_and_the_label_is_published_once(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """SC-008: the contender's wait runs out while the holder holds the lock: `storage.busy`, one version."""
    folder = _race_folder(layout, tmp_path)
    with _sealers(layout, folder) as children:
        winner, contender = _race(folder, children, ROUND)

    _assert_refused_busy_while_held(contender)
    _assert_winner(winner, ["LMP-0001"], [], [])
    _assert_no_version_overwritten_or_unverified(layout, {winner["version"]: winner["manifest_sha256"]})


def test_race_a_seal_while_another_holds_the_lock_with_the_state_database_unavailable_publishes_the_label_once(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """SC-008 with the state database unavailable to both: the wait runs out, `storage.busy`, one version."""
    folder = _race_folder(layout, tmp_path)
    with _sealers(layout, folder) as children, _state_database_unavailable(layout, children):
        winner, contender = _race(folder, children, ROUND)

    _assert_refused_busy_while_held(contender)
    _assert_winner(winner, [], [["LMP-0001", "writer_unverified"]], ["state.unavailable"])
    _assert_no_version_overwritten_or_unverified(layout, {winner["version"]: winner["manifest_sha256"]})


def test_race_a_seal_that_gets_the_lock_after_the_cleanup_is_refused_with_no_staged_build(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """SC-008: the contender gets the lock after the holder's cleanup: `version.no_staged_build`, never
    `version.label_taken`, and one version."""
    folder = _race_folder(layout, tmp_path)
    with _sealers(layout, folder, OUTWAIT_LOCK_SECONDS) as children:
        winner, contender = _race_through_cleanup(folder, children, ROUND)

    assert contender["refused"] == ["version.no_staged_build"]
    _assert_winner(winner, ["LMP-0001"], [], [])
    _assert_no_version_overwritten_or_unverified(layout, {winner["version"]: winner["manifest_sha256"]})


def test_race_a_seal_that_gets_the_lock_after_the_cleanup_with_the_state_database_unavailable_is_refused(
    layout: ProjectLayout, tmp_path: Path
) -> None:
    """SC-008 with the state database unavailable to both: `version.no_staged_build`, one version."""
    folder = _race_folder(layout, tmp_path)
    with (
        _sealers(layout, folder, OUTWAIT_LOCK_SECONDS) as children,
        _state_database_unavailable(layout, children),
    ):
        winner, contender = _race_through_cleanup(folder, children, ROUND)

    assert contender["refused"] == ["version.no_staged_build"]
    _assert_winner(winner, [], [["LMP-0001", "writer_unverified"]], ["state.unavailable"])
    _assert_no_version_overwritten_or_unverified(layout, {winner["version"]: winner["manifest_sha256"]})
