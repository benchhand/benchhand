# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``config.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.config.tools import config_get_body, config_list_body, config_set_body
from benchhand_core.middleware.build import BodyFactory

BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "config.get": config_get_body,
        "config.list": config_list_body,
        "config.set": config_set_body,
    }
)
