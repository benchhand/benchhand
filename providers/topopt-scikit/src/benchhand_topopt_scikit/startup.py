# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the provider process and the run's child process each do before numpy or numba loads: pin every thread
pool to one thread, so a run is single-threaded and its sums come in one order, pick scikit-topt's scikit-fem
backend, and cap the process's memory (``memory.py``). Nothing here imports numpy."""

from __future__ import annotations

import os

from .memory import limit_memory

THREAD_POOLS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "NUMBA_NUM_THREADS",
)


def prepare() -> None:
    for variable in THREAD_POOLS:
        os.environ[variable] = "1"
    os.environ["SKTOPT_FEM_BACKEND"] = "skfem"
    limit_memory()
