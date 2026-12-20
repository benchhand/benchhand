# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The run: the synthetic tools on a record copy, then the checks. It prints counts, digests and times, never a
file name or a value from the record (constitution X)."""

from __future__ import annotations

import json
import statistics
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.digest import arguments_digest, file_sha256
from benchhand_core.middleware.findings import VALIDATION_ARGUMENT_INVALID

from .checks import audit_problems, content_probes, envelope_problems, tree_digest
from .synthetic import READ, WRITE, Bench, arguments

RECORD_FOLDER = "hw"
OVERHEAD_CALLS = 200
OVERHEAD_GOAL_MS = 10.0
"""The plan's goal for the chain's overhead per call (plan.md, Performance Goals): an estimate, reported and never
a failure."""
ARGUMENT_BYTES = 10_000
MAX_INPUT_BYTES = 1 << 20


@dataclass(frozen=True)
class Overhead:
    tool: str
    argument_bytes: int
    calls: int
    median_ms: float
    p95_ms: float


@dataclass(frozen=True)
class Report:
    record_files: int
    record_digest: str
    unchanged_after_read: bool
    unchanged_after_write: bool
    envelope_count: int
    audit_lines: int
    overheads: list[Overhead]
    problems: list[str]


def first_record_input(record: Path) -> str:
    """The first regular file directly under the record folder, by name, up to 1 MiB, as a project-relative path."""
    for path in sorted(record.iterdir()):
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_INPUT_BYTES:
            return path.relative_to(record.parent).as_posix()
    raise SystemExit("the record folder holds no regular file of 1 MiB or less for the read tool to read")


def padded(marker: str) -> bytes:
    """Arguments just under ``ARGUMENT_BYTES`` that the input contract accepts."""
    points: list[dict[str, Any]] = []
    while len(json.dumps(arguments(marker, points=points))) < ARGUMENT_BYTES - 60:
        index = len(points)
        points.append({"x": index, "y": index * 2, "label": f"p{index:04d}"})
    return json.dumps(arguments(marker, points=points)).encode()


def measure(
    bench: Bench, tool: str, raw: bytes, calls: int
) -> tuple[Overhead, list[tuple[str, dict[str, Any]]]]:
    """Time ``calls`` of ``tool`` on ``raw``; the overhead of each is its time less its body's, the audit append
    included. Returns the overhead and each call's id and envelope."""
    first = bench.context()  # the first call creates and prunes the audit folder, so it isn't timed
    results: list[tuple[str, dict[str, Any]]] = [
        (first.call_id, bench.chain.call(tool, raw, first).to_wire())
    ]
    bench.body_seconds.clear()
    totals: list[float] = []
    for _ in range(calls):
        context = bench.context()
        started = time.perf_counter()
        result = bench.chain.call(tool, raw, context)
        totals.append(time.perf_counter() - started)
        results.append((context.call_id, result.to_wire()))
    overheads = sorted((t - b) * 1000 for t, b in zip(totals, bench.body_seconds, strict=True))
    figures = Overhead(tool, len(raw), calls, statistics.median(overheads), overheads[int(calls * 0.95) - 1])
    return figures, results


def call_problems(
    sent: dict[str, dict[str, Any]], expected: dict[str, dict[str, Any]], input_path: str, input_digest: str
) -> list[str]:
    """Each call whose envelope isn't the result it should be: its status, its finding codes, and for a read that
    passed validation the one input it read, by path and digest."""
    problems: list[str] = []
    for call_id, wire in sent.items():
        want = expected[call_id]
        codes = [finding.get("code") for finding in wire.get("findings", [])]
        if wire.get("status") != want["status"] or codes != want["finding_codes"]:
            problems.append(
                f"{call_id} answered {wire.get('status')} with {len(codes)} finding(s), not as expected"
            )
        if want["tool"] == READ and want["status"] == EnvelopeStatus.ok.value:
            inputs = (wire.get("provenance") or {}).get("inputs")
            if inputs != [{"path": input_path, "sha256": input_digest}]:
                problems.append(f"{call_id}: the stamp doesn't name the one input the read tool read")
    return problems


def inside(path: Path, folder: Path) -> bool:
    """Whether ``path``, or the nearest of its parents that exists, is ``folder`` or under it. Compared by file
    identity after resolving links, so another spelling of the same folder (a case-insensitive volume, a link to the
    folder or to a folder in it) is still inside."""
    existing = path.resolve()
    while not existing.exists():
        existing = existing.parent
    return any(candidate.samefile(folder) for candidate in (existing, *existing.parents))


def run(record_copy: Path, out: Path, calls: int = OVERHEAD_CALLS) -> Report:
    """Run the tools on ``record_copy`` (a project folder holding ``hw/``), write the envelopes and the audit lines
    under ``out``, and check them."""
    record = record_copy / RECORD_FOLDER
    if not record.is_dir():
        raise SystemExit(f"{record_copy} holds no {RECORD_FOLDER}/ folder")
    if (record_copy / AUDIT_PATH).exists():
        raise SystemExit(
            f"{record_copy} already holds an audit from an earlier run; use a fresh copy of the record"
        )
    out = out.resolve()  # the guard and every write below use this one path
    if inside(out, record_copy):
        raise SystemExit("--out is inside the record copy; choose a folder outside it")
    if out.exists() and any(out.iterdir()):
        raise SystemExit("--out already holds files; choose a new or empty folder")
    out.mkdir(parents=True, exist_ok=True)
    before, files = tree_digest(record)
    input_path = first_record_input(record)
    input_digest = file_sha256(record_copy / input_path)
    marker = uuid.uuid4().hex
    bench = Bench(record_copy, input_path)
    sent: dict[str, dict[str, Any]] = {}
    expected: dict[str, dict[str, Any]] = {}

    def called(tool: str, raw: bytes, call_id: str, wire: dict[str, Any], malformed: bool = False) -> None:
        sent[call_id] = wire
        expected[call_id] = {
            "tool": tool,
            "status": (EnvelopeStatus.error if malformed else EnvelopeStatus.ok).value,
            "finding_codes": [VALIDATION_ARGUMENT_INVALID] if malformed else [],
            "arguments_sha256": None if malformed else arguments_digest(json.loads(raw), None),
        }

    checked = [
        (READ, json.dumps(arguments(marker)).encode(), False),
        (READ, json.dumps({"kind": "synthetic/sweep", "arguments": [marker]}).encode(), True),
    ]
    for tool, raw, malformed in checked:
        context = bench.context()
        called(tool, raw, context.call_id, bench.chain.call(tool, raw, context).to_wire(), malformed)
    read_raw = padded(marker)
    read_overhead, read_results = measure(bench, READ, read_raw, calls)
    for call_id, wire in read_results:
        called(READ, read_raw, call_id, wire)
    after_read, _ = tree_digest(record)
    write_one = json.dumps(arguments(marker)).encode()
    context = bench.context()
    called(WRITE, write_one, context.call_id, bench.chain.call(WRITE, write_one, context).to_wire())
    write_raw = padded(marker)
    write_overhead, write_results = measure(bench, WRITE, write_raw, calls)
    for call_id, wire in write_results:
        called(WRITE, write_raw, call_id, wire)
    after_all, _ = tree_digest(record)
    problems = call_problems(sent, expected, input_path, input_digest)
    for index, (call_id, wire) in enumerate(sent.items()):
        (out / f"envelope-{index:04d}.json").write_text(json.dumps(wire, sort_keys=True), encoding="utf-8")
        problems += envelope_problems(call_id, wire)
    lines = [
        line
        for path in sorted((record_copy / AUDIT_PATH).iterdir())
        for line in path.read_text("utf-8").splitlines()
    ]
    (out / "audit.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    forbidden = [marker, *content_probes((record_copy / input_path).read_bytes())]
    problems += audit_problems(lines, sent, forbidden, expected)
    return Report(
        files,
        before,
        after_read == before,
        after_all == before,
        len(sent),
        len(lines),
        [read_overhead, write_overhead],
        problems,
    )
