# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The budget of one part's ``sources`` (bead bhn-unu8x; spec 016 FR-066; ADR-0024, ADR-0026).

A part's request lists every file below its folder and ``lib/`` with its sha256, which its kernel reads, checks and
copies into the part's scratch folder. Each file is bounded at 1 GiB by the kernel and the whole source at 4 GiB by
the job, but nothing bounded one part's share, and a request is one frame to a kernel worker. The budget has three
parts, each refused before anything is sent and never cut to fit:

- **files**: ``kernel.source_max_files``, default 4,096, the files a 1 MiB worker frame holds at about 256 bytes
  for each path and sha256 entry; ceiling 10,000, the protocol's ``KernelPartSources.files`` bound;
- **bytes**: ``kernel.source_max_bytes``, default 256 MiB, the evidence job threshold
  (``evidence.job_threshold_bytes``) past which the version's files are read as a job; ceiling 4 GiB, the job's
  bound of one source;
- **the frame**: not tunable, the request's own JSON against ``WORKER_FRAME_BYTES``, which the kernel pool writes
  it as (``benchhand_kernel.frames.MAX_FRAME``), less what the frame's other fields take.

The file sizes are those of the staged copies, as ``lstat`` gives them; a file that is missing or isn't a regular
file counts none, and its kernel fails the part with ``kernel.source_changed`` when it reads it."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from benchhand_core.config import in_force
from benchhand_core.kernel.limits import ENTRIES

__all__ = [
    "FRAME_HEADROOM_BYTES",
    "REQUEST_FRAME_BYTES",
    "WORKER_FRAME_BYTES",
    "SourceBudget",
    "SourceSizes",
]

WORKER_FRAME_BYTES: Final = 1 << 20
"""The most one frame to a kernel worker holds: ``benchhand_kernel.frames.MAX_FRAME``, which core doesn't import."""
FRAME_HEADROOM_BYTES: Final = 4096
"""What a worker frame holds beside the request: its ``op``, the part number and the scratch folder's path."""
REQUEST_FRAME_BYTES: Final = WORKER_FRAME_BYTES - FRAME_HEADROOM_BYTES
"""The most bytes of one part's request, as compact JSON."""


@dataclass(frozen=True)
class SourceBudget:
    """The most files and the most bytes of them that one part's ``sources`` may hold."""

    max_files: int
    max_bytes: int

    @classmethod
    def default(cls) -> SourceBudget:
        """The budget in force for the call (``config.in_force``: the limits of the call's project, as bound, which
        a build job keeps from the call that started it), else the registry's defaults."""
        return cls(
            in_force.value(ENTRIES["kernel.source_max_files"]),
            in_force.value(ENTRIES["kernel.source_max_bytes"]),
        )

    def files_refusal(self, pn: str, count: int) -> str | None:
        """Why ``count`` files are too many for the part ``pn``, or None."""
        if count <= self.max_files:
            return None
        return (
            f"{pn} has {count:,} source files, over the {self.max_files:,} that kernel.source_max_files allows "
            "one part, so it isn't sent"
        )

    def bytes_refusal(self, pn: str, total: int) -> str | None:
        """Why ``total`` bytes of source files are too many for the part ``pn``, or None."""
        if total <= self.max_bytes:
            return None
        return (
            f"{pn}'s source files are {total:,} bytes, over the {self.max_bytes:,} that kernel.source_max_bytes "
            "allows one part, so it isn't sent"
        )


def frame_refusal(pn: str, size: int) -> str | None:
    """Why a request of ``size`` bytes is too large for a worker frame, or None."""
    if size <= REQUEST_FRAME_BYTES:
        return None
    return (
        f"{pn}'s request is {size:,} bytes, over the {REQUEST_FRAME_BYTES:,} that one kernel worker frame "
        "holds, so it isn't sent"
    )


class SourceSizes:
    """The sizes of the staged files below ``root``, each read once: ``lib/`` is every part's."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._sizes: dict[str, int] = {}

    def total(self, paths: Iterable[str]) -> int:
        """The bytes of the regular files ``paths`` name below the root."""
        return sum(self._size(path) for path in paths)

    def _size(self, path: str) -> int:
        if path not in self._sizes:
            try:
                status = os.lstat(self._root / path)
            except OSError:
                self._sizes[path] = 0
            else:
                self._sizes[path] = status.st_size if stat.S_ISREG(status.st_mode) else 0
        return self._sizes[path]
