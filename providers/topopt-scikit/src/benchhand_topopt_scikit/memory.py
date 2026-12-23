# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider process's hard memory limit (ADR-0026: simple containment).

The mesh caps (``mesh.py``) and the filter's pair limit (``run.py``) refuse a request that is too large before the
run allocates for it, but a direct solve's fill can't be bounded ahead of time. So ``__main__`` caps the process's
data segment, ``RLIMIT_DATA``, which covers the heap and every private anonymous mapping numpy, scipy and SuperLU
allocate, at ``MEMORY_LIMIT_BYTES``. An allocation past it raises ``MemoryError`` in the run, which the hook
answers with ``invalid-params``, where the machine would otherwise run out of memory before the host's deadline
ends the run. A limit already set lower is kept.

Linux enforces ``RLIMIT_DATA`` for mappings since 4.7. macOS accepts it but doesn't enforce it, so there the caps
and the filter's limit are the only bounds.
"""

from __future__ import annotations

import resource

MEMORY_LIMIT_BYTES = 4 * 1024**3
"""The provider's memory limit: above the 2.7 GB a block of tetrahedra at the element cap peaks at in its direct
solve, and under the 8 GiB of a small machine."""


def limit_memory(limit: int = MEMORY_LIMIT_BYTES) -> None:
    """Cap this process's data segment at ``limit`` bytes, or keep a lower cap already set."""
    soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
    capped = [value for value in (soft, hard, limit) if value != resource.RLIM_INFINITY]
    wanted = min(capped)
    resource.setrlimit(resource.RLIMIT_DATA, (wanted, hard))
