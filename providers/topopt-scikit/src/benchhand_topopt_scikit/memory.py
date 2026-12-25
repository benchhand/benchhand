# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's memory limit, and the three ways it is held (ADR-0026: bounded resources on honest input).

A valid mesh within the caps of ``mesh.py`` must not run the machine out of memory, but a direct solve's fill
can't be bounded exactly ahead of time. So the limit, ``MEMORY_LIMIT_BYTES``, is held three ways, and each gives
the same finding (``provider.OUT_OF_MEMORY``):

- **The estimate**, before the run starts: :func:`estimated_peak_bytes` from the mesh's element and node counts.
  A request whose estimate is over the limit is refused without a solve.
- **The watchdog**, while the run goes on: the run is a child process (``solve.py``), and the provider reads its
  resident memory every ``solve.POLL_SECONDS`` (:func:`resident_bytes`, from ``/proc`` or ``ps``) and kills it
  past the limit. macOS accepts ``RLIMIT_DATA`` but doesn't enforce it, so there the watchdog is the bound.
- **The process limit**: ``__main__`` and the child cap their data segment, ``RLIMIT_DATA``, at the limit
  (:func:`limit_memory`). It covers the heap and every private anonymous mapping numpy, scipy and SuperLU make,
  and Linux enforces it for mappings since 4.7: an allocation past it raises ``MemoryError`` in the run. A limit
  already set lower is kept. Where macOS refuses the limit, the provider starts without it.
"""

from __future__ import annotations

import math
import os
import resource
import shutil
import subprocess
import sys
from pathlib import Path

MEMORY_LIMIT_BYTES = 4 * 1024**3
"""The provider's memory limit: above the 3.2 GiB the estimate gives any mesh within the caps of ``mesh.py``, and
under the 8 GiB of a small machine."""

BASE_BYTES = 256 * 1024**2
"""What the run takes before its mesh: the interpreter, numpy, scipy, numba and scikit-topt, measured at 190 MiB."""
BYTES_PER_ELEMENT_POWER = 600
"""The solve's bytes per element to the power 4/3, the growth of a direct solve's fill on a 3D mesh. Measured on
blocks of 5 mm cubes split into six tetrahedra each, from 16,464 to 196,608 elements, as cubes, slabs and beams:
at most 529, so 600 holds a margin of 13 %. At about 97,000 elements a cube peaks at 2.7 GiB, a slab at 1.6 GiB."""
BYTES_PER_NODE_POWER = 5600
"""The same for the nodes to the power 4/3, measured at most 5,060 on the same blocks. A mesh with more nodes per
element is thinner and fills less, so each count bounds the fill alone, and the estimate takes the smaller."""
FILTER_BYTES_PER_PAIR = 32
"""The density filter's bytes per neighbour pair, measured at 28 to 33. The estimate holds room for
``MAX_FILTER_PAIRS`` of them, since scipy counts them only once scikit-topt is loaded (``run.Filter``)."""
MAX_FILTER_PAIRS = 10_000_000
"""The most neighbour pairs the density filter may hold (``run.Filter``): 100 per element at the element cap."""


def estimated_peak_bytes(elements: int, nodes: int) -> int:
    """The most memory a run on a mesh of ``elements`` tetrahedra and ``nodes`` nodes is estimated to take."""
    solve = min(BYTES_PER_ELEMENT_POWER * elements ** (4 / 3), BYTES_PER_NODE_POWER * nodes ** (4 / 3))
    return BASE_BYTES + math.ceil(solve) + FILTER_BYTES_PER_PAIR * MAX_FILTER_PAIRS


def limit_memory(limit: int = MEMORY_LIMIT_BYTES) -> None:
    """Cap this process's data segment at ``limit`` bytes, or keep a lower cap already set."""
    soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
    capped = [value for value in (soft, hard, limit) if value != resource.RLIM_INFINITY]
    wanted = min(capped)
    try:
        resource.setrlimit(resource.RLIMIT_DATA, (wanted, hard))
    except ValueError:
        # macOS refuses some data-segment limits outright and enforces none, so there the watchdog is the bound.
        if sys.platform != "darwin":
            raise


PS_SECONDS = 5.0
"""How long one ``ps`` may take to answer."""


def _from_proc(pid: int) -> int | None:
    """The resident bytes of ``pid`` from ``/proc/<pid>/statm``, or None when it is gone."""
    try:
        resident = Path(f"/proc/{pid}/statm").read_text(encoding="ascii").split()[1]
    except (OSError, IndexError):
        return None
    return int(resident) * os.sysconf("SC_PAGE_SIZE")


def _from_ps(pid: int) -> int | None:
    """The resident bytes of ``pid`` from ``ps -o rss=``, which gives KiB, or None when it is gone or ``ps``
    can't say."""
    command = shutil.which("ps") or "/bin/ps"
    try:
        done = subprocess.run(
            [command, "-o", "rss=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
            timeout=PS_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    words = done.stdout.split()
    return int(words[0]) * 1024 if done.returncode == 0 and len(words) == 1 and words[0].isdigit() else None


PROC = Path("/proc/self/statm").exists()
"""Whether this system has ``/proc``: Linux reads it, macOS asks ``ps``."""


def resident_bytes(pid: int) -> int | None:
    """The resident memory of process ``pid`` in bytes, or None when it can't be read."""
    return _from_proc(pid) if PROC else _from_ps(pid)
