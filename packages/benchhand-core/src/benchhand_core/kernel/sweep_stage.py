# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The joint sweep of a build job: the ``kernel/inspect`` ``joint_sweep`` request and its reply (design-v8.7 §5
Build, §6 Motion sweeps; §14 M3.12; bead bhn-ni4ib.13).

The sweep goes to :data:`SWEEP_KERNEL`'s provider whatever kernels built the parts: python-fcl and pin, which the
sweep needs, are in the build123d environment only, and the cadquery one refuses the operation with
``kernel.query_invalid`` (M3.11). It reads each part as STEP through OCCT, as the ``assemble`` stage does.

:func:`sweep_of` accounts for the reply as a kernel tool's inspection is (``kernel.replies.answer_inspect``): a failed
call, a refusal, a reply that answers another operation or breaks its contract gives the finding that says why and no
output. The raw output is checked against the generated JSON Schema before the model reads it, so a ``true`` is never
read as a travel of 1, and an output whose coverage isn't ``pass``, a sweep the kernel didn't finish, is no output
either: its ``kernel.coverage_unknown`` warning, which carries the reason, is the finding. Nothing here writes into
the job directory, and nothing here judges a subject: that is :func:`benchhand_core.checks.sweep.sweep_results`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.provider.protocol_schema import (
    KernelJointSweepInput,
    KernelJointSweepOutput,
    KernelName,
)
from benchhand_contracts.schema_ids import contract_id
from pydantic import BaseModel

from benchhand_core.kernel.build_stage import REPLY_INVALID
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.replies import answer_inspect
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.deadlines import DEADLINE_KEY
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT
from benchhand_core.record.finding import error

__all__ = [
    "SWEEP_HOOK",
    "SWEEP_KERNEL",
    "SWEEP_OUT",
    "KernelSweep",
    "SweepKernel",
    "inspection_of",
    "sweep_of",
]

SWEEP_KERNEL = KernelName.build123d
"""The kernel whose provider sweeps: the only environment with python-fcl and pin."""
SWEEP_HOOK = "kernel/inspect"
SWEEP_OUT = "sweep"
"""The sweep's output folder in the job directory, fresh for its one request. The sweep writes no file."""
_OPERATION = "joint_sweep"
_INSPECT_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/KernelInspectOutput")


@dataclass(frozen=True)
class KernelSweep:
    """What the sweep came to: the ``provider`` asked, the validated ``output``, or the ``finding`` of a call that gave
    no usable output, with the ``deadline_s`` it passed when that is why."""

    provider: str
    output: KernelJointSweepOutput | None = None
    finding: Finding | None = None
    deadline_s: float | None = None
    """The seconds of the hook's deadline when the call gave no output because it passed it, else None."""
    reply: HookOutcome | None = None
    """The hook's whole reply the output was read from, which the result cache stores sides from only once its
    coverage is ``pass``; None for a call that gave none."""


class SweepKernel(Protocol):
    """The way a build job reaches the sweeping kernel provider's ``kernel/inspect`` hook."""

    def sweep(self, out_dir: Path, request: KernelJointSweepInput) -> KernelSweep:
        """One ``joint_sweep`` request on :data:`SWEEP_KERNEL`'s provider, with ``out_dir`` as its ``outDir``."""
        ...


def sweep_of(name: str, outcome: HookOutcome | ProviderFailure) -> KernelSweep:
    """The sweep's result from the hook's ``outcome`` on the provider ``name``."""
    output, finding, deadline = inspection_of(name, outcome, _OPERATION, KernelJointSweepOutput)
    reply = outcome if isinstance(outcome, HookOutcome) and output is not None else None
    return KernelSweep(name, output, finding, deadline, reply)


def inspection_of[T: BaseModel](
    name: str,
    outcome: HookOutcome | ProviderFailure,
    operation: str,
    model: type[T],
    *,
    judges_unknown: bool = False,
) -> tuple[T | None, Finding | None, float | None]:
    """A ``kernel/inspect`` ``operation``'s accounted reply as :func:`sweep_of` reads one: its validated ``model``
    output, or the finding of a failed call, a refusal, a reply that answers another operation or breaks its
    contract, or of a coverage that isn't ``pass``. ``judges_unknown`` keeps the output of a reply whose coverage is
    ``unknown`` too, for an operation whose subjects each say what they leave unknown, so the caller reads them one
    by one. The third is the seconds of the deadline the call passed, when that is why there is no output."""
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    deadline = _deadline(hooked.failure)
    raw: Any = (hooked.result or {}).get("output") if hooked.failure is None else None
    if raw is not None and violations(_INSPECT_OUTPUT, raw):
        return None, _invalid(name, operation), None
    answer = answer_inspect(KernelReply(hooked, name), operation, operation)
    if isinstance(answer.output, model):
        if hooked.coverage != "pass" and not (judges_unknown and hooked.coverage == "unknown"):
            return None, answer.findings[0], None
        return answer.output, None, None
    if answer.output is None and answer.findings:
        return None, answer.findings[0], deadline
    return None, _invalid(name, operation), None


def _deadline(failure: ProviderFailure | None) -> float | None:
    """The seconds of the deadline ``failure`` is the passing of, else None."""
    if failure is None or failure.diagnostic != PROVIDER_TIMEOUT:
        return None
    seconds = (failure.detail or {}).get(DEADLINE_KEY)
    return float(seconds) if isinstance(seconds, int | float) and not isinstance(seconds, bool) else None


def _invalid(name: str, operation: str) -> Finding:
    message = f"the kernel/inspect reply of {name} has no {operation} output its contract accepts"
    return error(REPLY_INVALID, name, message, subject=operation)
