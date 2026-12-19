# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m benchhand_kernel``: serve the kernel provider of this environment on standard input and output.

Standard output is claimed first, because a kernel writes to descriptor 1 when it loads. An environment without
exactly one kernel starts no provider: the reason goes to standard error and the process exits 1.
"""

import sys

from benchhand_provider import claim_stdout

claim_stdout()

from benchhand_kernel.provider import KernelMissing, installed_kernel, make_provider  # noqa: E402

try:
    kernel = installed_kernel()
except KernelMissing as missing:
    print(f"benchhand-kernel: {missing}", file=sys.stderr)
    sys.exit(1)
make_provider(kernel).run()
