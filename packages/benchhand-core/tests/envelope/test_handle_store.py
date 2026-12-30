# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The handle cache's reset of a damaged file, serialised between two writers (M5.7 slice (f1) review, P2)."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest
from benchhand_core.envelope import handle_store
from benchhand_core.envelope.handle_store import RESET_LOCK_NAME, CacheTable, readable, writable
from benchhand_core.storage import lock
from benchhand_core.storage.lock import hold_file_lock

_PROBE = CacheTable("probe", ("CREATE TABLE probe (id INTEGER PRIMARY KEY, value TEXT NOT NULL)",))
_WAIT_S = 30.0  # only so a broken ordering fails the test instead of hanging it
_DAMAGED = b"this is not a database file" * 40


def _damage(root: Path) -> Path:
    folder = root / ".benchhand" / "cache"
    folder.mkdir(parents=True)
    database = folder / handle_store.DATABASE_NAME
    database.write_bytes(_DAMAGED)
    return database


def _values(root: Path) -> list[str]:
    connection = readable(root)
    assert connection is not None
    try:
        return [row[0] for row in connection.execute("SELECT value FROM probe ORDER BY id")]
    finally:
        connection.close()


def test_a_damaged_file_is_made_again_and_holds_the_next_write(tmp_path: Path) -> None:
    _damage(tmp_path)
    with writable(tmp_path, (_PROBE,)) as connection:
        assert connection is not None
        connection.execute("INSERT INTO probe (value) VALUES ('first')")
    assert _values(tmp_path) == ["first"]


def test_a_writer_that_finds_a_healthy_replacement_under_the_lock_keeps_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Writer B opens the damaged file; writer A then resets it and commits a row; B resets next. B must reopen the
    file under the lock, find A's healthy one and keep it."""
    _damage(tmp_path)
    real_opened = handle_store._opened  # noqa: SLF001
    b_saw_damage = threading.Event()
    a_committed = threading.Event()
    outcome: dict[str, list[str]] = {}

    def opened(folder: Path, tables: tuple[CacheTable, ...]) -> sqlite3.Connection:
        if threading.current_thread().name != "writer-b" or b_saw_damage.is_set():
            return real_opened(folder, tables)
        try:
            return real_opened(folder, tables)
        except sqlite3.DatabaseError:
            b_saw_damage.set()
            assert a_committed.wait(_WAIT_S)
            raise

    monkeypatch.setattr(handle_store, "_opened", opened)

    def writer_b() -> None:
        with writable(tmp_path, (_PROBE,)) as connection:
            assert connection is not None
            outcome["seen_by_b"] = [row[0] for row in connection.execute("SELECT value FROM probe")]

    thread = threading.Thread(target=writer_b, name="writer-b")
    thread.start()
    try:
        assert b_saw_damage.wait(_WAIT_S)
        with writable(tmp_path, (_PROBE,)) as connection:
            assert connection is not None
            connection.execute("INSERT INTO probe (value) VALUES ('from a')")
        a_committed.set()
    finally:
        a_committed.set()
        thread.join(_WAIT_S)
    assert not thread.is_alive()
    assert outcome["seen_by_b"] == ["from a"]
    assert _values(tmp_path) == ["from a"]


def test_a_reset_that_cannot_take_the_lock_in_time_fails_and_removes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = _damage(tmp_path)
    monkeypatch.setattr(lock, "LOCK_WAIT_SECONDS", 0.0)
    with hold_file_lock(database.parent / RESET_LOCK_NAME), pytest.raises(sqlite3.OperationalError):
        with writable(tmp_path, (_PROBE,)):
            pytest.fail("a reset that holds no lock must not open the cache")
    assert database.read_bytes() == _DAMAGED


def test_a_reset_lock_that_is_a_link_is_refused_and_creates_nothing_outside_the_project(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    database = _damage(project)
    outside = tmp_path / "outside.lock"
    (database.parent / RESET_LOCK_NAME).symlink_to(outside)
    with pytest.raises(OSError), writable(project, (_PROBE,)):
        pytest.fail("a reset through a linked lock must not open the cache")
    assert not outside.exists()
    assert database.read_bytes() == _DAMAGED
