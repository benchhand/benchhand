# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``harness.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.harness.install_tool import harness_install_body
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody


def _harness_install(inputs: RunInputs) -> ToolBody:
    """Spec 009's ``harness.install`` body, over the run's home and environment."""
    return harness_install_body(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType({"harness.install": _harness_install})
