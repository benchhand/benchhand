# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel adapters of benchhand-kernel (spec 016, FR-008, FR-010; research R1).

``adapters.cadquery`` and ``adapters.build123d`` load a model, call its build function and return the kernel's
shape. Importing one imports its kernel, so this package imports neither. Both manifests run this one package, and
each one's lock adds exactly one kernel, so the kernel an environment holds is the provider's declared kernel:
``own_kernel`` finds it without importing it and refuses an environment that holds none or both, and
``provider_name`` gives the manifest's name for it. ``adapter_for`` and ``refuse_foreign`` check a part's kernel
against that one kernel before any adapter, and so any kernel or model, runs. The host read each part's header once
and sent the kernel in ``KernelPartRequest.kernel`` (FR-072), so a provider only checks that the kernel is its own."""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Mapping
from types import ModuleType

KERNELS = ("cadquery", "build123d")
"""The kernels a part's header can name, as the contract's ``KernelName`` has them."""

REFUSED = "kernel.kernel_mismatch"
"""The code of a part whose kernel isn't this provider's."""


PROVIDERS = {"cadquery": "kernel-cadquery", "build123d": "kernel-build123d"}
"""Each kernel's provider, by the name its manifest gives it (``manifests/kernel-<kernel>.toml``)."""


class KernelRefused(Exception):
    """A part whose kernel isn't this provider's. Nothing of it has run."""

    code = REFUSED


class NotAKernelEnvironment(RuntimeError):
    """An environment that holds no kernel or both, so it is no kernel provider's and builds nothing."""


def installed_kernels() -> tuple[str, ...]:
    """The kernels this environment holds, found without importing any. Each provider's lock adds one."""
    return tuple(name for name in KERNELS if importlib.util.find_spec(name) is not None)


def own_kernel() -> str:
    """The provider's declared kernel: the one kernel its environment holds. ``NotAKernelEnvironment`` when the
    environment holds none or both, as neither manifest's lock gives."""
    held = installed_kernels()
    if len(held) != 1:
        raise NotAKernelEnvironment(
            f"this environment holds {' and '.join(held) or 'no kernel'}, and a kernel provider's holds exactly one"
        )
    return held[0]


def provider_name() -> str:
    """The name of this provider's manifest, ``kernel-cadquery`` or ``kernel-build123d``."""
    return PROVIDERS[own_kernel()]


def refuse_foreign(kernels: Mapping[str, str]) -> None:
    """Raise ``KernelRefused`` for every part, by part number, whose kernel isn't the provider's declared one, before
    any model or kernel runs. ``kernels`` maps part numbers to the ``kernel`` of their requests."""
    own = own_kernel()
    foreign = {pn: kernel for pn, kernel in kernels.items() if kernel != own}
    if foreign:
        listed = ", ".join(f"{pn} ({kernel})" for pn, kernel in foreign.items())
        raise KernelRefused(f"{PROVIDERS[own]} builds {own} and not {listed}")


def adapter_for(kernel: str) -> ModuleType:
    """The adapter module of ``kernel``, imported now, or ``KernelRefused`` when it isn't the provider's kernel."""
    refuse_foreign({"": kernel})
    return importlib.import_module(f"benchhand_kernel.adapters.{kernel}")
