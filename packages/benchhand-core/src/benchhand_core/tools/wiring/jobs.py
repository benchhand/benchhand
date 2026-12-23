# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``jobs.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.wiring.shared import not_built

BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "jobs.cancel": not_built("jobs.cancel"),  # STUB(bhn-3ca0.1)
        "jobs.result": not_built("jobs.result"),  # STUB(bhn-3ca0.1)
        "jobs.start": not_built("jobs.start"),  # STUB(bhn-3ca0.1)
        "jobs.status": not_built("jobs.status"),  # STUB(bhn-3ca0.1)
    }
)
