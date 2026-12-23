# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Runs one tool and ends its whole session when the provider that started it is gone.

``runs.run_tool`` starts a tool in a session of its own, so that it can end the tool and everything it started. The
provider's own cleanup is then the only thing that ends them, and a provider that crashes or is killed would leave a
solver running. This program stands between the two: it is the session's leader, it starts the tool in that session,
and when its parent is no longer the provider that started it, it kills the session, itself included. It also gives
the tool's exit code, as 128 plus the signal for a tool that a signal ended.

It runs as ``python -I -S watchdog.py <tool> <arguments>``, and reads nothing but the standard library.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys

NOT_STARTED = 127
"""The exit code of a tool that couldn't be started, as a shell gives it."""
INTERVAL_S = 0.1
"""How often the parent is looked for."""


def main(argv: list[str]) -> int:
    parent = os.getppid()
    try:
        tool = subprocess.Popen(argv, stdin=subprocess.DEVNULL)  # noqa: S603 - the provider's own argv
    except OSError as error:
        sys.stderr.write(f"{argv[0]}: {error.strerror}\n")
        return NOT_STARTED
    while True:
        try:
            code = tool.wait(timeout=INTERVAL_S)
        except subprocess.TimeoutExpired:
            if os.getppid() != parent:
                os.killpg(0, signal.SIGKILL)
            continue
        return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
