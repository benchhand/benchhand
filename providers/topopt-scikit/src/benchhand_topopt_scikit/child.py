# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m benchhand_topopt_scikit.child``: one density run, in a process the provider watches (``solve.py``).

It reads the pickled :class:`groups.Problem` from standard input and sends its messages on standard output, each a
length and a pickle: ``("iteration", k)`` before iteration ``k``, then one of ``("run", Run)``, ``("refused",
name, message)`` for a reason of ``outcomes.REFUSALS`` or ``("memory",)`` for an allocation the process's limit
refused. Standard output is claimed first, so a library that prints writes to standard error, which is the
provider's. Standard input stays open while the provider lives: at its end the child exits, so it never outlives
the provider.
"""

from __future__ import annotations

import os
import pickle
import struct
import sys
import threading
from typing import IO, Any

HEADER = struct.Struct(">Q")
"""The length of each message's pickle, before it."""


def _claimed() -> IO[bytes]:
    frames = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return frames


def _exit_with_the_provider(stream: IO[bytes]) -> None:
    while stream.read(4096):
        pass
    os._exit(0)


def main() -> None:
    frames = _claimed()

    from .startup import prepare  # noqa: PLC0415 - after standard output is claimed, before numpy

    prepare()
    from .outcomes import REFUSALS  # noqa: PLC0415

    problem = pickle.load(sys.stdin.buffer)  # noqa: S301 - the provider's own pickle, through a pipe
    threading.Thread(target=_exit_with_the_provider, args=(sys.stdin.buffer,), daemon=True).start()

    def send(message: tuple[Any, ...]) -> None:
        data = pickle.dumps(message)
        frames.write(HEADER.pack(len(data)) + data)
        frames.flush()

    from . import run  # noqa: PLC0415 - scikit-topt loads numba and scipy

    try:
        result = run.optimise(problem, lambda iteration: send(("iteration", iteration)))
    except MemoryError:
        send(("memory",))
    except tuple(REFUSALS.values()) as error:
        send(("refused", type(error).__name__, str(error)))
    else:
        send(("run", result))


if __name__ == "__main__":
    main()
