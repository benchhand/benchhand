# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What one process check found, and how several findings settle into its one result (design-v8.7 §2 Check results),
for the FDM and sheet plugins.

A check looks at one thing at a time, such as the nozzle and then the bed, and records each as a :class:`Step`. The
result takes the worst status of its steps, in the order fail, unknown, warn, pass: a known failure stays a failure
beside an unknown, and an unknown is never hidden by a pass beside it (constitution V)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultBasis,
    CheckResultLimit,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)

from benchhand_core.record.units import Unknown

__all__ = ["MACHINE_MISSING", "Step", "finish", "ok", "settle", "unknown", "unknown_of"]

MACHINE_MISSING = "machine.missing"

_WORST = (
    CheckResultStatus.fail,
    CheckResultStatus.unknown,
    CheckResultStatus.warn,
    CheckResultStatus.pass_,
    # Only a check that doesn't apply records it, and as its one step.
    CheckResultStatus.not_applicable,
)


# The bases, weakest first.
_BASES = (CheckResultBasis.generic, CheckResultBasis.machine, CheckResultBasis.calibrated)


@dataclass(frozen=True)
class Step:
    """One finding: its ``status`` and ``message``, the ``basis`` of the limit that decided it, and the ``code``
    of an unknown."""

    status: CheckResultStatus
    message: str
    basis: CheckResultBasis | None = None
    code: str | None = None


def ok(message: str, basis: CheckResultBasis | None = None) -> Step:
    return Step(CheckResultStatus.pass_, message, basis)


def unknown(message: str, code: str, basis: CheckResultBasis | None = None) -> Step:
    return Step(CheckResultStatus.unknown, message, basis, code)


def unknown_of(found: Unknown, what: str) -> Step:
    """An unknown for the figure or limit that :func:`~benchhand_core.process.fdm.judge.standing` couldn't order."""
    return unknown(f"{what}: {found.message}", found.code)


def settle(steps: Sequence[Step]) -> Step:
    """The worst status of ``steps``, with all their messages joined, so the result says everything it found. Its
    basis is the weakest of the steps at that status: a result that leans on a generic rule says so."""
    rank = min(_WORST.index(step.status) for step in steps)
    worst = [step for step in steps if _WORST.index(step.status) == rank]
    based = [step.basis for step in worst if step.basis is not None]
    basis = min(based, key=_BASES.index) if based else None
    coded = next((step for step in worst if step.code is not None), worst[0])
    return replace(coded, message="; ".join(step.message for step in steps), basis=basis)


def finish(
    pn: str,
    check: str,
    steps: Sequence[Step],
    report: dict[str, object] | None = None,
    judged: tuple[CheckResultMeasured, CheckResultLimit | None] | None = None,
) -> CheckResult:
    """The build-milestone result of ``check`` on ``pn`` from its ``steps``, with ``judged``, the value the check
    measured and the limit it was judged by, when it gives them."""
    step = settle(steps)
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=check,
        subject=pn,
        status=step.status,
        basis=step.basis,
        reason=step.code,
        message=step.message,
        measured=judged[0] if judged is not None else None,
        limit=judged[1] if judged is not None else None,
        report=report,
    )
