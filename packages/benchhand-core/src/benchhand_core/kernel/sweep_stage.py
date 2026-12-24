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

from benchhand_core.kernel.build_stage import REPLY_INVALID
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.replies import answer_inspect
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.record.finding import error

__all__ = ["SWEEP_HOOK", "SWEEP_KERNEL", "SWEEP_OUT", "KernelSweep", "SweepKernel", "sweep_of"]

SWEEP_KERNEL = KernelName.build123d
"""The kernel whose provider sweeps: the only environment with python-fcl and pin."""
SWEEP_HOOK = "kernel/inspect"
SWEEP_OUT = "sweep"
"""The sweep's output folder in the job directory, fresh for its one request. The sweep writes no file."""
_OPERATION = "joint_sweep"
_INSPECT_OUTPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelInspectOutput"


@dataclass(frozen=True)
class KernelSweep:
    """What the sweep came to: the ``provider`` asked, the validated ``output``, or the ``finding`` of a call that gave
    no usable output."""

    provider: str
    output: KernelJointSweepOutput | None = None
    finding: Finding | None = None


class SweepKernel(Protocol):
    """The way a build job reaches the sweeping kernel provider's ``kernel/inspect`` hook."""

    def sweep(self, out_dir: Path, request: KernelJointSweepInput) -> KernelSweep:
        """One ``joint_sweep`` request on :data:`SWEEP_KERNEL`'s provider, with ``out_dir`` as its ``outDir``."""
        ...


def sweep_of(name: str, outcome: HookOutcome | ProviderFailure) -> KernelSweep:
    """The sweep's result from the hook's ``outcome`` on the provider ``name``."""
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    raw: Any = (hooked.result or {}).get("output") if hooked.failure is None else None
    if raw is not None and violations(_INSPECT_OUTPUT, raw):
        return _invalid(name)
    answer = answer_inspect(KernelReply(hooked, name), _OPERATION, _OPERATION)
    if isinstance(answer.output, KernelJointSweepOutput):
        if hooked.coverage != "pass":
            return KernelSweep(name, finding=answer.findings[0])
        return KernelSweep(name, answer.output)
    if answer.output is None and answer.findings:
        return KernelSweep(name, finding=answer.findings[0])
    return _invalid(name)


def _invalid(name: str) -> KernelSweep:
    message = f"the kernel/inspect reply of {name} has no joint_sweep output its contract accepts"
    return KernelSweep(name, finding=error(REPLY_INVALID, name, message, subject=_OPERATION))
