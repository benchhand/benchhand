# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The measurements: what a record copy holds against the record bounds, the cost of each bound met at its limit,
and the time a job start holds the journal's writer. Each one calls the production code."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import statistics
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import yaml
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry
from benchhand_core.flow.definition import LoadIssue
from benchhand_core.flow.limits import DEFAULT_LIMITS, bounded_excerpt, capped, over_byte_bound
from benchhand_core.jobs import journal as journal_module
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.journal import JobJournal
from benchhand_core.middleware.parse import MAX_ARGUMENTS_BYTES, MAX_ARGUMENTS_DEPTH, parse_arguments
from benchhand_core.project.toml import parse_toml
from benchhand_core.recheck.git import GitRefusal, RecheckGit
from benchhand_core.record import documents, formats
from benchhand_core.record.formats import MAX_TEXT_BYTES, MAX_YAML_DEPTH

YAML_SUFFIXES = frozenset({".yaml", ".yml"})
TEXT_SUFFIXES = YAML_SUFFIXES | {".md", ".csv", ".cel.toml", ".json"}
REPEATS = 3
"""Each timed bound is run this many times and the best time is kept."""
STARTS = 300
"""How many starts the journal measurement times."""
CONTRACT = files("benchhand_contracts") / "schemas" / "jobs" / "job.schema.json"


@dataclass(frozen=True)
class RecordScan:
    """What a record copy holds, against the bounds a record read keeps. The YAML depth and alias counts and the
    CSV row count come from the production readers of `record.formats`. The YAML figures are node composition
    only: production's duplicate-key check is not run, so a file counted as composing may still be refused.
    `refused_csv_files` counts CSV files the reader refused, which are not counted in `max_csv_rows`. The scan
    applies no row cutoff; production refuses a CSV past `MAX_CSV_ROWS` (100,000)."""

    files: int
    total_bytes: int
    largest_file_bytes: int
    yaml_files: int
    unparsed_yaml_files: int
    max_yaml_depth: int
    max_aliases: int
    max_line_chars: int
    max_csv_rows: int
    refused_csv_files: int
    max_folder_entries: int


def _yaml_shape(text: str) -> tuple[int, int] | None:
    """The deepest nesting and the alias uses of one YAML text as `record.formats`' bounded loader counts them
    (an alias counts once plus the aliases of the node it names, and adds that node's depth), or None when the
    loader refuses the text: invalid, an undefined alias, or past a bound. A collection at the top is level 1."""
    try:
        loader = formats._bounded_loader(text)  # noqa: SLF001 - the production loader, which holds the counts
    except formats.FormatError:
        return None
    try:
        loader.get_single_node()
        heights = [height for height, _ in loader.composed.values()]
        return max(heights, default=0), loader.alias_uses
    except (formats.FormatError, yaml.YAMLError, ValueError, RecursionError):
        return None
    finally:
        loader.dispose()


def csv_data_rows(text: str) -> int | None:
    """The data rows of one CSV text as production counts them: the records `record.formats` reads, less the
    header (the first record), and a blank line is no row. A quoted cell may span lines. None when the CSV
    reader refuses the text."""
    records = formats._csv_records(io.StringIO(text, newline=""))  # noqa: SLF001
    try:
        next(records, None)
        return sum(1 for _, cells in records if cells)
    except formats.FormatError:
        return None


def scan_record(root: Path, folders: tuple[str, ...] | None = None) -> RecordScan:
    """Walk `root`, or its `folders` that exist, without following a link, and measure each regular file."""
    counts: dict[str, int] = dict.fromkeys(
        (
            "files",
            "bytes",
            "largest",
            "yaml",
            "unparsed",
            "depth",
            "aliases",
            "line",
            "csv",
            "refused",
            "folder",
        ),
        0,
    )
    tops = [root] if folders is None else [root / name for name in folders if (root / name).is_dir()]
    for top in tops:
        for path in _regular_files(top, counts):
            size = path.stat().st_size
            counts["files"] += 1
            counts["bytes"] += size
            counts["largest"] = max(counts["largest"], size)
            if path.suffix in TEXT_SUFFIXES:
                _scan_text(path, counts)
    return RecordScan(*counts.values())


def _regular_files(top: Path, counts: dict[str, int]) -> Iterator[Path]:
    """The regular files below `top` that are not links, noting the most entries of one folder in `counts`."""
    for folder, names, filenames in os.walk(top):
        counts["folder"] = max(counts["folder"], len(names) + len(filenames))
        for name in filenames:
            path = Path(folder, name)
            if not path.is_symlink() and path.is_file():
                yield path


def _scan_text(path: Path, counts: dict[str, int]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    counts["line"] = max(counts["line"], max(map(len, lines), default=0))
    if path.suffix == ".csv":
        rows = csv_data_rows(text)
        if rows is None:
            counts["refused"] += 1  # the reader refused it: not zero rows
        else:
            counts["csv"] = max(counts["csv"], rows)
    if path.suffix in YAML_SUFFIXES:
        counts["yaml"] += 1
        shape = _yaml_shape(text)
        if shape is None:
            counts["unparsed"] += 1
        else:
            counts["depth"] = max(counts["depth"], shape[0])
            counts["aliases"] = max(counts["aliases"], shape[1])


@dataclass(frozen=True)
class RecheckSet:
    """The files recheck would pin from HEAD's tree under `design/`: how many, their bytes and the largest, the
    time `RecheckGit.capture_committed` took, or the reason there are none to report."""

    files: int
    total_bytes: int
    largest_file_bytes: int
    capture_ms: float
    note: str


def recheck_set(project: Path) -> RecheckSet:
    """The record files recheck counts against its bounds: `design/` in HEAD's tree, listed by the production
    `RecheckGit.capture_committed` (the committed capture; the staged one runs `git write-tree`, which writes
    objects into the copy). A project that isn't a Git repository, or has no HEAD, gives the reason."""
    if not (project / ".git").exists():
        return RecheckSet(0, 0, 0, 0.0, "not a Git repository, so recheck has no tree to list")
    started = time.perf_counter()
    snapshot = RecheckGit(project).capture_committed(documents.DESIGN)
    elapsed = (time.perf_counter() - started) * 1000
    if isinstance(snapshot, GitRefusal):
        return RecheckSet(0, 0, 0, elapsed, f"refused: {snapshot.code}")
    sizes = [file.size for file in snapshot.files]
    return RecheckSet(len(sizes), sum(sizes), max(sizes, default=0), elapsed, "")


def observed(action: Callable[[], object]) -> str:
    """The wall time of each of `REPEATS` runs of `action`: their smallest and largest, in milliseconds, as
    observed. Nothing here bounds what another run takes."""
    times = []
    for _ in range(REPEATS):
        started = time.perf_counter()
        action()
        times.append((time.perf_counter() - started) * 1000)
    return f"{min(times):.2f} to {max(times):.2f} ms over {REPEATS} runs"


def file_bound(name: str, raw: bytes) -> object:
    """The bound check the flow loader runs on flow.toml's bytes: the text-read cap, then the parse, which is where a
    file nested too deep or not TOML is refused (`flow/loader.py`)."""
    return over_byte_bound(name) if len(raw) > MAX_TEXT_BYTES else parse_toml(name, raw.decode("utf-8"))


def flow_bounds() -> dict[str, str]:
    """The flow loader's own bound checks on synthetic input, named with the input's exact size: the times
    observed."""
    row = '[[stages]]\nid = "s000000"\ntitle = "S"\nguides = {}\noutputs = []\n\n'
    at_cap = (row * (MAX_TEXT_BYTES // len(row))).encode()
    one_mib = (row * ((1 << 20) // len(row))).encode()
    nested = ("a = " + "[" * MAX_YAML_DEPTH + "]" * MAX_YAML_DEPTH).encode()
    issue = LoadIssue("flow.load.example", "flow.toml", "", 1, 1, None, "", "an issue")
    many = tuple(issue for _ in range(10_000))
    line = LoadIssue("flow.load.example", "flow.toml", "", 1, 500_000, "x" * 1_000_000, "", "an issue")
    return {
        f"file_bound, a repeated flow-shaped sequence of {len(at_cap):,} bytes (the cap is {MAX_TEXT_BYTES:,})": observed(
            lambda: file_bound("flow.toml", at_cap)
        ),
        f"file_bound, the same sequence at {len(one_mib):,} bytes": observed(
            lambda: file_bound("flow.toml", one_mib)
        ),
        f"file_bound, {MAX_YAML_DEPTH} nested levels in {len(nested)} bytes": observed(
            lambda: file_bound("flow.toml", nested)
        ),
        f"capped, {len(many):,} issues to {DEFAULT_LIMITS.max_issues}": observed(
            lambda: capped(many, "flow.toml", DEFAULT_LIMITS)
        ),
        f"bounded_excerpt, a line of {len(line.excerpt or ''):,} characters to {DEFAULT_LIMITS.excerpt_max_chars}": observed(
            lambda: bounded_excerpt(line, DEFAULT_LIMITS)
        ),
    }


def shipped_flows() -> dict[str, str]:
    """`file_bound` on each flow the package ships, read from its data folder: the exact size and the times
    observed. This times the shipped flows themselves, not a figure scaled from synthetic input."""
    folder = files("benchhand_core") / "flow" / "data"
    shipped = {}
    for name in ("flow.toml",):
        shipped.update(_shipped_flow(name, (folder / name).read_bytes()))
    return shipped


def _shipped_flow(name: str, raw: bytes) -> dict[str, str]:
    return {f"file_bound, shipped {name}, {len(raw):,} bytes": observed(lambda: file_bound(name, raw))}


def chain_arguments() -> dict[str, str]:
    """`parse_arguments` at the chain's byte bound and its depth bound: the times observed."""
    padding = "x" * (MAX_ARGUMENTS_BYTES - 20)
    flat = json.dumps({"a": padding}).encode()
    deep = b'{"a":' * (MAX_ARGUMENTS_DEPTH - 1) + b"{}" + b"}" * (MAX_ARGUMENTS_DEPTH - 1)
    return {
        f"parse_arguments, {len(flat):,} bytes (the byte bound is {MAX_ARGUMENTS_BYTES:,})": observed(
            lambda: parse_arguments(flat)
        ),
        f"parse_arguments, {MAX_ARGUMENTS_DEPTH} levels in {len(deep)} bytes": observed(
            lambda: parse_arguments(deep)
        ),
    }


def _entry(number: int) -> JobJournalEntry:
    example = json.loads(CONTRACT.read_text())["$defs"]["JobJournalEntry"]["examples"][0]
    fields = example | {
        "jobId": f"meas{number:08d}",
        "idempotencyKey": None,
        "status": "queued",
        "resultPath": None,
        "resultSha256": None,
        "exitCode": None,
        "finishedAt": None,
        "process": None,
        "startedAt": None,
    }
    return JobJournalEntry.model_validate(fields)


@dataclass
class JournalRun:
    """What the journal measurement saw. `holds_ms` is each start's instrumented `_Hold` interval: from the
    journal's own `_Hold` creation (right after `BEGIN IMMEDIATE`) to its release (right after the commit). `began_in_transaction`
    and `ended_outside_transaction` record, for each hold, that the connection was inside the transaction when
    the hold began and outside it when the hold ended. `committed_rows` is the count of rows a separate
    connection reads afterwards."""

    holds_ms: list[float]
    began_in_transaction: list[bool]
    ended_outside_transaction: list[bool]
    committed_rows: int


def journal_holds(starts: int = STARTS, inside: Callable[[], object] | None = None) -> JournalRun:
    """Time `starts` start transactions on a new project folder by the journal's own hold boundaries. The
    journal's `_Hold` is the object that `jobs.writer_hold_ms` governs: it is made after `BEGIN IMMEDIATE` and
    released after the COMMIT. The measurement wraps that class, for the run only, and changes no production
    code. A hold released while its transaction is still open (a rollback follows) shows as False in
    `ended_outside_transaction`. `inside` runs inside each transaction block. Each entry is built before
    `start()`, so reading and validating the fixture is outside the timed interval."""
    entries = [_entry(number) for number in range(starts)]
    run = JournalRun([], [], [], 0)
    original = journal_module._Hold  # noqa: SLF001

    class TimedHold(original):  # type: ignore[misc, valid-type]
        def __init__(self, connection: sqlite3.Connection, hold_ms: int) -> None:
            super().__init__(connection, hold_ms)
            self._timed_connection = connection
            self._began = time.perf_counter()
            self._open = True
            run.began_in_transaction.append(connection.in_transaction)

        def release(self) -> None:
            super().release()
            if self._open:
                self._open = False
                run.holds_ms.append((time.perf_counter() - self._began) * 1000)
                run.ended_outside_transaction.append(not self._timed_connection.in_transaction)

    journal_module._Hold = TimedHold  # noqa: SLF001
    try:
        with tempfile.TemporaryDirectory(prefix="limit-measure-") as folder:
            journal = JobJournal(JobsDatabaseFile(Path(folder)))
            try:
                for entry in entries:
                    with journal.start() as transaction:
                        transaction.insert_queued(entry)
                        if inside is not None:
                            inside()
                run.committed_rows = _committed_rows(journal, starts)
            finally:
                journal.close()
    finally:
        journal_module._Hold = original  # noqa: SLF001
    return run


def _committed_rows(journal: JobJournal, starts: int) -> int:
    """How many of the `starts` jobs the journal reads back as a committed row."""
    return sum(journal.reread(f"meas{number:08d}") is not None for number in range(starts))


def summary(values: list[float]) -> str:
    """The median, the 95th percentile and the largest of `values`, in milliseconds."""
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return f"median {statistics.median(ordered):.2f} ms, p95 {p95:.2f} ms, max {ordered[-1]:.2f} ms over {len(ordered)}"
