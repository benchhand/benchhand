# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Work of one build that runs side by side (beads bhn-tpykt, bhn-qtk93): the drawings beside the checks, and the
process plugins' parts at once.

:func:`alongside` runs one piece of work on a thread of its own while the caller's block runs, and
:func:`together` runs several, the first on the caller's thread. Each thread runs in a copy of the caller's context,
the host's admission of the build included. Both open a halt: the first failure of any of them sets it, so the
others stop. A kernel request polls :func:`halted` as it polls the job's cancel, and cancels itself once it reads
true (``build_stage.HostPartsKernel``). Each waits for every piece it started before it returns or raises, and it
raises the first failure in the order the work was given, the one a run in turn would have raised.

Work side by side may send two requests of the build to one provider. Each goes through the provider's lease
as any request does: its deadline starts at the call, so a wait for one of the provider's ``maxInFlight`` slots
counts against it (FR-019) and the host times it as ``request_wait``. A request that waits for a slot reads the
halt and the job's cancel before its first byte, and isn't sent once either is set."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from typing import Any

__all__ = ["alongside", "halt_flag", "halted", "together", "wait_halted"]

_HALTS: ContextVar[tuple[threading.Event, ...]] = ContextVar("benchhand_build_halts", default=())


def halted() -> bool:
    """Whether a failure beside the caller's work, in any scope it runs in, asked it to stop."""
    return any(each.is_set() for each in _HALTS.get())


def halt_flag() -> Callable[[], bool]:
    """:func:`halted` for the scopes the caller runs in now, to be read on another thread, such as a provider
    connection's sender, which runs in a context of its own."""
    halts = _HALTS.get()
    return lambda: any(each.is_set() for each in halts)


def wait_halted(timeout: float) -> bool:
    """Wait up to ``timeout`` seconds for the innermost scope the caller runs in to halt, as work that blocks on
    something other than a kernel request does, such as a test's stand-in provider; whether it halted. Outside any
    scope it returns False at once."""
    halts = _HALTS.get()
    return bool(halts) and halts[-1].wait(timeout)


@contextmanager
def _halt_scope() -> Iterator[threading.Event]:
    halt = threading.Event()
    token = _HALTS.set((*_HALTS.get(), halt))
    try:
        yield halt
    finally:
        _HALTS.reset(token)


class _Beside:
    """One piece of work on a thread of its own, in a copy of the caller's context: its failure sets ``halt``."""

    def __init__(self, work: Callable[[], Any], halt: threading.Event, name: str) -> None:
        self.failure: BaseException | None = None
        self._work = work
        self._halt = halt
        self._thread = threading.Thread(target=copy_context().run, args=(self._run,), name=name, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._work()
        except BaseException as failure:  # noqa: BLE001 - the caller re-raises it
            self.failure = failure
            self._halt.set()

    def join(self) -> None:
        self._thread.join()


@contextmanager
def alongside(work: Callable[[], None], name: str = "build-beside") -> Iterator[None]:
    """Run ``work`` on a thread of its own while the block runs. A failure of the block sets the halt, waits for
    ``work`` and is raised; else the block's end waits for ``work`` and raises its failure."""
    with _halt_scope() as halt:
        beside = _Beside(work, halt, name)
        try:
            yield
        except BaseException:
            halt.set()
            beside.join()
            raise
        beside.join()
    if beside.failure is not None:
        raise beside.failure


def together(works: Sequence[Callable[[], None]], limit: int) -> None:
    """Run each of ``works``, at most ``limit`` at once, the caller's thread among them, each taken in order. The first
    failure sets the halt, and no work starts after it; once every started one ended, the failure of the first work
    in order that failed is raised."""
    failures: dict[int, BaseException] = {}
    left = iter(enumerate(works))
    taking = threading.Lock()
    with _halt_scope() as halt:

        def drain() -> None:
            while not halt.is_set():
                with taking:
                    index, work = next(left, (-1, None))
                if work is None:
                    return
                try:
                    work()
                except BaseException as failure:  # noqa: BLE001 - raised below, in the works' order
                    failures[index] = failure
                    halt.set()

        helpers = [_Beside(drain, halt, "build-together") for _ in range(min(limit, len(works)) - 1)]
        drain()
        for each in helpers:
            each.join()
    if failures:
        raise failures[min(failures)]
