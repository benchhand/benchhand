# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The harness side of F2 and F3's load worker (``project_load_worker.py``): one long-lived child on the session's
lane, started on first use and again after a crash or a breach, like the debug-entry worker (research R2). Each load
is bounded by the deadline its cell gives it, the lesser of the load's limit and what is left of the target's cap,
starting when the cell sends it, a fresh worker's start included, and the runner kills a load that outlives it and
takes no reply that comes after it, so a hang ends at its deadline and the next load gets a fresh child."""

from __future__ import annotations

import dataclasses
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from release_eval.runner import ChildLimits, ContainedChild, ContainedRun, Lane, Placement

WORKER = Path(__file__).with_name("project_load_worker.py")
_REPLY = b'{"load": '
LOAD_OUTPUT_BOUND_BYTES = 8 << 20
"""The most one load's reply may hold before the runner stops it. A reply carries the whole document and every
finding, and the huge-list mutation (``mutate.HUGE_LIST``) makes 2000 copies of a place: measured over every place of
every fixture, the largest reply is 1.4 MB, past the runner's 1 MiB default, which cut such a reply and left its
oracles unobserved (an ``incomplete`` example no count could reach). 8 MiB is six times that, and still stops a
loader that prints without end."""


def loader_reference(load: Callable[..., Any]) -> str:
    """``<module>:<function>``, by which the worker imports ``load``: only a module-level function has one."""
    name = getattr(load, "__qualname__", "")
    if not name or "<" in name or "." in name:
        raise ValueError(f"{load!r} isn't a module-level function, so the load worker can't import it")
    return f"{load.__module__}:{name}"


@dataclass(frozen=True)
class LoadReply:
    """One load as the runner saw it, and the worker's reply, None when none came: the load was killed at its
    deadline or a bound, or the worker ended."""

    run: ContainedRun
    reply: dict[str, Any] | None

    @property
    def raised(self) -> dict[str, Any] | None:
        """The loader's exception, None when it returned or no reply came."""
        return None if self.reply is None else self.reply.get("raised")

    @property
    def returned(self) -> dict[str, Any] | None:
        """What the loader returned, as the worker described it; None when it raised or no reply came."""
        return None if self.reply is None or "raised" in self.reply else self.reply


class ProjectLoadWorker:
    """F2 and F3's load worker on ``lane``: each load is one request to it."""

    def __init__(self, lane: Lane, placement: Placement, limits: ChildLimits) -> None:
        self._lane = lane
        self._placement = placement
        self._limits = limits
        self._child: ContainedChild | None = None

    def close(self) -> None:
        if self._child is not None:
            self._child.reap()
            self._child = None

    def load(self, load: Callable[[Path], Any], root: Path, deadline_seconds: float) -> LoadReply:
        """``load`` of the project ``root`` in the worker, within ``deadline_seconds`` of the call, a fresh worker's
        start included: the request gets what is left of it, and its run reports the whole call's deadline and
        time, so a cut at the target's cap is told from one at the load's limit."""
        started = time.monotonic()
        request = json.dumps({"loader": loader_reference(load), "root": str(root)}).encode()
        child = self._child
        if child is None or child.process.poll() is not None:
            self.close()
            argv = [sys.executable, str(WORKER)]
            child = self._child = self._lane.start(argv, self._placement, self._limits, session=True)
        left = deadline_seconds - (time.monotonic() - started)
        if left <= 0:
            return LoadReply(ContainedRun.unsent(deadline_seconds, time.monotonic() - started), None)
        run = child.request(request, left, accept=lambda line: line.startswith(_REPLY))
        if run.breach is not None or run.returncode is not None:
            self.close()
        whole = dataclasses.replace(
            run, deadline_seconds=deadline_seconds, elapsed_seconds=time.monotonic() - started
        )
        return LoadReply(whole, _payload(run.stdout))


def _payload(stdout: bytes) -> dict[str, Any] | None:
    try:
        message = json.loads(stdout) if stdout else None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    payload = message.get("load") if isinstance(message, dict) else None
    return payload if isinstance(payload, dict) else None
