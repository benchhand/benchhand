# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``sdk.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.kernel.tools import sdk_describe_body
from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.wiring.shared import built_factory

_sdk_describe = built_factory(sdk_describe_body)
"""Spec 016's ``sdk.describe`` body, ``part-sdk``'s baseline tool. It reads the SDK's signature listing."""

BODIES: Mapping[str, BodyFactory] = MappingProxyType({"sdk.describe": _sdk_describe})
