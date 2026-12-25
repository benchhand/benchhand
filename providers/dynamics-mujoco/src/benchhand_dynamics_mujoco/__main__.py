# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m benchhand_dynamics_mujoco``: serve the provider on standard input and output.

Standard output is claimed first, so nothing a library prints can break the framing. Then, before numpy or MuJoCo
loads, every thread pool is pinned to one thread, so a run is single-threaded and its sums come in one order."""

import os

from benchhand_provider import claim_stdout

claim_stdout()

for _pool in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[_pool] = "1"

from benchhand_dynamics_mujoco.provider import provider  # noqa: E402 - after the environment is set

provider.run()
