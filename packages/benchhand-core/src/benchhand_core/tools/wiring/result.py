# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``result.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.result_retrieve import result_retrieve_body
from benchhand_core.tools.wiring.shared import built_factory

_result_retrieve = built_factory(result_retrieve_body)
"""Spec 008's ``result.retrieve`` body. It reads the project and the session from each call's context."""

BODIES: Mapping[str, BodyFactory] = MappingProxyType({"result.retrieve": _result_retrieve})
