# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The interference of a build job: the ``kernel/inspect`` ``interference`` request and its reply (design-v8.7 §2
Interference and declared fits, §5 Build; §14 M3.3b).

The request goes to the provider of the kernel that assembled the scene (:func:`assembling_kernel`), as both kernels
serve the operation: it needs OCCT only and reads each part as STEP, as the ``assemble`` stage does. It names every
pair of the scene, so the reply holds a row for each, an overlap of none included.

:func:`interference_of` accounts for the reply as :func:`~benchhand_core.kernel.sweep_stage.sweep_of` does: a failed
call, a refusal, a reply that answers another operation, breaks its contract or whose coverage isn't ``pass`` gives
the finding that says why and no output. Nothing here writes into the job directory, and nothing here judges a pair:
that is :func:`benchhand_core.checks.interference.interference_results`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import (
    KernelInterferenceInput,
    KernelInterferenceOutput,
    KernelName,
)

from benchhand_core.kernel.sweep_stage import SWEEP_HOOK, inspection_of
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome

__all__ = [
    "INTERFERENCE_HOOK",
    "INTERFERENCE_OUT",
    "INTERFERENCE_OPERATION",
    "InterferenceKernel",
    "KernelInterference",
    "interference_of",
]

INTERFERENCE_HOOK = SWEEP_HOOK
"""``kernel/inspect``, the hook every inspection goes through."""
INTERFERENCE_OUT = "interference"
"""The interference's output folder in the job directory, fresh for its one request. The kernel writes no file."""
INTERFERENCE_OPERATION = "interference"


@dataclass(frozen=True)
class KernelInterference:
    """What the interference came to: the ``provider`` asked, the validated ``output``, or the ``finding`` of a call
    that gave no usable output, and the hook's whole ``reply``, which the result cache stores rows from only when
    its coverage is ``pass`` (:func:`~benchhand_core.kernel.result_cache.store_pairs`); None when the caller holds
    none, so nothing is stored."""

    provider: str
    output: KernelInterferenceOutput | None = None
    finding: Finding | None = None
    deadline_s: float | None = None
    """The seconds of the hook's deadline when the call gave no output because it passed it, else None."""
    reply: HookOutcome | None = None


class InterferenceKernel(Protocol):
    """The way a build job reaches the ``kernel/inspect`` hook for its interference."""

    def interference(
        self, kernel: KernelName, out_dir: Path, request: KernelInterferenceInput
    ) -> KernelInterference:
        """One ``interference`` request on the provider of ``kernel``, with ``out_dir`` as its ``outDir``."""
        ...


def interference_of(name: str, outcome: HookOutcome | ProviderFailure) -> KernelInterference:
    """The interference's result from the hook's ``outcome`` on the provider ``name``."""
    output, finding, deadline = inspection_of(name, outcome, INTERFERENCE_OPERATION, KernelInterferenceOutput)
    reply = outcome if isinstance(outcome, HookOutcome) else None
    return KernelInterference(name, output, finding, deadline_s=deadline, reply=reply)
