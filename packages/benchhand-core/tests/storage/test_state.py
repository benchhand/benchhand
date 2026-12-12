# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state database on real SQLite: location, WAL, the reset rule, the unavailable state, the table registry
and FR-063's boundary (spec 003, FR-039 to FR-043, FR-063; quickstart.md scenario 7)."""

from __future__ import annotations

import errno
import fcntl
import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import platformdirs
import pytest
from benchhand_contracts import Finding
from benchhand_core.jobs.journal import JOBS_TABLE, JobsStateDatabase
from benchhand_core.storage import ProjectLayout, state
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.state import (
    STORAGE_TABLES,
    StateDatabase,
    StateOpening,
    StateUnavailable,
    StateUnavailableReason,
    TableRegistry,
    TableSchema,
    storage_registry,
)

_SIDECARS = ("state.sqlite-wal", "state.sqlite-shm", "state.sqlite-journal")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


@pytest.fixture
def connects(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every path SQLite was asked to open, so a test can show that a refusal came before any open."""
    calls: list[str] = []
    real = sqlite3.connect

    def recording(database: str, *args: object, **kwargs: object) -> sqlite3.Connection:
        calls.append(database)
        return real(database, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(state.sqlite3, "connect", recording)
    return calls


@pytest.fixture
def opened() -> Iterator[list[StateOpening]]:
    """The openings a test made, closed at its end."""
    openings: list[StateOpening] = []
    yield openings
    for opening in openings:
        if isinstance(opening.state, StateDatabase):
            opening.state.close()


def _open(
    opened: list[StateOpening],
    root: Path,
    state_dir: Path | None = None,
    registry: TableRegistry | None = None,
    limits: state.StateLimits | None = None,
) -> StateOpening:
    limits = limits or state.StateLimits(busy_timeout_s=0.2)
    opening = (registry or storage_registry()).open(ProjectLayout(root), state_dir, limits)
    opened.append(opening)
    return opening


def _database(opening: StateOpening) -> StateDatabase:
    assert isinstance(opening.state, StateDatabase), opening
    return opening.state


def _refusal(opening: StateOpening, reason: StateUnavailableReason) -> StateUnavailable:
    assert isinstance(opening.state, StateUnavailable), opening
    assert opening.state.reason == reason, opening
    return opening.state


def _codes(opening: StateOpening) -> list[tuple[str, str]]:
    return [(finding.code, finding.severity.value) for finding in opening.findings]


def _refused_codes(reason: StateUnavailableReason) -> list[tuple[str, str]]:
    """The one finding of a refusal for `reason`: a path refused is an error, any other reason an info."""
    if reason is StateUnavailableReason.path_refused:
        return [("storage.path_refused", "error")]
    return [("state.unavailable", "info")]


def _tables(database: StateDatabase) -> set[str]:
    rows = database.connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
    return {name for (name,) in rows}


# The open and the registry.


def test_a_fresh_database_is_wal_with_the_registered_tables(
    project: Path, opened: list[StateOpening]
) -> None:
    """FR-039, FR-043: .benchhand/state.sqlite in WAL mode, the four Phase 2 tables, no `leases` and no audit table."""
    opening = _open(opened, project, registry=_journal_registry())
    database = _database(opening)
    assert opening.findings == ()
    assert database.path == ProjectLayout(project).state_database
    assert database.connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    assert _tables(database) == {"jobs", "objects_index", "object_uses", "staged_results"}
    assert database.tables == (*(schema.name for schema in STORAGE_TABLES), "jobs")
    assert not any("audit" in name for name in _tables(database))


def test_the_journal_creates_jobs_and_the_storage_registry_adds_the_other_tables(
    project: Path, opened: list[StateOpening]
) -> None:
    """FR-043: the job journal opens the database as the jobs service does, with a registry of its own, and so
    creates `jobs` alone; `storage/state.py` registers none. The storage registry then opens the same file, adds
    spec 003's tables and leaves the kept `jobs` table with its row."""
    assert not any(schema.name == "jobs" for schema in STORAGE_TABLES)
    connection = JobsStateDatabase(project).connect(wait_ms=200)
    try:
        assert {
            name for (name,) in connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
        } == {"jobs"}
        connection.execute("INSERT INTO jobs VALUES ('job000000001', ?, 'queued', NULL, '{}')", (_KEY,))
    finally:
        connection.close()
    opening = _open(opened, project)
    database = _database(opening)
    assert opening.findings == ()
    assert _tables(database) == {"jobs", "objects_index", "object_uses", "staged_results"}
    assert database.connection.execute("SELECT claim_key FROM jobs").fetchall() == [(_KEY,)]


def test_a_good_open_lists_the_anchored_path(project: Path, opened: list[StateOpening]) -> None:
    """FR-063: after the open, PRAGMA database_list names the path the walk checked."""
    database = _database(_open(opened, project))
    listed = [file for _, name, file in database.connection.execute("PRAGMA database_list") if name == "main"]
    assert listed == [os.path.realpath(ProjectLayout(project).state_database)]


def test_a_second_open_keeps_the_rows(project: Path, opened: list[StateOpening]) -> None:
    """The reset rule spares a good file: the same version opens without a finding and keeps its rows."""
    first = _database(_open(opened, project))
    first.connection.execute("INSERT INTO object_uses VALUES ('a', 'b')")
    first.close()
    second = _open(opened, project)
    assert second.findings == ()
    assert _database(second).connection.execute("SELECT * FROM object_uses").fetchall() == [("a", "b")]


def test_an_owner_learns_from_the_registry_whether_the_database_is_available(
    project: Path, opened: list[StateOpening]
) -> None:
    """FR-043: a registered table is created, and its owner asks the registry for the database or the reason."""
    jobs = TableSchema("jobs_standin", ("CREATE TABLE jobs_standin (job_id TEXT PRIMARY KEY) STRICT",))
    registry = storage_registry()
    registry.register(jobs)
    database = _database(_open(opened, project, registry=registry))
    assert "jobs_standin" in _tables(database)
    assert registry.available("jobs_standin") is database
    database.close()

    held = _locked(ProjectLayout(project).state_database)
    try:
        other = storage_registry()
        other.register(jobs)
        _open(opened, project, registry=other)
        assert other.available("jobs_standin") == StateUnavailable(StateUnavailableReason.locked)
    finally:
        held.close()
    with pytest.raises(KeyError):
        registry.available("unregistered")
    with pytest.raises(RuntimeError):
        registry.register(TableSchema("late", ("CREATE TABLE late (x TEXT) STRICT",)))


def test_a_table_schema_is_disposable_unless_registered_as_kept() -> None:
    """FR-040: spec 003's tables are disposable; spec 004's `jobs` is kept."""
    assert not any(schema.kept for schema in STORAGE_TABLES)
    assert JOBS_TABLE.kept


@pytest.mark.parametrize(
    ("name", "statements"),
    [
        ("audit_log", ("CREATE TABLE audit_log (x TEXT)",)),
        ("Bad-Name", ("CREATE TABLE x (y TEXT)",)),
        ("empty", ()),
        ("other", ("CREATE TABLE not_other (x TEXT)",)),
        ("two", ("CREATE TABLE two (x TEXT); DROP TABLE staged_results",)),
    ],
)
def test_a_table_schema_outside_the_rules_is_refused(name: str, statements: tuple[str, ...]) -> None:
    """FR-043: no audit table; each statement creates only its own table."""
    with pytest.raises(ValueError):
        TableSchema(name, statements)


def test_a_table_is_registered_once() -> None:
    with pytest.raises(ValueError, match="already registered"):
        TableRegistry([*STORAGE_TABLES, STORAGE_TABLES[0]])


# The reset rule.


def _torn(path: Path) -> None:
    path.write_bytes(b"not a database, torn mid-write " * 64)


def _kept_copies(folder: Path) -> set[str]:
    """The names a reset moved the database and its sidecars aside to."""
    return {entry.name for entry in folder.iterdir() if entry.name.startswith("state.sqlite.corrupt-")}


def _record_file(project: Path) -> Path:
    """A record file of the project, which no state database open may read, reset or delete (FR-040)."""
    record = project / "design" / "product.yaml"
    record.parent.mkdir()
    record.write_text("name: the product\n")
    return record


def _corrupt_pages(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE filler (x)")
    connection.executemany("INSERT INTO filler VALUES (?)", [("x" * 500,) for _ in range(400)])
    connection.commit()
    connection.close()
    data = bytearray(path.read_bytes())
    data[4096 * 2 : 4096 * 6] = b"\xff" * (4096 * 4)
    path.write_bytes(bytes(data))


def _bad_freelist(path: Path, *, wal: bool = False) -> None:
    """A header freelist count that the pages don't match: quick_check reports rows rather than raising."""
    connection = sqlite3.connect(path)
    if wal:
        connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE filler (x)")
    connection.executemany("INSERT INTO filler VALUES (?)", [("x" * 500,) for _ in range(400)])
    connection.commit()
    connection.close()
    data = bytearray(path.read_bytes())
    data[36:40] = (5).to_bytes(4, "big")  # the header's total freelist pages
    path.write_bytes(bytes(data))


# A torn file's schema can't be read, so whether it held jobs is unknown, and the reset says so (FR-041).
_TORN_RESET = [("state.reset", "info"), ("jobs.journal_reset", "info")]


@pytest.mark.parametrize(
    ("damage", "codes"),
    [
        (_torn, _TORN_RESET),
        (_corrupt_pages, [("state.reset", "info")]),
        (_bad_freelist, [("state.reset", "info")]),
    ],
    ids=["torn", "pages", "freelist"],
)
def test_a_bad_file_is_replaced_and_reported_as_info(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    opened: list[StateOpening],
    damage: Callable[[Path], None],
    codes: list[tuple[str, str]],
) -> None:
    """FR-041: the file is moved aside with its sidecars and started afresh; info, no exception."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    damage(path)
    for name in _SIDECARS:
        path.with_name(name).write_bytes(b"stale sidecar " * 64)
    live = {path.name, *_SIDECARS}
    seen: list[list[str]] = []
    real = sqlite3.connect

    def looking(database: str, *args: object, **kwargs: object) -> sqlite3.Connection:
        if database != ":memory:":  # the scratch database each table's registered form is read from
            seen.append(sorted(entry.name for entry in path.parent.iterdir() if entry.name in live))
        return real(database, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(state.sqlite3, "connect", looking)
    opening = _open(opened, project)
    database = _database(opening)
    assert _codes(opening) == codes
    assert opening.findings[0].path == ".benchhand/state.sqlite"
    assert "filler" not in _tables(database)
    assert database.connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    # The fresh open found the new file alone: the stale sidecars went with the old one.
    assert seen[-1] == ["state.sqlite"]
    # Nothing was deleted: the old file, and any sidecar SQLite left beside it, are kept under the name the
    # finding gives.
    kept = _kept_copies(path.parent)
    (name,) = {entry for entry in kept if entry.endswith("Z")}
    assert name in opening.findings[0].message
    assert kept <= {name, *(name + suffix for suffix in ("-wal", "-shm", "-journal"))}


def test_a_taken_kept_name_moves_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An earlier reset in the same second left `state.sqlite.corrupt-<stamp>` behind. The move-aside checks every
    destination before the first rename, so it moves nothing: the live WAL isn't filed under the earlier copy's
    name, the earlier copy keeps its bytes and the live file stays with its sidecar."""
    folder = ProjectLayout(project).state_database.parent
    folder.mkdir()
    (folder / "state.sqlite").write_bytes(b"live database")
    (folder / "state.sqlite-wal").write_bytes(b"live wal")
    (folder / "state.sqlite.corrupt-20261206T000000Z").write_bytes(b"earlier copy")
    before = {entry.name: entry.read_bytes() for entry in folder.iterdir()}

    class _Fixed(state.datetime):
        @classmethod
        def now(cls, tz: object = None) -> state.datetime:
            return state.datetime(2026, 12, 6, tzinfo=state.UTC)

    monkeypatch.setattr(state, "datetime", _Fixed)
    location = state._Location(project, project, (".benchhand",), "state.sqlite", None, b"")
    with pytest.raises(state._Refusal):
        state._move_aside(location, folder)
    assert {entry.name: entry.read_bytes() for entry in folder.iterdir()} == before


def test_a_deleted_database_costs_nothing_but_a_fresh_file(project: Path, opened: list[StateOpening]) -> None:
    """FR-040, SC-006 (database half): delete the file and its sidecars mid-session; the next open succeeds."""
    layout = ProjectLayout(project)
    first = _database(_open(opened, project))
    first.connection.execute("INSERT INTO object_uses VALUES ('a', 'b')")
    for name in ("state.sqlite", "state.sqlite-wal", "state.sqlite-shm"):
        (layout.machine / name).unlink(missing_ok=True)
    second = _open(opened, project)
    assert second.findings == ()
    assert _database(second).connection.execute("SELECT count(*) FROM object_uses").fetchone() == (0,)


def _wal_only_keyed_job(opened: list[StateOpening], project: Path, tmp_path: Path) -> Path:
    """The project's database with a keyed job committed to its WAL alone: the connection closes without the
    checkpoint that would copy it into the file."""
    database = _database(_open(opened, project, registry=_journal_registry()))
    database.connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    database.connection.execute("INSERT INTO jobs VALUES ('job000000001', ?, 'queued', NULL, '{}')", (_KEY,))
    database.close()
    alone = tmp_path / "alone.sqlite"
    alone.write_bytes(database.path.read_bytes())
    connection = sqlite3.connect(alone)
    try:
        tables = {name for (name,) in connection.execute("SELECT name FROM sqlite_schema")}
        assert "jobs" not in tables or connection.execute("SELECT count(*) FROM jobs").fetchone() == (0,)
    finally:
        connection.close()
    return database.path


def _open_registry(opened: list[StateOpening], project: Path) -> tuple[Finding, ...]:
    opening = _open(opened, project, registry=_journal_registry())
    assert _database(opening).connection.execute("SELECT count(*) FROM jobs").fetchone() == (0,)
    return opening.findings


def _open_job_journal(opened: list[StateOpening], project: Path) -> tuple[Finding, ...]:
    findings: list[Finding] = []
    state.connect_project_database(project, 0.2, findings=findings).close()
    return tuple(findings)


@pytest.mark.parametrize("cut_after", [1, 2], ids=["after-the-file", "after-the-wal"])
@pytest.mark.parametrize("opener", [_open_registry, _open_job_journal], ids=["registry", "job-journal"])
def test_the_next_open_finishes_a_move_aside_cut_short_after_the_file(
    project: Path,
    tmp_path: Path,
    opened: list[StateOpening],
    opener: Callable[[list[StateOpening], Path], tuple[Finding, ...]],
    cut_after: int,
) -> None:
    """PR #237 reviews r2 and r3, FR-041: a reset that stops after renaming the file leaves its sidecars without
    it. The next open, by either opener, moves them after the kept file before it connects, so the kept copy is
    whole: read with its WAL it still holds the keyed job committed only there. The open reports the reset it
    finished, naming the kept copy, and the jobs that copy holds."""
    path = _wal_only_keyed_job(opened, project, tmp_path)
    folder = path.parent
    location = state._Location(project, project, (".benchhand",), "state.sqlite", None, b"")
    real_rename = os.rename
    renamed: list[str] = []

    def cut_short(source: Path, target: Path, *args: object, **kwargs: object) -> None:
        if len(renamed) == cut_after:
            raise OSError(errno.EIO, "the process stopped here")
        renamed.append(Path(source).name)
        real_rename(source, target, *args, **kwargs)  # type: ignore[arg-type]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(state.os, "rename", cut_short)
        with pytest.raises(state._Refusal):
            state._move_aside(location, folder)
    assert renamed == ["state.sqlite", "state.sqlite-wal"][:cut_after]
    assert (folder / "state.sqlite-shm").exists()
    findings = opener(opened, project)
    (kept,) = {name for name in _kept_copies(folder) if name.endswith("Z")}
    assert _kept_copies(folder) == {kept, kept + "-wal", kept + "-shm"}
    assert [(finding.code, finding.severity.value) for finding in findings] == _TORN_RESET
    assert all(kept in finding.message for finding in findings)
    assert "held jobs;" in findings[1].message
    connection = sqlite3.connect(f"file:{folder / kept}?mode=ro", uri=True)
    try:
        assert connection.execute("SELECT claim_key FROM jobs").fetchall() == [(_KEY,)]
    finally:
        connection.close()


def test_a_database_deleted_by_hand_opens_fresh_and_keeps_its_stale_sidecars(
    project: Path, opened: list[StateOpening]
) -> None:
    """FR-040, FR-041: the sidecars of a database the user deleted are never applied to the fresh file. The next
    open moves them aside under one kept name, with their bytes, and opens fresh with no finding."""
    folder = ProjectLayout(project).machine
    folder.mkdir()
    for name in _SIDECARS:
        (folder / name).write_bytes(b"stale sidecar " * 64)
    opening = _open(opened, project)
    assert opening.findings == ()
    assert "object_uses" in _tables(_database(opening))
    kept = _kept_copies(folder)
    (stem,) = {name.removesuffix("-wal") for name in kept if name.endswith("-wal")}
    assert kept == {stem + suffix for suffix in ("-wal", "-shm", "-journal")}
    assert all((folder / name).read_bytes() == b"stale sidecar " * 64 for name in kept)


# Kept and disposable tables, and a reset on confirmed corruption only (FR-040, FR-041).

_KEY = "sweep:LMP-0003:7f1c"
_BUMPED_STAGED = TableSchema(
    "staged_results",
    ("CREATE TABLE staged_results (build_digest TEXT PRIMARY KEY, kind TEXT NOT NULL) STRICT",),
)


def _journal_registry(*changed: TableSchema) -> TableRegistry:
    """Spec 003's tables and spec 004's kept `jobs`, each `changed` table in place of the one of its name."""
    by_name = {schema.name: schema for schema in changed}
    return TableRegistry(by_name.get(schema.name, schema) for schema in (*STORAGE_TABLES, JOBS_TABLE))


def _with_keyed_job(opened: list[StateOpening], project: Path) -> Path:
    """The project's database with a job that holds the claim of `_KEY`, and a staged result."""
    database = _database(_open(opened, project, registry=_journal_registry()))
    database.connection.execute("INSERT INTO jobs VALUES ('job000000001', ?, 'queued', NULL, '{}')", (_KEY,))
    database.connection.execute(
        "INSERT INTO staged_results VALUES ('digest', 'kind', 'subject', 'sha', 'job000000001', 0)"
    )
    database.close()
    return database.path


def _job_claims(path: Path) -> list[str]:
    """The claims in `path`'s `jobs` table, read from the table itself and past schema entries a truncated copy
    can't resolve."""
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA writable_schema = ON")
        return [key for (key,) in connection.execute("SELECT claim_key FROM jobs NOT INDEXED")]
    finally:
        connection.close()


def _table_sql(path: Path, table: str) -> str:
    connection = sqlite3.connect(path)
    try:
        return connection.execute("SELECT sql FROM sqlite_schema WHERE name = ?", (table,)).fetchone()[0]
    finally:
        connection.close()


def test_a_keyed_job_survives_a_version_bump_on_a_disposable_table(
    project: Path, opened: list[StateOpening]
) -> None:
    """FR-041: the changed disposable table alone is dropped and created again; no reset, and `jobs` and the other
    tables keep their rows."""
    path = _with_keyed_job(opened, project)
    inode = path.stat().st_ino
    opening = _open(opened, project, registry=_journal_registry(_BUMPED_STAGED))
    database = _database(opening)
    assert opening.findings == ()
    assert database.connection.execute("SELECT * FROM staged_results").fetchall() == []
    assert _table_sql(path, "staged_results") == _BUMPED_STAGED.statements[0]
    assert _job_claims(path) == [_KEY]
    assert path.stat().st_ino == inode and not _kept_copies(path.parent)


def test_a_kept_table_at_another_version_is_refused_and_kept(
    project: Path, opened: list[StateOpening]
) -> None:
    """FR-040, FR-041: a kept table whose statements differ is never dropped. The open refuses with a named
    warning, its write rolls back, the disposable change in it included, and the file stays as it was."""
    path = _with_keyed_job(opened, project)
    inode = path.stat().st_ino
    changed = TableSchema("jobs", ("CREATE TABLE jobs (job_id TEXT PRIMARY KEY NOT NULL) STRICT",), kept=True)
    opening = _open(opened, project, registry=_journal_registry(_BUMPED_STAGED, changed))
    _refusal(opening, StateUnavailableReason.kept_table_changed)
    assert _codes(opening) == [("state.kept_table_changed", "warning")]
    assert "jobs table" in opening.findings[0].message
    assert _job_claims(path) == [_KEY]
    assert _table_sql(path, "staged_results") != _BUMPED_STAGED.statements[0]
    assert path.stat().st_ino == inode and not _kept_copies(path.parent)


def test_a_jobs_table_named_in_another_case_is_the_kept_table_and_is_never_dropped(
    project: Path, opened: list[StateOpening]
) -> None:
    """PR #237 review r1: SQLite matches table names without regard to case, so a `Jobs` table is `jobs`. Its
    statements differ from the registration, so the open refuses and the keyed job stays."""
    path = _database(_open(opened, project)).path
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE Jobs (job_id TEXT PRIMARY KEY NOT NULL, claim_key TEXT UNIQUE,"
        " status TEXT NOT NULL, finished_at TEXT, entry TEXT NOT NULL) STRICT"
    )
    connection.execute("INSERT INTO Jobs VALUES ('job000000001', ?, 'queued', NULL, '{}')", (_KEY,))
    connection.commit()
    connection.close()
    opening = _open(opened, project, registry=_journal_registry())
    _refusal(opening, StateUnavailableReason.kept_table_changed)
    assert _job_claims(path) == [_KEY]
    assert _table_sql(path, "Jobs").startswith("CREATE TABLE Jobs ")


_SPACED = (
    TableSchema("spaced_disposable", ("CREATE TABLE spaced_disposable (x TEXT) ",)),
    TableSchema("spaced_kept", ("CREATE TABLE spaced_kept (x TEXT) ",), kept=True),
)


def test_a_table_stored_in_a_trimmed_form_matches_its_registration_on_reopen(
    project: Path, opened: list[StateOpening]
) -> None:
    """PR #237 review r1: SQLite stores an ordinary table's statement only up to its `)`. The file is compared
    with the registration's stored form, so the same registration reopens with no finding and keeps the rows of
    both tables."""
    first = _database(_open(opened, project, registry=TableRegistry(_SPACED)))
    first.connection.execute("INSERT INTO spaced_disposable VALUES ('a')")
    first.connection.execute("INSERT INTO spaced_kept VALUES ('b')")
    first.close()
    opening = _open(opened, project, registry=TableRegistry(_SPACED))
    assert opening.findings == ()
    database = _database(opening)
    assert database.connection.execute("SELECT x FROM spaced_disposable").fetchall() == [("a",)]
    assert database.connection.execute("SELECT x FROM spaced_kept").fetchall() == [("b",)]


def test_a_timed_out_check_keeps_the_file_and_its_jobs(project: Path, opened: list[StateOpening]) -> None:
    """A quick_check past its deadline is no evidence: the file is neither reset nor changed, its changed
    disposable table included."""
    path = _with_keyed_job(opened, project)
    inode = path.stat().st_ino
    limits = state.StateLimits(busy_timeout_s=0.2, quick_check_s=0.0)
    opening = _open(opened, project, registry=_journal_registry(_BUMPED_STAGED), limits=limits)
    _refusal(opening, StateUnavailableReason.check_timeout)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert _job_claims(path) == [_KEY]
    assert _table_sql(path, "staged_results") != _BUMPED_STAGED.statements[0]
    assert path.stat().st_ino == inode and not _kept_copies(path.parent)


def test_a_corrupt_database_is_moved_aside_with_its_wal_and_shm(
    project: Path, tmp_path: Path, opened: list[StateOpening]
) -> None:
    """FR-041: a file that isn't a database is moved aside with its real `-wal` and `-shm`; the WAL, which holds
    no first page that could stand in for the torn one, keeps its bytes."""
    live = tmp_path / "live.sqlite"
    writer = sqlite3.connect(live, isolation_level=None)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE filler (x)")
    writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    writer.execute("INSERT INTO filler VALUES ('x')")
    wal = Path(f"{live}-wal").read_bytes()
    shm = Path(f"{live}-shm").read_bytes()
    writer.close()
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    torn = path.read_bytes()
    path.with_name("state.sqlite-wal").write_bytes(wal)
    path.with_name("state.sqlite-shm").write_bytes(shm)
    opening = _open(opened, project)
    _database(opening)
    assert _codes(opening) == _TORN_RESET
    (kept,) = {name for name in _kept_copies(path.parent) if name.endswith("Z")}
    assert kept in opening.findings[0].message
    assert "jobs in .benchhand/state.sqlite couldn't be checked" in opening.findings[1].message
    assert kept in opening.findings[1].message
    assert (path.parent / kept).read_bytes() == torn
    assert (path.parent / f"{kept}-wal").read_bytes() == wal
    assert (path.parent / f"{kept}-shm").is_file()


def _corrupt_filler(path: Path) -> None:
    """Pages past the job's: a filler table's last pages overwritten."""
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE filler (x)")
    connection.executemany("INSERT INTO filler VALUES (?)", [("x" * 500,) for _ in range(400)])
    connection.commit()
    connection.close()
    data = bytearray(path.read_bytes())
    data[-4096 * 4 :] = b"\xff" * (4096 * 4)
    path.write_bytes(bytes(data))


def _truncated_after_jobs(path: Path) -> None:
    """The file cut short after the `jobs` table's root page, so its indexes point past the end."""
    connection = sqlite3.connect(path)
    (root,) = connection.execute("SELECT rootpage FROM sqlite_schema WHERE name = 'jobs'").fetchone()
    connection.close()
    os.truncate(path, root * 4096)


@pytest.mark.parametrize("damage", [_corrupt_filler, _truncated_after_jobs], ids=["pages", "truncated"])
def test_a_reset_of_a_file_with_jobs_reports_them_lost_once(
    project: Path, opened: list[StateOpening], damage: Callable[[Path], None]
) -> None:
    """FR-041: the jobs held only in the moved-aside file are reported once, as `jobs.journal_reset`, with the
    kept copy's name; the copy still holds them."""
    path = _with_keyed_job(opened, project)
    damage(path)
    opening = _open(opened, project, registry=_journal_registry())
    assert _codes(opening) == [("state.reset", "info"), ("jobs.journal_reset", "info")]
    (kept,) = {name for name in _kept_copies(path.parent) if name.endswith("Z")}
    assert "held jobs;" in opening.findings[1].message and kept in opening.findings[1].message
    assert _database(opening).connection.execute("SELECT count(*) FROM jobs").fetchone() == (0,)
    _database(opening).close()
    assert _job_claims(path.parent / kept) == [_KEY]
    assert _open(opened, project, registry=_journal_registry()).findings == ()


def test_a_reset_is_skipped_while_another_connection_holds_the_file(
    project: Path, opened: list[StateOpening]
) -> None:
    """FR-041: a file that fails its check twice is moved aside only when `BEGIN EXCLUSIVE` on it succeeds; while
    another connection holds it, the file is kept and the database unavailable. Once let go, the reset runs."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _bad_freelist(path, wal=True)
    inode = path.stat().st_ino
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        opening = _open(opened, project)
    finally:
        holder.close()
    _refusal(opening, StateUnavailableReason.locked)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert path.stat().st_ino == inode and not _kept_copies(path.parent)
    assert _codes(_open(opened, project)) == [("state.reset", "info")]


# The unavailable state.


def _locked(path: Path) -> sqlite3.Connection:
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("PRAGMA locking_mode = EXCLUSIVE")
    holder.execute("BEGIN EXCLUSIVE")
    return holder


def test_a_locked_database_is_unavailable(project: Path, opened: list[StateOpening]) -> None:
    """R11: locked past busy_timeout gives StateUnavailable and state.unavailable (info), never an exception."""
    path = ProjectLayout(project).state_database
    _database(_open(opened, project)).close()
    held = _locked(path)
    try:
        opening = _open(opened, project)
    finally:
        held.close()
    _refusal(opening, StateUnavailableReason.locked)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert path.exists()


def test_a_write_held_database_is_unavailable(project: Path, opened: list[StateOpening]) -> None:
    """In WAL mode readers pass a writer, so the open's own write finds the lock."""
    path = ProjectLayout(project).state_database
    _database(_open(opened, project)).close()
    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        opening = _open(opened, project)
    finally:
        writer.close()
    _refusal(opening, StateUnavailableReason.locked)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_a_read_only_database_is_unavailable_and_kept(project: Path, opened: list[StateOpening]) -> None:
    """R11: a read-only file isn't reset: it gives StateUnavailable with its reason."""
    path = ProjectLayout(project).state_database
    _database(_open(opened, project)).close()
    before = path.read_bytes()
    path.chmod(0o400)
    try:
        opening = _open(opened, project)
    finally:
        path.chmod(0o600)
    _refusal(opening, StateUnavailableReason.read_only)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert path.read_bytes() == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only folder")
def test_a_read_only_machine_folder_is_unavailable(project: Path, opened: list[StateOpening]) -> None:
    machine = ProjectLayout(project).machine
    machine.mkdir(mode=0o500)
    try:
        opening = _open(opened, project)
    finally:
        machine.chmod(0o700)
    _refusal(opening, StateUnavailableReason.read_only)
    assert not (machine / "state.sqlite").exists()


# The state directory (FR-042).


def test_two_projects_share_a_state_directory(tmp_path: Path, opened: list[StateOpening]) -> None:
    """Two 32-hex subfolders, each with its project file; no database inside either project."""
    state_dir = tmp_path / "state"
    roots = [tmp_path / "one", tmp_path / "two"]
    for root in roots:
        root.mkdir()
        database = _database(_open(opened, root, state_dir))
        assert database.path == ProjectLayout(root.resolve()).moved_state_database(state_dir)
        assert database.connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    subfolders = sorted(state_dir.iterdir())
    assert len(subfolders) == 2 and all(len(sub.name) == 32 and int(sub.name, 16) >= 0 for sub in subfolders)
    recorded = sorted((sub / "project").read_text() for sub in subfolders)
    assert recorded == sorted(f"{root.resolve()}\n" for root in roots)
    for root in roots:
        assert not (root / ".benchhand").exists()


def _foreign(project: Path) -> tuple[Path, Path, bytes]:
    state_dir = project.parent / "state"
    layout = ProjectLayout(project.resolve())
    layout.state_subfolder(state_dir).mkdir(parents=True)
    elsewhere = f"{project.parent.resolve()}/someone-else\n"
    layout.state_project_file(state_dir).write_text(elsewhere)
    database = layout.moved_state_database(state_dir)
    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE leftover (x)")
    connection.commit()
    connection.close()
    return state_dir, database, database.read_bytes()


def test_a_foreign_subfolder_is_left_unread(
    project: Path, opened: list[StateOpening], connects: list[str]
) -> None:
    """FR-042: a subfolder whose project file names another path is never opened, and is reported."""
    state_dir, database, before = _foreign(project)
    connects.clear()
    opening = _open(opened, project, state_dir)
    _refusal(opening, StateUnavailableReason.foreign_project)
    assert _codes(opening) == [("state.foreign_project", "info")]
    assert connects == []
    assert database.read_bytes() == before
    assert sorted(path.name for path in database.parent.iterdir()) == ["project", "state.sqlite"]


def test_a_foreign_finding_quotes_no_host_path(project: Path, opened: list[StateOpening]) -> None:
    """FR-065: neither the state directory's absolute path nor the recorded project path is in the finding."""
    state_dir, _, _ = _foreign(project)
    (finding,) = _open(opened, project, state_dir).findings
    text = finding.model_dump_json()
    for host_path in (
        str(state_dir),
        str(state_dir.resolve()),
        str(project.parent.resolve()),
        "someone-else",
    ):
        assert host_path not in text
    assert finding.path is None
    assert ProjectLayout(project.resolve()).state_subfolder(state_dir).name in finding.message


def test_an_empty_project_file_is_a_create_that_stopped(project: Path, opened: list[StateOpening]) -> None:
    state_dir = project.parent / "state"
    layout = ProjectLayout(project.resolve())
    layout.state_subfolder(state_dir).mkdir(parents=True)
    layout.state_project_file(state_dir).write_bytes(b"")
    _database(_open(opened, project, state_dir))
    assert layout.state_project_file(state_dir).read_text() == f"{project.resolve()}\n"


def test_a_database_linked_into_another_projects_subfolder_is_refused(
    tmp_path: Path, opened: list[StateOpening], connects: list[str]
) -> None:
    """FR-042: this project's marker vouches only for its own subfolder, so a database entry that resolves
    into another project's subfolder is refused and that project's rows are kept."""
    state_dir = tmp_path / "state"
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    theirs = _database(_open(opened, two, state_dir))
    theirs.connection.execute("INSERT INTO object_uses VALUES ('a', 'b')")
    theirs.close()
    _database(_open(opened, one, state_dir)).close()
    mine = ProjectLayout(one.resolve()).moved_state_database(state_dir)
    for name in (mine.name, *_SIDECARS):
        mine.with_name(name).unlink(missing_ok=True)
    other = ProjectLayout(two.resolve()).moved_state_database(state_dir)
    mine.symlink_to(Path("..") / other.parent.name / other.name)
    connects.clear()
    opening = _open(opened, one, state_dir)
    _refusal(opening, StateUnavailableReason.path_refused)
    assert _codes(opening) == [("storage.path_refused", "error")]
    assert connects == []
    connection = sqlite3.connect(other)
    try:
        assert connection.execute("SELECT * FROM object_uses").fetchall() == [("a", "b")]
    finally:
        connection.close()


@pytest.mark.parametrize("through", ["subfolder", "database"])
def test_a_state_directory_above_the_project_never_reaches_back_into_it(
    project: Path, tmp_path: Path, opened: list[StateOpening], connects: list[str], through: str
) -> None:
    """FR-042: with the state directory an ancestor of the project, neither this project's subfolder nor its
    database entry may resolve back inside the project."""
    record = _record_file(project)
    before = record.read_bytes()
    subfolder = ProjectLayout(project.resolve()).state_subfolder(tmp_path)
    if through == "subfolder":
        (project / "hidden").mkdir()
        subfolder.symlink_to(project / "hidden")
        reason = StateUnavailableReason.inside_project
    else:
        subfolder.mkdir()
        (subfolder / "project").write_bytes(os.fsencode(project.resolve()) + b"\n")
        (subfolder / "state.sqlite").symlink_to(record)
        reason = StateUnavailableReason.path_refused
    entries = sorted(project.rglob("*"))
    opening = _open(opened, project, tmp_path)
    _refusal(opening, reason)
    assert _codes(opening) == [("storage.path_refused", "error")]
    assert connects == [] and record.read_bytes() == before
    assert sorted(project.rglob("*")) == entries
    assert str(tmp_path) not in opening.findings[0].model_dump_json()


# FR-063's boundary.


def _target(tmp_path: Path) -> tuple[Path, bytes]:
    target = tmp_path / "target"
    target.write_bytes(b"the link's target")
    return target, target.read_bytes()


def _link_machine(project: Path, tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / ".benchhand").symlink_to(outside)
    return outside


def test_a_linked_machine_folder_is_refused_before_any_open(
    project: Path, tmp_path: Path, opened: list[StateOpening], connects: list[str]
) -> None:
    outside = _link_machine(project, tmp_path)
    opening = _open(opened, project)
    _refusal(opening, StateUnavailableReason.path_refused)
    assert _codes(opening) == [("storage.path_refused", "error")]
    assert opening.findings[0].path == ".benchhand"
    assert connects == [] and list(outside.iterdir()) == []


def test_a_machine_folder_linked_to_another_project_folder_is_never_opened_or_reset(
    project: Path, opened: list[StateOpening], connects: list[str]
) -> None:
    """FR-040, FR-063: `.benchhand` as a link into the project, here to `design/`, is refused by its own entry,
    so a file there that SQLite would reject as not a database is never opened or moved."""
    design = project / "design"
    design.mkdir()
    record = design / "state.sqlite"
    _torn(record)
    before = record.read_bytes()
    (project / ".benchhand").symlink_to("design")
    opening = _open(opened, project)
    _refusal(opening, StateUnavailableReason.path_refused)
    assert _codes(opening) == [("storage.path_refused", "error")]
    assert opening.findings[0].path == ".benchhand"
    assert connects == [] and record.read_bytes() == before
    assert sorted(entry.name for entry in design.iterdir()) == ["state.sqlite"]


def test_a_linked_database_is_refused_and_its_target_kept(
    project: Path, tmp_path: Path, opened: list[StateOpening], connects: list[str]
) -> None:
    """A link that resolves outside the project is refused before any open (FR-063)."""
    target, before = _target(tmp_path)
    (project / ".benchhand").mkdir()
    (project / ".benchhand" / "state.sqlite").symlink_to(target)
    opening = _open(opened, project)
    _refusal(opening, StateUnavailableReason.path_refused)
    assert opening.findings[0].path == ".benchhand/state.sqlite"
    assert connects == [] and target.read_bytes() == before


def test_a_database_that_is_not_a_regular_file_is_unavailable(
    project: Path, opened: list[StateOpening], connects: list[str]
) -> None:
    (project / ".benchhand" / "state.sqlite").mkdir(parents=True)
    _refusal(_open(opened, project), StateUnavailableReason.io_error)
    assert connects == []


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("../design/product.yaml", StateUnavailableReason.path_refused),
        ("product.yaml", StateUnavailableReason.io_error),
    ],
    ids=["leads-out", "in-folder"],
)
def test_a_database_alias_of_a_record_file_is_never_opened_or_reset(
    project: Path,
    opened: list[StateOpening],
    connects: list[str],
    target: str,
    reason: StateUnavailableReason,
) -> None:
    """FR-040, FR-063: `state.sqlite` as a link, whether it leads out of `.benchhand/` or not, is refused
    before SQLite opens it, so the file it names is never read as a damaged database and deleted."""
    record = _record_file(project)
    machine = project / ".benchhand"
    machine.mkdir()
    if target == "product.yaml":
        record = record.replace(machine / "product.yaml")
    before = record.read_bytes()
    (machine / "state.sqlite").symlink_to(target)
    opening = _open(opened, project)
    _refusal(opening, reason)
    assert _codes(opening) == _refused_codes(reason)
    assert opening.findings[0].path == ".benchhand/state.sqlite"
    assert connects == [] and record.read_bytes() == before
    assert (machine / "state.sqlite").is_symlink()


def test_a_fifo_sidecar_is_unavailable(
    project: Path, opened: list[StateOpening], connects: list[str]
) -> None:
    """FR-063: a sidecar that isn't a regular file is never handed to SQLite, which would block on it."""
    (project / ".benchhand").mkdir()
    os.mkfifo(project / ".benchhand" / "state.sqlite-wal")
    opening = _open(opened, project)
    _refusal(opening, StateUnavailableReason.io_error)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert opening.findings[0].path == ".benchhand/state.sqlite-wal"
    assert connects == []


@pytest.mark.parametrize("sidecar", _SIDECARS)
def test_a_sidecar_that_leads_out_is_refused_and_its_target_kept(
    project: Path, tmp_path: Path, opened: list[StateOpening], connects: list[str], sidecar: str
) -> None:
    """FR-063: each sidecar is checked like the database, so SQLite never writes through one to elsewhere."""
    target, before = _target(tmp_path)
    (project / ".benchhand").mkdir()
    (project / ".benchhand" / sidecar).symlink_to(target)
    opening = _open(opened, project)
    _refusal(opening, StateUnavailableReason.path_refused)
    assert _codes(opening) == [("storage.path_refused", "error")]
    assert opening.findings[0].path == f".benchhand/{sidecar}"
    assert connects == [] and target.read_bytes() == before


@pytest.mark.parametrize("which", ["subfolder", "project"])
def test_a_linked_state_subfolder_or_project_file_is_refused(
    project: Path, tmp_path: Path, opened: list[StateOpening], connects: list[str], which: str
) -> None:
    state_dir = tmp_path / "state"
    layout = ProjectLayout(project.resolve())
    target, before = _target(tmp_path)
    if which == "subfolder":
        state_dir.mkdir()
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        layout.state_subfolder(state_dir).symlink_to(elsewhere)
    else:
        layout.state_subfolder(state_dir).mkdir(parents=True)
        layout.state_project_file(state_dir).symlink_to(target)
    opening = _open(opened, project, state_dir)
    _refusal(opening, StateUnavailableReason.path_refused)
    assert _codes(opening) == [("storage.path_refused", "error")]
    assert connects == [] and target.read_bytes() == before
    assert str(tmp_path) not in opening.findings[0].model_dump_json()


# The review of PR #42: the reset's evidence and budgets.


def _on_wal(monkeypatch: pytest.MonkeyPatch, hook: Callable[[], None]) -> None:
    """Run `hook` as the open's first statement on the file, after SQLite has opened it."""
    real = sqlite3.connect

    class Hooked(sqlite3.Connection):
        def execute(self, sql: str, *args: object) -> sqlite3.Cursor:  # type: ignore[override]
            if sql.startswith("PRAGMA journal_mode=WAL"):
                hook()
            return super().execute(sql, *args)  # type: ignore[arg-type]

    def hooked(database: str, *args: object, **kwargs: object) -> sqlite3.Connection:
        return real(database, *args, factory=Hooked, **kwargs)  # type: ignore[arg-type, misc]

    monkeypatch.setattr(state.sqlite3, "connect", hooked)


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens an unreadable file")
def test_a_file_this_user_cant_open_is_unavailable_and_kept(
    project: Path, opened: list[StateOpening]
) -> None:
    """No reset without write access proved through the handle, even for a torn file in a writable folder."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    path.chmod(0o000)
    try:
        opening = _open(opened, project)
    finally:
        path.chmod(0o600)
    _refusal(opening, StateUnavailableReason.read_only)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert path.read_bytes() == b"not a database, torn mid-write " * 64


_SQLITE_CANTOPEN, _SQLITE_IOERR, _SQLITE_IOERR_READ, _SQLITE_IOERR_CORRUPTFS = 14, 10, 266, 8458
_SQLITE_PERM, _SQLITE_READONLY, _SQLITE_READONLY_DBMOVED = 3, 8, 1032


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (_SQLITE_CANTOPEN, StateUnavailableReason.io_error),
        (_SQLITE_IOERR, StateUnavailableReason.io_error),
        (_SQLITE_IOERR_READ, StateUnavailableReason.io_error),
        (_SQLITE_IOERR_CORRUPTFS, StateUnavailableReason.io_error),
        (_SQLITE_PERM, StateUnavailableReason.read_only),
        (_SQLITE_READONLY, StateUnavailableReason.read_only),
        (_SQLITE_READONLY_DBMOVED, StateUnavailableReason.read_only),
    ],
    ids=["cantopen", "ioerr", "ioerr_read", "ioerr_corruptfs", "perm", "readonly", "readonly_dbmoved"],
)
def test_an_error_that_is_no_evidence_of_damage_never_resets(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    opened: list[StateOpening],
    code: int,
    reason: StateUnavailableReason,
) -> None:
    """FR-041's reset needs SQLITE_CORRUPT or SQLITE_NOTADB; these extended codes leave the file as it was."""
    path = ProjectLayout(project).state_database
    _database(_open(opened, project)).close()
    before = (path.stat().st_ino, path.read_bytes())

    def failing() -> None:
        error = sqlite3.OperationalError("injected")
        error.sqlite_errorcode = code  # type: ignore[attr-defined]
        raise error

    _on_wal(monkeypatch, failing)
    opening = _open(opened, project)
    _refusal(opening, reason)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert (path.stat().st_ino, path.read_bytes()) == before


def test_a_slow_integrity_check_is_unavailable_not_reset(project: Path, opened: list[StateOpening]) -> None:
    """quick_check_s is the check's deadline; past it the file and its rows are kept."""
    database = _database(_open(opened, project))
    rows = [(f"{index:064x}", f"design/part-{index}.step") for index in range(2000)]
    database.connection.executemany("INSERT INTO object_uses VALUES (?, ?)", rows)
    database.close()
    opening = _open(opened, project, limits=state.StateLimits(busy_timeout_s=0.2, quick_check_s=0.0))
    _refusal(opening, StateUnavailableReason.check_timeout)
    assert _codes(opening) == [("state.unavailable", "info")]
    kept = _database(_open(opened, project))
    assert kept.connection.execute("SELECT count(*) FROM object_uses").fetchone() == (2000,)


@pytest.mark.parametrize("held", [("state.sqlite",), ("state.sqlite-wal",), ("project", "state.sqlite")])
def test_an_unclaimed_subfolder_with_state_is_never_adopted(
    project: Path, opened: list[StateOpening], connects: list[str], held: tuple[str, ...]
) -> None:
    """FR-042: a subfolder with no project path recorded, absent or empty, that holds state is left unread."""
    state_dir = project.parent / "state"
    subfolder = ProjectLayout(project.resolve()).state_subfolder(state_dir)
    subfolder.mkdir(parents=True)
    for name in held:
        (subfolder / name).write_bytes(b"" if name == "project" else b"someone's state")
    before = {entry.name: entry.read_bytes() for entry in subfolder.iterdir()}
    opening = _open(opened, project, state_dir)
    _refusal(opening, StateUnavailableReason.foreign_project)
    assert _codes(opening) == [("state.foreign_project", "info")]
    assert connects == []
    assert {entry.name: entry.read_bytes() for entry in subfolder.iterdir()} == before


@pytest.mark.parametrize("through_link", [False, True], ids=["direct", "link"])
def test_a_state_directory_inside_the_project_is_refused(
    project: Path, tmp_path: Path, opened: list[StateOpening], connects: list[str], through_link: bool
) -> None:
    """FR-042: with the override set no database is written inside the project, however the path reaches it."""
    state_dir = project / "nested" / "state"
    if through_link:
        (tmp_path / "alias").symlink_to(project)
        state_dir = tmp_path / "alias" / "nested" / "state"
    opening = _open(opened, project, state_dir)
    _refusal(opening, StateUnavailableReason.inside_project)
    assert _codes(opening) == [("storage.path_refused", "error")]
    assert connects == [] and sorted(project.iterdir()) == []
    assert str(tmp_path) not in opening.findings[0].model_dump_json()


def test_a_state_directory_that_cant_be_resolved_names_no_host_path(
    project: Path, tmp_path: Path, opened: list[StateOpening]
) -> None:
    """FR-065: a link loop's resolution error, which names host paths, becomes a finding without them."""
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    opening = _open(opened, project, loop / "state")
    _refusal(opening, StateUnavailableReason.path_refused)
    text = opening.findings[0].model_dump_json()
    assert str(tmp_path.resolve()) not in text and str(tmp_path) not in text


# The second review of PR #42: the reset's lock, write access before a reset, affirmative damage only,
# one resolved override path and the page budget.


def _project_lock_free(project: Path) -> bool:
    """Whether another holder could take the project lock now."""
    probe = os.open(project / ".benchhand" / "lock", os.O_RDWR)
    try:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(probe)
    return True


def _folder_handle(project: Path) -> int:
    """A handle of its own on `.benchhand/`, whose flock conflicts with the open gate's."""
    return os.open(ProjectLayout(project).machine, os.O_RDONLY | os.O_DIRECTORY)


def _gate_shared_refused(project: Path) -> bool:
    """Whether another opener would wait at the open gate now."""
    probe = _folder_handle(project)
    try:
        fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(probe)
    return False


def test_a_reset_holds_the_project_lock_and_the_open_gate_exclusively(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """While a reset moves names aside it holds the project lock, no opener can take even the shared gate, and
    the file goes before its sidecars. Each is renamed, never unlinked, so the kept copy holds the old bytes."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    for name in _SIDECARS:
        path.with_name(name).write_bytes(b"stale sidecar")
    lock_free: list[bool] = []
    shared_refused: list[bool] = []
    moved: list[str] = []
    real_rename = os.rename

    def renaming(source: Path, target: Path, *args: object, **kwargs: object) -> None:
        moved.append(Path(source).name)
        lock_free.append(_project_lock_free(project))
        shared_refused.append(_gate_shared_refused(project))
        real_rename(source, target, *args, **kwargs)  # type: ignore[arg-type]

    def unlinking(name: Path, *args: object, **kwargs: object) -> None:
        raise AssertionError(f"a reset deleted {name}")

    monkeypatch.setattr(state.os, "rename", renaming)
    monkeypatch.setattr(state.os, "unlink", unlinking)
    opening = _open(opened, project)
    monkeypatch.undo()
    assert _codes(opening) == _TORN_RESET
    assert lock_free == [False] * 4
    assert shared_refused == [True] * 4
    # The file goes first, so a move cut short leaves sidecars without a file, never a live file without its WAL.
    assert moved == ["state.sqlite", *_SIDECARS]
    assert _project_lock_free(project) and not _gate_shared_refused(project)
    (kept,) = {name for name in _kept_copies(path.parent) if name.endswith("Z")}
    assert (path.parent / kept).read_bytes() == b"not a database, torn mid-write " * 64


def test_a_reset_that_cant_take_the_project_lock_is_unavailable_and_keeps_the_file(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """FR-069's bounded wait: a lock held by another step leaves the damaged file as it was."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.1)
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    with lock_module.ProjectLock.hold(project):
        opening = _open(opened, project)
    _refusal(opening, StateUnavailableReason.locked)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert opening.findings[0].path == ".benchhand/lock"
    assert path.read_bytes() == b"not a database, torn mid-write " * 64


def test_a_reset_runs_under_the_project_lock_its_caller_holds(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """FR-069: a caller that holds the project lock passes it down, and the reset takes no second lock, which
    would wait for its own holder."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.1)
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    with lock_module.ProjectLock.hold(project) as held:
        opening = storage_registry().open(ProjectLayout(project), project_lock=held)
        opened.append(opening)
        assert not _project_lock_free(project)
    assert _codes(opening) == _TORN_RESET
    _database(opening)


def test_a_project_lock_passed_down_from_another_project_is_a_programming_error(
    project: Path, tmp_path: Path, opened: list[StateOpening]
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    with lock_module.ProjectLock.hold(other) as held, pytest.raises(ValueError, match="its own project"):
        opened.append(storage_registry().open(ProjectLayout(project), project_lock=held))
    assert path.read_bytes() == b"not a database, torn mid-write " * 64


def test_a_record_file_aliased_in_while_the_reset_waits_for_the_lock_is_kept(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """FR-040: the folder and the files are checked again once the lock is held, so a link put under the
    name during the wait is refused, and the record file it names is never deleted."""
    record = _record_file(project)
    before = record.read_bytes()
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    real_take = lock_module._take

    def swapping_then_taking(fd: int) -> None:
        if not path.is_symlink():
            path.unlink()
            path.symlink_to(Path("..") / "design" / "product.yaml")
        real_take(fd)

    monkeypatch.setattr(lock_module, "_take", swapping_then_taking)
    opening = _open(opened, project)
    monkeypatch.undo()
    _refusal(opening, StateUnavailableReason.path_refused)
    assert _codes(opening) == [("storage.path_refused", "error")]
    assert opening.findings[0].path == ".benchhand/state.sqlite"
    assert record.read_bytes() == before and path.is_symlink()


@pytest.mark.parametrize(
    ("lock", "reason"),
    [("leads-out", StateUnavailableReason.path_refused), ("loop", StateUnavailableReason.io_error)],
)
def test_a_lock_path_failure_names_the_project_lock(
    project: Path, tmp_path: Path, opened: list[StateOpening], lock: str, reason: StateUnavailableReason
) -> None:
    """A reset's lock failure names `.benchhand/lock` in the project, also for a database in a state
    directory, and a link loop on the lock's path is a refusal, not an exception."""
    state_dir = tmp_path / "state"
    _database(_open(opened, project, state_dir)).close()
    database = ProjectLayout(project.resolve()).moved_state_database(state_dir)
    _torn(database)
    lock_path = project / ".benchhand" / "lock"
    lock_path.parent.mkdir()
    lock_path.symlink_to(tmp_path / "elsewhere" if lock == "leads-out" else lock_path)
    opening = _open(opened, project, state_dir)
    _refusal(opening, reason)
    (finding,) = opening.findings
    assert _codes(opening) == _refused_codes(reason)
    assert finding.path == ".benchhand/lock"
    assert finding.message.startswith(".benchhand/lock ")
    assert str(tmp_path) not in finding.model_dump_json()
    assert database.read_bytes() == b"not a database, torn mid-write " * 64


def test_a_file_another_opener_reset_first_is_used_and_not_reset_again(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """Under the project lock the file is opened again before any delete, so another opener's fresh
    database, put under the name after this one found the torn file, keeps its rows."""
    other = tmp_path / "other"
    other.mkdir()
    fresh = _database(_open(opened, other))
    fresh.connection.execute("INSERT INTO object_uses VALUES ('a', 'b')")
    fresh.close()
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    swapped: list[bool] = []

    def replace_with_fresh() -> None:
        if not swapped:
            swapped.append(True)
            ProjectLayout(other).state_database.replace(path)

    _on_wal(monkeypatch, replace_with_fresh)
    opening = _open(opened, project)
    monkeypatch.undo()
    assert opening.findings == ()
    assert _database(opening).connection.execute("SELECT * FROM object_uses").fetchall() == [("a", "b")]


def test_a_check_that_fails_once_and_passes_on_a_fresh_connection_is_unavailable(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """A diagnostic row that doesn't repeat, as a read failure SQLite reports as a row, is no evidence."""
    path = ProjectLayout(project).state_database
    _database(_open(opened, project)).close()
    before = path.stat().st_ino
    real = sqlite3.connect
    checks: list[str] = []

    class TransientRow(sqlite3.Connection):
        def execute(self, sql: str, *args: object) -> sqlite3.Cursor:  # type: ignore[override]
            if sql == "PRAGMA quick_check":
                checks.append(sql)
                if len(checks) == 1:
                    return super().execute("SELECT 'Page 2: read failure'")
            return super().execute(sql, *args)  # type: ignore[arg-type]

    def connecting(database: str, *args: object, **kwargs: object) -> sqlite3.Connection:
        return real(database, *args, factory=TransientRow, **kwargs)  # type: ignore[arg-type, misc]

    monkeypatch.setattr(state.sqlite3, "connect", connecting)
    opening = _open(opened, project)
    monkeypatch.undo()
    _refusal(opening, StateUnavailableReason.io_error)
    assert len(checks) == 2 and path.stat().st_ino == before


def test_an_opener_waits_while_a_reset_holds_the_open_gate(project: Path, opened: list[StateOpening]) -> None:
    """A second opener blocks on the exclusive gate, then opens once the reset lets go."""
    _database(_open(opened, project)).close()
    held = _folder_handle(project)
    fcntl.flock(held, fcntl.LOCK_EX)
    outcome: list[object] = []

    def opening_in_a_thread() -> None:
        opening = storage_registry().open(ProjectLayout(project), None, state.StateLimits(busy_timeout_s=5.0))
        outcome.append(type(opening.state))
        if isinstance(opening.state, StateDatabase):
            opening.state.close()

    thread = threading.Thread(target=opening_in_a_thread)
    try:
        thread.start()
        thread.join(0.3)
        assert thread.is_alive() and outcome == []
    finally:
        fcntl.flock(held, fcntl.LOCK_UN)
        os.close(held)
    thread.join(5.0)
    assert outcome == [StateDatabase]


def test_an_open_gate_held_past_the_busy_timeout_is_unavailable(
    project: Path, opened: list[StateOpening]
) -> None:
    _database(_open(opened, project)).close()
    held = _folder_handle(project)
    fcntl.flock(held, fcntl.LOCK_EX)
    try:
        opening = _open(opened, project)
    finally:
        os.close(held)
    _refusal(opening, StateUnavailableReason.locked)
    assert _codes(opening) == [("state.unavailable", "info")]


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_a_read_only_wal_database_with_a_changed_table_is_kept(
    project: Path, opened: list[StateOpening]
) -> None:
    """SQLite falls back to read-only and still reads WAL; the read-only file is refused before any table changes."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE staged_results (x)")
    connection.commit()
    connection.close()
    before = path.read_bytes()
    path.chmod(0o400)
    try:
        opening = _open(opened, project)
    finally:
        path.chmod(0o600)
    _refusal(opening, StateUnavailableReason.read_only)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert path.read_bytes() == before


def test_a_read_failure_behind_a_failed_check_is_unavailable_not_reset(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """quick_check's rows alone aren't evidence: the file must also read back whole through the handle."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _bad_freelist(path)
    before = path.stat().st_ino

    def failing(fd: int, size: int) -> bytes:
        raise OSError(errno.EIO, "injected read failure")

    monkeypatch.setattr(state.os, "read", failing)
    opening = _open(opened, project)
    monkeypatch.undo()
    _refusal(opening, StateUnavailableReason.io_error)
    assert _codes(opening) == [("state.unavailable", "info")]
    # The same file with its rows; only the open's switch to WAL touched its header.
    assert path.stat().st_ino == before
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT count(*) FROM filler").fetchone() == (400,)
    finally:
        connection.close()


def test_a_state_directory_through_a_link_then_dotdot_opens_where_it_resolves(
    project: Path, tmp_path: Path, opened: list[StateOpening]
) -> None:
    """FR-042: the path that passed the containment check is the path opened, so `link/..` can't land inside."""
    elsewhere = tmp_path / "elsewhere" / "a"
    elsewhere.mkdir(parents=True)
    (project / "jump").symlink_to(elsewhere)
    database = _database(_open(opened, project, project / "jump" / ".."))
    assert database.path.is_relative_to((tmp_path / "elsewhere").resolve())
    assert [entry.name for entry in project.iterdir()] == ["jump"]


def test_a_file_past_the_page_budget_skips_the_check_with_a_note(
    project: Path, opened: list[StateOpening]
) -> None:
    _database(_open(opened, project)).close()
    limits = state.StateLimits(busy_timeout_s=0.2, quick_check_max_pages=1)
    opening = _open(opened, project, limits=limits)
    _database(opening)
    assert _codes(opening) == [("state.check_skipped", "info")]


def test_a_check_that_returns_past_its_deadline_is_unavailable(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """The elapsed time is looked at again after the PRAGMA, for a scan the progress handler never stopped."""
    _database(_open(opened, project)).close()
    monkeypatch.setattr(state, "_PROGRESS_STEPS", 10**9)
    opening = _open(opened, project, limits=state.StateLimits(busy_timeout_s=0.2, quick_check_s=0.0))
    _refusal(opening, StateUnavailableReason.check_timeout)


# The second review of PR #232: a reset moves the file aside, under the exclusive gate, after a second
# diagnosis; the marker is checked again after the lock's wait; the confirmation's read is bounded.


def test_a_healthy_file_put_in_place_during_the_gate_wait_is_used_not_moved(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """Under the exclusive gate the file is diagnosed again before anything moves, so a healthy database a sync
    client put under the name while the reset waited for the gate keeps its rows and its name."""
    other = tmp_path / "other"
    other.mkdir()
    fresh = _database(_open(opened, other))
    fresh.connection.execute("INSERT INTO object_uses VALUES ('a', 'b')")
    fresh.close()
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _torn(path)
    real_flock = fcntl.flock
    swapped: list[bool] = []

    def swapping_then_locking(fd: int, operation: int) -> None:
        if operation & fcntl.LOCK_EX and not swapped:
            swapped.append(True)
            ProjectLayout(other).state_database.replace(path)
        real_flock(fd, operation)

    monkeypatch.setattr(state.fcntl, "flock", swapping_then_locking)
    opening = _open(opened, project)
    monkeypatch.undo()
    assert swapped == [True]
    assert opening.findings == ()
    assert _database(opening).connection.execute("SELECT * FROM object_uses").fetchall() == [("a", "b")]
    assert _kept_copies(path.parent) == set()


def test_a_state_subfolder_redirected_during_the_lock_wait_is_checked_against_its_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """FR-042: after the project lock's wait the subfolder is resolved again and its marker read again, so a
    subfolder that now leads to another project's is left unread, and that project's file is never moved."""
    state_dir = tmp_path / "state"
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    _database(_open(opened, two, state_dir)).close()
    _database(_open(opened, one, state_dir)).close()
    mine = ProjectLayout(one.resolve()).state_subfolder(state_dir)
    theirs = ProjectLayout(two.resolve()).state_subfolder(state_dir)
    _torn(mine / "state.sqlite")
    _torn(theirs / "state.sqlite")
    before = {entry.name: entry.read_bytes() for entry in theirs.iterdir()}
    real_take = lock_module._take

    def redirecting_then_taking(fd: int) -> None:
        if not mine.is_symlink():
            mine.rename(mine.with_name(mine.name + ".away"))
            mine.symlink_to(theirs.name)
        real_take(fd)

    monkeypatch.setattr(lock_module, "_take", redirecting_then_taking)
    opening = _open(opened, one, state_dir)
    monkeypatch.undo()
    _refusal(opening, StateUnavailableReason.foreign_project)
    assert _codes(opening) == [("state.foreign_project", "info")]
    assert {entry.name: entry.read_bytes() for entry in theirs.iterdir()} == before


def test_a_confirmation_past_its_read_cap_is_unavailable_and_kept(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """The damage confirmation reads at most `_CONFIRM_READ_MAX_BYTES`; a longer file can't be confirmed, so it
    is unavailable and stays where it is."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _bad_freelist(path)
    before = path.stat().st_ino
    monkeypatch.setattr(state, "_CONFIRM_READ_MAX_BYTES", 4096)
    opening = _open(opened, project)
    _refusal(opening, StateUnavailableReason.io_error)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert path.stat().st_ino == before and _kept_copies(path.parent) == set()


def test_a_link_put_in_place_before_the_confirmations_read_is_never_followed(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening]
) -> None:
    """The confirmation opens `state.sqlite` without following a link, so a link swapped in after the second
    check is refused on its own entry, and the file it names is never read."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _bad_freelist(path)
    elsewhere = tmp_path / "elsewhere.sqlite"
    real_rows = state._check_rows
    calls: list[int] = []

    def swapping_after_the_second_check(
        connection: sqlite3.Connection, limits: state.StateLimits
    ) -> list[tuple[str]] | None:
        rows = real_rows(connection, limits)
        calls.append(1)
        if len(calls) == 2:
            path.rename(elsewhere)
            path.symlink_to(elsewhere)
        return rows

    monkeypatch.setattr(state, "_check_rows", swapping_after_the_second_check)
    opening = _open(opened, project)
    monkeypatch.undo()
    _refusal(opening, StateUnavailableReason.io_error)
    assert _codes(opening) == [("state.unavailable", "info")]
    assert opening.findings[0].path == ".benchhand/state.sqlite"
    assert len(calls) == 2 and path.is_symlink() and _kept_copies(path.parent) == set()


@pytest.mark.parametrize("timed_out_call", [2, 4], ids=["first_confirmation", "under_the_gate"])
def test_a_confirmation_past_its_deadline_is_check_timeout_and_the_file_and_its_rows_stay(
    project: Path, monkeypatch: pytest.MonkeyPatch, opened: list[StateOpening], timed_out_call: int
) -> None:
    """FR-041: a damage confirmation whose `quick_check` ends past its deadline confirms nothing, whether it is the
    first confirmation or the one repeated under the exclusive gate; the live file keeps its name and its rows."""
    path = ProjectLayout(project).state_database
    path.parent.mkdir()
    _bad_freelist(path)
    before = path.stat().st_ino
    real_rows = state._check_rows
    calls: list[int] = []

    def timing_out_at_that_call(
        connection: sqlite3.Connection, limits: state.StateLimits
    ) -> list[tuple[str]] | None:
        calls.append(1)
        return state._TIMED_OUT if len(calls) == timed_out_call else real_rows(connection, limits)

    monkeypatch.setattr(state, "_check_rows", timing_out_at_that_call)
    opening = _open(opened, project)
    monkeypatch.undo()
    _refusal(opening, StateUnavailableReason.check_timeout)
    assert len(calls) == timed_out_call
    assert path.stat().st_ino == before and _kept_copies(path.parent) == set()
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT count(*) FROM filler").fetchone() == (400,)


# The user folders (FR-042; ledger 003-M11, 010-M5).


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home and XDG folders under tmp_path, so no platform default can name the real home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / "xdg-state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / "xdg-cache"))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    return home


def test_user_folders_default_to_the_platform_folders(user_home: Path) -> None:
    folders = state.user_folders()

    assert folders.state == platformdirs.user_state_path("benchhand")
    assert folders.cache == platformdirs.user_cache_path("benchhand")
    assert folders.state.is_relative_to(user_home)
    assert folders.cache.is_relative_to(user_home)
    assert folders.state != folders.cache


def test_user_folders_take_the_folders_the_edge_passes(user_home: Path, tmp_path: Path) -> None:
    state_dir = tmp_path / "chosen-state"
    cache_dir = tmp_path / "chosen-cache"

    assert state.user_folders(state_dir, cache_dir) == state.UserFolders(state=state_dir, cache=cache_dir)


def test_user_folders_pass_each_folder_alone(user_home: Path, tmp_path: Path) -> None:
    chosen = tmp_path / "chosen"

    only_state = state.user_folders(state_dir=chosen)
    only_cache = state.user_folders(cache_dir=chosen)

    assert only_state.state == chosen
    assert only_state.cache == platformdirs.user_cache_path("benchhand")
    assert only_cache.state == platformdirs.user_state_path("benchhand")
    assert only_cache.cache == chosen


def test_user_folders_read_no_environment_variable_of_their_own(
    user_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BENCHHAND_STATE_DIR", str(tmp_path / "from-env-state"))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(tmp_path / "from-env-cache"))

    folders = state.user_folders()

    assert folders.state == platformdirs.user_state_path("benchhand")
    assert folders.cache == platformdirs.user_cache_path("benchhand")


def test_user_folders_name_the_folders_without_creating_them(user_home: Path) -> None:
    state.user_folders()

    assert list(user_home.iterdir()) == []
