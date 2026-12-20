# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-kernel: the CadQuery and build123d kernel providers (spec 016, FR-006, FR-063).

One distribution serves two providers, ``kernel-cadquery`` and ``kernel-build123d``, from the manifests under
``manifests/``. Each runs in its own environment, built from its own lock, which adds its kernel: this package
imports no kernel at import time and names none as a dependency. ``python -m benchhand_kernel`` serves the hooks
``kernel/build``, ``kernel/export`` and ``kernel/inspect`` (:mod:`benchhand_kernel.provider`); until the K4 to K7
tasks serve their stages and operations, each valid request answers coverage unknown, never a pass.
"""

from __future__ import annotations

from importlib.metadata import version

__version__ = version("benchhand-kernel")
"""The installed distribution's version, which each manifest pins with ``==``."""
