# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``write.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.write_replay import write_replay_body

BODIES: Mapping[str, BodyFactory] = MappingProxyType({"write.replay": write_replay_body})
