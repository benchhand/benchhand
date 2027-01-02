# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A process for ``test_server_lifecycle.py``: ``benchhand.server.lifecycle``'s end signals with nothing else around
them, and a main thread that is parked where only a signal's wakeup descriptor can reach the shutdown.

It says, one line each and in this order: ``worker <tid>``, the native id of a thread that lives to the end of the
process; ``reading <fd>``, just before the main thread reads that pipe, which nothing ever writes; and ``shutting
down``, when the first end signal stopped intake. A call that never ends holds the grace, which is longer than the test's watchdog: only the second end signal,
which exits 0 at once, can end the process in time."""

from __future__ import annotations

import os
import sys
import threading

from benchhand.server.lifecycle import Lifecycle

GRACE_S = 160
"""Longer than the test's watchdog."""


def say(line: str) -> None:
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()


def main() -> None:
    quiet, _never_written = os.pipe()
    published = threading.Event()

    def worker() -> None:
        say(f"worker {threading.get_native_id()}")
        published.set()
        threading.Event().wait()

    lifecycle = Lifecycle(GRACE_S, [], stop_intake=lambda: say("shutting down"), exit=os._exit)
    lifecycle.start()
    assert (
        lifecycle.admit("held") is not None
    )  # a call that never ends, so only a second signal ends the grace
    with lifecycle.signal_handlers():
        threading.Thread(target=worker, name="worker", daemon=True).start()
        published.wait()
        say(f"reading {quiet}")
        os.read(quiet, 1)


if __name__ == "__main__":
    main()
