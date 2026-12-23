# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``recheck.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.recheck_stamp import recheck_stamp_body
from benchhand_core.tools.recheck_verify import recheck_verify_body
from benchhand_core.tools.wiring.shared import built_factory

_recheck_stamp = built_factory(recheck_stamp_body)
"""Spec 013's ``recheck.stamp`` body. Its evidence assessment fails closed until spec 007 reads a pinned blob
source (``recheck.stamp.pinned_assessment``)."""

_recheck_verify = built_factory(recheck_verify_body)
"""Spec 013's ``recheck.verify`` body."""

BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "recheck.stamp": _recheck_stamp,
        "recheck.verify": _recheck_verify,
    }
)
