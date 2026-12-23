# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m benchhand_topopt_scikit``: serve the provider on standard input and output.

Standard output is claimed first, so nothing a library prints can break the framing. Then, before numpy or numba
loads, the process pins its thread pools and caps its memory (``startup.py``). The run's child process
(``child.py``) inherits the same environment and does the same.
"""

from benchhand_provider import claim_stdout

claim_stdout()

from benchhand_topopt_scikit.startup import prepare  # noqa: E402 - after standard output is claimed

prepare()

from benchhand_topopt_scikit.provider import provider  # noqa: E402 - after the environment is set

provider.run()
