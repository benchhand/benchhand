# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a running build's ended stages found, sent as each stage ends rather than at the job's end (bead bhn-8uino).

The owner's walkthrough had a failed build's failure known at +508 s and reported at +1,445 s: its findings reached
the agent only in the job's final result. A build's :class:`~benchhand_core.kernel.stage_times.StageClock` now takes
the findings each top-level stage added as that stage ends and keeps them here, by job id, as a
:class:`Provisional`; ``jobs.status`` adds it to the payload of a job still queued or running (``jobs/tools``
``JobStatusPayload``), the job's progress message says it, and the job's log holds a line per finding.

They are provisional until the job ends: nothing credits them, and the job's final result, which holds every finding,
is its only outcome. A job that ended carries none in ``jobs.status``. An error among them says at once that the build
will fail (``fails``), and ``left`` names the stages still to run.

:data:`PROVISIONAL` is the process's one store, kept in memory alone and bounded (``MAX_JOBS``); job ids are unique,
so the builds of one server share it."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

__all__ = ["MAX_FINDINGS", "MAX_JOBS", "PROVISIONAL", "Provisional", "ProvisionalFindings", "StageFinding"]

MAX_FINDINGS = 50
"""The most findings one status lists, the contract's bound: ``left_out`` counts the rest, the errors kept first."""
MAX_JOBS = 64
"""The most jobs kept: an older one is forgotten, and its ``jobs.status`` carries no provisional findings."""


@dataclass(frozen=True)
class StageFinding:
    """One finding, with the build stage that found it."""

    stage: str
    finding: Finding


@dataclass(frozen=True)
class Provisional:
    """What a running build found so far: the stages ``done`` and ``left``, in the order they run, and each finding
    of the ended stages, in the order they ended."""

    done: tuple[str, ...]
    left: tuple[str, ...]
    findings: tuple[StageFinding, ...]

    @property
    def errors(self) -> int:
        """How many of the findings are errors."""
        return sum(1 for each in self.findings if each.finding.severity is Severity.error)

    @property
    def fails(self) -> bool:
        """Whether a finding is an error: the build will fail."""
        return self.errors > 0

    def to_wire(self) -> dict[str, Any]:
        """The ``jobs/tools`` ``JobProvisional``: at most ``MAX_FINDINGS`` findings, the errors kept first, in the
        order their stages ended."""
        kept = _kept(self.findings)
        return {
            "stages_done": list(self.done),
            "stages_left": list(self.left),
            "fails": self.fails,
            "findings": [{"stage": each.stage, "finding": each.finding.to_wire()} for each in kept],
            "left_out": len(self.findings) - len(kept),
        }


def _kept(findings: Sequence[StageFinding]) -> list[StageFinding]:
    """At most ``MAX_FINDINGS`` of ``findings``, the errors before any other, in their order."""
    if len(findings) <= MAX_FINDINGS:
        return list(findings)
    errors = [i for i, each in enumerate(findings) if each.finding.severity is Severity.error]
    others = [i for i, each in enumerate(findings) if each.finding.severity is not Severity.error]
    chosen = sorted((errors + others)[:MAX_FINDINGS])
    return [findings[i] for i in chosen]


class ProvisionalFindings:
    """The provisional findings of the running builds of one process, by job id."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, Provisional] = OrderedDict()

    def keep(self, job_id: str, found: Provisional) -> None:
        """Keep ``found`` as what job ``job_id`` found so far, in place of what it found before."""
        with self._lock:
            self._jobs[job_id] = found
            self._jobs.move_to_end(job_id)
            while len(self._jobs) > MAX_JOBS:
                self._jobs.popitem(last=False)

    def of(self, job_id: str) -> Provisional | None:
        """What job ``job_id`` found so far, None for a job that reported nothing here (or was forgotten)."""
        with self._lock:
            return self._jobs.get(job_id)


PROVISIONAL = ProvisionalFindings()
"""The provisional findings of this process's builds."""
