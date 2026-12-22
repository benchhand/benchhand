# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The preflight estimate of a kernel tool's work (spec 011, FR-011; spec 016, FR-034 to FR-038, FR-030).

A ``sync-or-job`` tool decides before it sends anything, from its own estimate of the work: over the 30 s long-call
threshold it runs as a job, and otherwise in the call. A ``sync`` tool's work must stay under 30 s. No job service
runs yet (bhn-3ca0.1), so a kernel call estimated over the threshold is refused with ``kernel.job_required`` and
nothing is sent: it is never run in the call.

The estimate is from file sizes, never their content (each STEP file's size on disk), and from counts the request
holds: the pairs an interference checks and the formats an export writes. Its rates are deliberately low figures for
OCCT on one core, so a long call is refused rather than run past the hosts' 60 s timeouts:

- reading a STEP file, ``READ_BYTES_PER_S``;
- the operation over what was read: a section or a mass properties pass (``PASS_BYTES_PER_S``), a static inspection
  with its strict Boolean check (``CHECK_BYTES_PER_S``), and an export's tessellation and writes for each format
  (``MESH_BYTES_PER_S``);
- one Boolean common per interference pair, ``PAIR_S`` and the two placed shapes' bytes at ``PAIR_BYTES_PER_S``. An
  interference of every pair of ``n`` occurrences checks ``n (n - 1) / 2`` pairs;
- the host's own hashing of a sealed version's files as it verifies them, ``HASH_BYTES_PER_S``.

The decision comes before the work it weighs: a sealed version decides before its bundle is verified
(``kernel.versions.Preflight``; its record snapshot's reader still hashes first, a known gap v8 removes with the
seal), and a STEP query before the file is read, or as soon as a file that grows while it is read passes the
threshold. A call under the threshold still runs within it: ``kernel.link`` waits for the provider until the body
deadline, ``CLEANUP_RESERVE_S`` short of the 30 s since the call began, and gives the cancel the rest."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from benchhand_contracts import Finding

from benchhand_core.record.finding import Severity

__all__ = [
    "JOB_REQUIRED",
    "LONG_CALL_S",
    "hash_seconds",
    "interference_seconds",
    "job_required",
    "pass_seconds",
    "step_bytes",
]

JOB_REQUIRED = "kernel.job_required"
LONG_CALL_S = 30.0
"""Spec 011 FR-011's long-call threshold: ADR-0018's 30 s of wall time."""
READ_BYTES_PER_S = 10e6
PASS_BYTES_PER_S = 20e6
CHECK_BYTES_PER_S = 5e6
MESH_BYTES_PER_S = 4e6
PAIR_S = 0.005
PAIR_BYTES_PER_S = 10e6
HASH_BYTES_PER_S = 100e6
RATES = {"measure": PASS_BYTES_PER_S, "section": PASS_BYTES_PER_S, "mass_props": PASS_BYTES_PER_S}
RATES |= {"inspect": CHECK_BYTES_PER_S, "step_query": CHECK_BYTES_PER_S, "export": MESH_BYTES_PER_S}


def step_bytes(path: Path) -> int:
    """The size of the file at ``path``, 0 when it can't be stat'ed: the provider gives a missing file its finding."""
    try:
        return os.stat(path).st_size
    except OSError:
        return 0


def hash_seconds(size: int) -> float:
    """The seconds of hashing ``size`` bytes from disk."""
    return size / HASH_BYTES_PER_S


def pass_seconds(operation: str, sizes: Iterable[int], passes: int = 1) -> float:
    """The seconds of reading files of ``sizes`` bytes and ``passes`` of ``operation`` over them."""
    total = sum(sizes)
    return total / READ_BYTES_PER_S + passes * total / RATES[operation]


def interference_seconds(
    part_bytes: Mapping[str, int],
    occurrences: Mapping[str, str],
    pairs: Sequence[tuple[str, str]] | None,
) -> float:
    """The seconds of an interference of ``occurrences`` (each occurrence's part) over ``pairs``, or every pair. Each
    part is read once; each pair is one Boolean common of its two placed shapes."""
    sizes = {name: part_bytes.get(pn, 0) for name, pn in occurrences.items()}
    read = sum(part_bytes.get(pn, 0) for pn in set(occurrences.values())) / READ_BYTES_PER_S
    if pairs is None:
        count = len(sizes) * (len(sizes) - 1) // 2
        paired = (len(sizes) - 1) * sum(sizes.values()) if sizes else 0
    else:
        count = len(pairs)
        paired = sum(sizes.get(a, 0) + sizes.get(b, 0) for a, b in pairs)
    return read + count * PAIR_S + paired / PAIR_BYTES_PER_S


def job_required(tool: str, seconds: float) -> Finding | None:
    """The ``kernel.job_required`` refusal of a call estimated at ``seconds``, or None under the threshold."""
    if seconds <= LONG_CALL_S:
        return None
    message = (
        f"{tool} is estimated to take {seconds:.0f} s, over the {LONG_CALL_S:.0f} s a call may run, so it runs only "
        "as a job, and no job service runs yet"
    )
    return Finding.model_validate(
        {
            "code": JOB_REQUIRED,
            "severity": Severity.error,
            "subject": tool,
            "message": message,
            "action": "Name fewer parts, pairs or formats, so the call fits in the threshold; nothing was sent.",
        }
    )
