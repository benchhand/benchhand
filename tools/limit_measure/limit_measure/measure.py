# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The measurements: what a record copy holds against the record bounds, the cost of each bound met at its limit,
and the time a job start holds the journal's writer. Each one calls the production code."""

from __future__ import annotations

import json
import os
import statistics
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import yaml
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry
from benchhand_core.flow.definition import LoadIssue
from benchhand_core.flow.limits import DEFAULT_LIMITS, bounded_excerpt, capped, file_bound
from benchhand_core.jobs.journal import JobJournal, JobsStateDatabase
from benchhand_core.middleware.parse import MAX_ARGUMENTS_BYTES, MAX_ARGUMENTS_DEPTH, parse_arguments
from benchhand_core.record.formats import MAX_TEXT_BYTES, MAX_YAML_DEPTH

YAML_SUFFIXES = frozenset({".yaml", ".yml"})
TEXT_SUFFIXES = YAML_SUFFIXES | {".md", ".csv", ".celpolicy", ".json"}
REPEATS = 3
"""Each timed bound is run this many times and the best time is kept."""
STARTS = 300
"""How many starts the journal measurement times."""
CONTRACT = files("benchhand_contracts") / "schemas" / "jobs" / "job.schema.json"


@dataclass(frozen=True)
class RecordScan:
    """What a record copy holds, against the bounds a record read keeps."""

    files: int
    total_bytes: int
    largest_file_bytes: int
    yaml_files: int
    unparsed_yaml_files: int
    max_yaml_depth: int
    max_aliases: int
    max_line_chars: int
    max_csv_lines: int
    max_folder_entries: int


def _yaml_shape(text: str) -> tuple[int, int] | None:
    """The deepest nesting and the alias count of one YAML text, or None when it doesn't parse. A collection at
    the top is level 1."""
    depth = deepest = aliases = 0
    try:
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.CollectionStartEvent):
                depth += 1
                deepest = max(deepest, depth)
            elif isinstance(event, yaml.CollectionEndEvent):
                depth -= 1
            elif isinstance(event, yaml.AliasEvent):
                aliases += 1
    except yaml.YAMLError:
        return None
    return deepest, aliases


def scan_record(root: Path) -> RecordScan:
    """Walk `root` without following a link, and measure each regular file."""
    counts: dict[str, int] = dict.fromkeys(
        ("files", "bytes", "largest", "yaml", "unparsed", "depth", "aliases", "line", "csv", "folder"), 0
    )
    for folder, names, filenames in os.walk(root):
        counts["folder"] = max(counts["folder"], len(names) + len(filenames))
        for name in filenames:
            path = Path(folder, name)
            if path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
            counts["files"] += 1
            counts["bytes"] += size
            counts["largest"] = max(counts["largest"], size)
            if path.suffix in TEXT_SUFFIXES:
                _scan_text(path, counts)
    return RecordScan(*counts.values())


def _scan_text(path: Path, counts: dict[str, int]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    counts["line"] = max(counts["line"], max(map(len, lines), default=0))
    if path.suffix == ".csv":
        counts["csv"] = max(counts["csv"], len(lines))
    if path.suffix in YAML_SUFFIXES:
        counts["yaml"] += 1
        shape = _yaml_shape(text)
        if shape is None:
            counts["unparsed"] += 1
        else:
            counts["depth"] = max(counts["depth"], shape[0])
            counts["aliases"] = max(counts["aliases"], shape[1])


def best_ms(action: Callable[[], object]) -> float:
    """The best wall time of `REPEATS` runs of `action`, in milliseconds."""
    times = []
    for _ in range(REPEATS):
        started = time.perf_counter()
        action()
        times.append((time.perf_counter() - started) * 1000)
    return min(times)


def flow_bounds() -> dict[str, float]:
    """The flow loader's own bound checks, each met at its limit: the milliseconds it takes."""
    row = "- id: gate-0000000\n  needs: [a, b]\n"
    at_cap = (row * (MAX_TEXT_BYTES // len(row))).encode()
    one_mib = (row * ((1 << 20) // len(row))).encode()
    nested = ("[" * MAX_YAML_DEPTH + "]" * MAX_YAML_DEPTH).encode()
    issue = LoadIssue("flow.load.example", "flow.yaml", "", 1, 1, None, "", "an issue")
    many = tuple(issue for _ in range(10_000))
    line = LoadIssue("flow.load.example", "flow.yaml", "", 1, 500_000, "x" * 1_000_000, "", "an issue")
    return {
        "file_bound, a file of 4 MiB (the cap)": best_ms(lambda: file_bound("flow.yaml", at_cap)),
        "file_bound, a file of 1 MiB (spec 001's earlier cap)": best_ms(
            lambda: file_bound("flow.yaml", one_mib)
        ),
        "file_bound, 64 levels (the depth bound)": best_ms(lambda: file_bound("flow.yaml", nested)),
        "capped, 10,000 issues to 100": best_ms(lambda: capped(many, "flow.yaml", DEFAULT_LIMITS)),
        "bounded_excerpt, a 1 MB line to 200 characters": best_ms(
            lambda: bounded_excerpt(line, DEFAULT_LIMITS)
        ),
    }


def chain_arguments() -> dict[str, float]:
    """`parse_arguments` at the chain's byte bound and its depth bound: the milliseconds it takes."""
    padding = "x" * (MAX_ARGUMENTS_BYTES - 20)
    flat = json.dumps({"a": padding}).encode()
    deep = b'{"a":' * (MAX_ARGUMENTS_DEPTH - 1) + b"{}" + b"}" * (MAX_ARGUMENTS_DEPTH - 1)
    return {
        f"parse_arguments, {len(flat):,} bytes (the byte bound is {MAX_ARGUMENTS_BYTES:,})": best_ms(
            lambda: parse_arguments(flat)
        ),
        f"parse_arguments, {MAX_ARGUMENTS_DEPTH} levels (the depth bound)": best_ms(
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


def journal_start_ms(starts: int = STARTS) -> list[float]:
    """The milliseconds that each of `starts` start transactions holds the journal's writer, from `BEGIN
    IMMEDIATE` to the commit, on a new project folder. This is what `jobs.writer_hold_ms` bounds."""
    held: list[float] = []
    with tempfile.TemporaryDirectory(prefix="limit-measure-") as folder:
        journal = JobJournal(JobsStateDatabase(Path(folder)))
        try:
            for number in range(starts):
                entry = _entry(number)
                started = time.perf_counter()
                with journal.start() as transaction:
                    transaction.insert_queued(entry)
                held.append((time.perf_counter() - started) * 1000)
        finally:
            journal.close()
    return held


def summary(values: list[float]) -> str:
    """The median, the 95th percentile and the largest of `values`, in milliseconds."""
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return f"median {statistics.median(ordered):.2f} ms, p95 {p95:.2f} ms, max {ordered[-1]:.2f} ms over {len(ordered)}"
