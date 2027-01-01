# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``gc.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.gc_collect import gc_collect_body

BODIES: Mapping[str, BodyFactory] = MappingProxyType({"gc.collect": gc_collect_body})
