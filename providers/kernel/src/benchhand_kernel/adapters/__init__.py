# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel adapters of benchhand-kernel (spec 016, FR-008, FR-010; research R1).

``adapters.cadquery`` and ``adapters.build123d`` load a model, call its build function and return the kernel's
shape. Importing one imports its kernel, so this package imports neither: ``installed_kernels`` finds what the
environment holds without importing it, and ``adapter_for`` and ``refuse_foreign`` check a part's kernel before any
adapter, and so any kernel or model, runs. The host read each part's header once and sent the kernel in
``KernelPartRequest.kernel`` (FR-072), so a provider only checks that the kernel is its own."""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Mapping
from types import ModuleType

KERNELS = ("cadquery", "build123d")
"""The kernels a part's header can name, as the contract's ``KernelName`` has them."""

REFUSED = "kernel.kernel_mismatch"
"""The code of a part whose kernel isn't this provider's."""


class KernelRefused(Exception):
    """A part whose kernel isn't one this environment holds. Nothing of it has run."""

    code = REFUSED


def installed_kernels() -> tuple[str, ...]:
    """The kernels this environment holds, found without importing any. Each provider's lock adds one."""
    return tuple(name for name in KERNELS if importlib.util.find_spec(name) is not None)


def refuse_foreign(kernels: Mapping[str, str]) -> None:
    """Raise ``KernelRefused`` for every part, by part number, whose kernel isn't this environment's, before any
    model or kernel runs. ``kernels`` maps part numbers to the ``kernel`` of their requests."""
    own = installed_kernels()
    foreign = {pn: kernel for pn, kernel in kernels.items() if kernel not in own}
    if foreign:
        listed = ", ".join(f"{pn} ({kernel})" for pn, kernel in foreign.items())
        raise KernelRefused(f"this provider builds {' and '.join(own) or 'no kernel'} and not {listed}")


def adapter_for(kernel: str) -> ModuleType:
    """The adapter module of ``kernel``, imported now, or ``KernelRefused`` when the environment doesn't hold it."""
    refuse_foreign({"": kernel})
    return importlib.import_module(f"benchhand_kernel.adapters.{kernel}")
