# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The density run in a child process of the provider's, which the provider watches (ADR-0026: bounded resources).

:func:`optimise` starts ``python -m benchhand_topopt_scikit.child``, hands it the problem and reads its messages
(``child.py``). Every ``POLL_SECONDS`` it also asks ``poll`` whether to go on, which raises for a cancelled
request, and reads the child's resident memory (``memory.resident_bytes``). Past ``limit`` it kills the child and
raises :class:`outcomes.OutOfMemory`, as for an allocation the child's own ``RLIMIT_DATA`` refused: macOS doesn't
enforce that limit, so there the watchdog is the bound. A reading that fails while the child runs ends the run too,
since an unwatched run is an unbounded one.

The child stays in the provider's process group, so the host's kill of that group ends it with the provider. It
starts nothing of its own, so killing it ends everything the run allocated. However the run ends, the child is
killed and reaped before :func:`optimise` returns or raises.
"""

from __future__ import annotations

import os
import pickle
import selectors
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from typing import IO, Any

from .child import HEADER
from .groups import Problem
from .memory import MEMORY_LIMIT_BYTES, resident_bytes
from .outcomes import REFUSALS, OutOfMemory, Run

CHILD = (sys.executable, "-m", "benchhand_topopt_scikit.child")
POLL_SECONDS = 0.1
"""How often the provider reads the child's memory and the request's cancellation."""
READ_BYTES = 1024**2
MAX_MESSAGE_BYTES = 64 * 1024**2
"""The largest message the child may send: a run's field is 8 bytes per element, 800 KB at the element cap."""
REAP_SECONDS = 10.0


class ChildFailed(RuntimeError):
    """The child ended without its answer, or sent what isn't one: the message says how."""


def optimise(
    problem: Problem,
    on_iteration: Callable[[int], None],
    poll: Callable[[], None],
    *,
    limit: int = MEMORY_LIMIT_BYTES,
    command: Sequence[str] = CHILD,
) -> Run:
    """The run of ``problem`` in a child process started by ``command``. ``on_iteration(k)`` is called before
    iteration ``k``, ``poll()`` every ``POLL_SECONDS``. Raises a reason of ``outcomes.REFUSALS`` the run gave,
    :class:`OutOfMemory` and :class:`ChildFailed`."""
    child = subprocess.Popen(list(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, close_fds=True)
    try:
        if child.stdin is None or child.stdout is None:
            raise ChildFailed("the run's process has no pipes")
        threading.Thread(target=_hand_over, args=(child.stdin, problem), daemon=True).start()
        with selectors.DefaultSelector() as waiting:
            waiting.register(child.stdout, selectors.EVENT_READ)
            return _watched(child, waiting, on_iteration, poll, limit)
    finally:
        _end(child)


def _hand_over(stream: IO[bytes], problem: Problem) -> None:
    """Write the problem to the child and leave its standard input open: from a thread, so a child that doesn't
    read it can't stop the watchdog."""
    try:
        stream.write(pickle.dumps(problem))
        stream.flush()
    except (OSError, ValueError):  # the child is gone, or the stream closed: the watchdog sees to it
        pass


def _watched(
    child: subprocess.Popen[bytes],
    waiting: selectors.BaseSelector,
    on_iteration: Callable[[int], None],
    poll: Callable[[], None],
    limit: int,
) -> Run:
    """The run the child answers with, read from its standard output as ``waiting`` finds it ready, with ``poll``
    and the memory checked between."""
    received = bytearray()
    while True:
        for key, _ in waiting.select(POLL_SECONDS):
            chunk = os.read(key.fd, READ_BYTES)
            if not chunk:
                _end(child)
                raise ChildFailed(
                    f"the run's process ended with status {child.returncode} before it answered"
                )
            received += chunk
            for message in _messages(received):
                run = _answer(message, on_iteration, limit)
                if run is not None:
                    return run
        poll()
        _check_memory(child, limit)


def _messages(received: bytearray) -> list[tuple[Any, ...]]:
    """The whole messages at the start of ``received``, which are taken out of it."""
    messages = []
    while len(received) >= HEADER.size:
        (length,) = HEADER.unpack_from(received)
        if length > MAX_MESSAGE_BYTES:
            raise ChildFailed(f"the run's process sent a message of {length} bytes")
        if len(received) < HEADER.size + length:
            break
        messages.append(pickle.loads(received[HEADER.size : HEADER.size + length]))  # noqa: S301 - our child's
        del received[: HEADER.size + length]
    return messages


def _answer(message: tuple[Any, ...], on_iteration: Callable[[int], None], limit: int) -> Run | None:
    """The run a message carries, or None for a report of an iteration; raises the reason a run ended without
    one."""
    kind = message[0]
    if kind == "iteration":
        on_iteration(message[1])
        return None
    if kind == "run":
        return message[1]
    if kind == "refused" and message[1] in REFUSALS:
        raise REFUSALS[message[1]](message[2])
    if kind == "memory":
        raise OutOfMemory({"memoryLimitBytes": limit})
    raise ChildFailed(f"the run's process sent a message of kind {str(kind)[:40]!r}")


def _check_memory(child: subprocess.Popen[bytes], limit: int) -> None:
    """Kill the child and raise :class:`OutOfMemory` once its resident memory is over ``limit``."""
    resident = resident_bytes(child.pid)
    if resident is None:
        if child.poll() is None:
            raise ChildFailed("the run's memory can't be read, so it can't be held to the limit")
        return  # it has ended: its answer, or its end, is in the pipe
    if resident > limit:
        _end(child)
        raise OutOfMemory({"memoryLimitBytes": limit, "residentBytes": resident})


def _end(child: subprocess.Popen[bytes]) -> None:
    """Kill the child if it still runs, reap it and close its pipes."""
    if child.poll() is None:
        child.kill()
    child.wait(REAP_SECONDS)
    for stream in (child.stdin, child.stdout):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
