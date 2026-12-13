# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A hung provider: it never reads its input, ignores SIGTERM and SIGHUP, and starts a child that
hangs and ignores them too, so only SIGKILL ends either (a stopped group leader's orphaned group
gets SIGHUP from the kernel; that must not be what kills them).

It prints one line, `<pid> <process group> <child pid>`, once the child ignores both, and then
hangs: in a sleep with the argument `sleep`, or with the argument `gil` inside the C regex engine,
which holds the GIL and never releases it, so no Python code of its own (a signal handler, a thread
watching standard input) can run again. With `gil` it prints a second line, `gil`, as the last thing
before the hold begins. With a second argument, a file, a thread rewrites a counter in it every 10 ms until the
hold begins: a counter that stops changing shows that the hold is in effect, because the thread needs the GIL.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

CHILD = (
    "import os, signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    "signal.signal(signal.SIGHUP, signal.SIG_IGN); "
    "os.write(int(sys.argv[1]), b'r'); time.sleep(600)"
)


def beat(path: Path, beating: threading.Event) -> None:
    with path.open("w") as heartbeat:
        for count in range(1, 1 << 40):
            heartbeat.seek(0)
            heartbeat.write(f"{count:012d}")
            heartbeat.flush()
            beating.set()
            time.sleep(0.01)


def main(mode: str, heartbeat: str | None) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    ready_read, ready_write = os.pipe()
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(ready_write)], stdin=subprocess.DEVNULL, pass_fds=(ready_write,)
    )
    os.close(ready_write)
    if os.read(ready_read, 1) != b"r":
        sys.exit("the child did not start")
    sys.stdout.write(f"{os.getpid()} {os.getpgid(0)} {child.pid}\n")
    sys.stdout.flush()
    if mode == "gil":
        if heartbeat:
            beating = threading.Event()
            threading.Thread(target=beat, args=(Path(heartbeat), beating), daemon=True).start()
            beating.wait()  # the counter has a value before the hold begins
        sys.stdout.write("gil\n")
        sys.stdout.flush()
        re.fullmatch(r"(a+)+b", "a" * 40)  # catastrophic backtracking: 2**40 steps under the GIL
    time.sleep(600)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
