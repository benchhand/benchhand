# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``contracts.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.wiring.shared import placeholder

BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "contracts.describe": placeholder("contracts.describe"),  # STUB(bhn-o6zcf)
    }
)
