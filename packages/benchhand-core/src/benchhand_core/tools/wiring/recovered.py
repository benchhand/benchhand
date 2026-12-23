# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``recovered.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.recovered import recovered_clear_body, recovered_list_body

BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "recovered.clear": recovered_clear_body,
        "recovered.list": recovered_list_body,
    }
)
