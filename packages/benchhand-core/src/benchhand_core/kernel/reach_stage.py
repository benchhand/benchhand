# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tool reach of a build job: the ``kernel/inspect`` ``tool_reach`` request and its reply (design-v8.8 §14 M6.7;
bead bhn-bn3w.9.21).

The request goes to the provider of the kernel that assembled the scene (:func:`~benchhand_core.kernel.assemble_stage.
assembling_kernel`), as both kernels serve the operation: it needs OCCT only, and python-fcl, where it is present,
only orders the obstacles. It reads each part as STEP, as the ``assemble`` stage does.

:func:`reach_of` accounts for the reply as :func:`~benchhand_core.kernel.sweep_stage.sweep_of` does: a failed call, a
refusal, a reply that answers another operation or breaks its contract gives the finding that says why and no output.
A reply whose coverage is ``unknown`` is kept: the kernel leaves a subject it couldn't certify ``unknown`` and says
which, so each subject is judged on its own (:func:`benchhand_core.checks.reach.reach_results`). Nothing here writes
into the job directory, and nothing here judges a reach."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import (
    KernelName,
    KernelToolReachInput,
    KernelToolReachOutput,
)

from benchhand_core.kernel.sweep_stage import SWEEP_HOOK, inspection_of
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome

__all__ = [
    "INSERTION_OUT",
    "REACH_HOOK",
    "REACH_OPERATION",
    "REACH_OUT",
    "KernelReach",
    "ReachKernel",
    "reach_of",
]

REACH_HOOK = SWEEP_HOOK
"""``kernel/inspect``, the hook every inspection goes through."""
REACH_OUT = "reach"
"""The tool reach's output folder in the job directory, fresh for its one request. The kernel writes no file."""
INSERTION_OUT = "insertion"
"""The insertion paths' output folder, fresh for their one ``tool_reach`` request (``assembly.insertion_access``)."""
REACH_OPERATION = "tool_reach"


@dataclass(frozen=True)
class KernelReach:
    """What the tool reach came to: the ``provider`` asked, the validated ``output``, or the ``finding`` of a call that
    gave no usable output."""

    provider: str
    output: KernelToolReachOutput | None = None
    finding: Finding | None = None
    deadline_s: float | None = None
    """The seconds of the hook's deadline when the call gave no output because it passed it, else None."""


class ReachKernel(Protocol):
    """The way a build job reaches the ``kernel/inspect`` hook for its tool reaches."""

    def reach(self, kernel: KernelName, out_dir: Path, request: KernelToolReachInput) -> KernelReach:
        """One ``tool_reach`` request on the provider of ``kernel``, with ``out_dir`` as its ``outDir``."""
        ...


def reach_of(name: str, outcome: HookOutcome | ProviderFailure) -> KernelReach:
    """The tool reach's result from the hook's ``outcome`` on the provider ``name``."""
    output, finding, deadline = inspection_of(
        name, outcome, REACH_OPERATION, KernelToolReachOutput, judges_unknown=True
    )
    return KernelReach(name, output, finding, deadline)
