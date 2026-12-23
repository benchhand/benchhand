# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a density run gives back: its :class:`Run`, or the reason it has none. The run happens in a child process
(``solve.py``), which sends these to the provider, so they live here, apart from ``run.py``: the provider reads
them without loading scikit-topt."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray


class InfeasibleTarget(ValueError):
    """The solid elements alone take more of the volume than the target allows, or the target leaves them all."""


class Unsolvable(ValueError):
    """The solve gave a compliance that isn't a finite number, or displacements that aren't in equilibrium with the
    forces, as for supports that don't stop the part moving."""


class TooLarge(ValueError):
    """The run would take more than the provider's limits: the message says which and why."""


class OverBudget(RuntimeError):
    """The run's field keeps more of the volume than ``volumeFraction`` allows: it is never published."""


REFUSALS: dict[str, type[Exception]] = {
    kind.__name__: kind for kind in (InfeasibleTarget, Unsolvable, TooLarge, OverBudget)
}
"""The reasons a run may end without a field, by name, as the child process sends them."""


class OutOfMemory(Exception):  # noqa: N818 - named for what happened, like MemoryError
    """The run needed more than the provider's memory limit (``memory.py``): by the estimate before it started, by
    the resident memory the provider watched, or by an allocation the process's limit refused.

    ``detail`` is the evidence: the limit and the estimate or the resident bytes seen."""

    def __init__(self, detail: dict[str, int]) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class Run:
    converged: bool
    compliance: list[float]
    field: NDArray[np.float64]
    achieved_volume_fraction: float
