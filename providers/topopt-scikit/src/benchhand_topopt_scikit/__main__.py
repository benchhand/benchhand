# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m benchhand_topopt_scikit``: serve the provider on standard input and output.

Before numpy or numba loads, the process pins every thread pool to one thread, so a run is single-threaded and its
sums come in one order, and caps its own memory (``memory.py``). Standard output is claimed first, so nothing a
library prints can break the framing.
"""

import os

from benchhand_provider import claim_stdout

claim_stdout()

THREAD_POOLS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "NUMBA_NUM_THREADS",
)
for variable in THREAD_POOLS:
    os.environ[variable] = "1"
os.environ["SKTOPT_FEM_BACKEND"] = "skfem"

from benchhand_topopt_scikit.memory import limit_memory  # noqa: E402 - after the environment is set

limit_memory()

from benchhand_topopt_scikit.provider import provider  # noqa: E402 - after the environment is set

provider.run()
