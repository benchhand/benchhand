# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools.version_parts import version_parts_body
from benchhand_core.tools.version_seal import version_seal_body
from benchhand_core.tools.version_verify import version_verify_body
from benchhand_core.tools.wiring.shared import built_factory

_version_verify = built_factory(version_verify_body)
"""Spec 003's ``version.verify`` body. It reads the project root from each call."""

_version_parts = built_factory(version_parts_body)
"""Spec 003's ``version.parts`` body. It reads the project root from each call."""


def _version_seal(inputs: RunInputs) -> ToolBody:
    """Spec 003's ``version.seal`` body. A seal over the long-call threshold, or with a key, runs as a job of the
    run's job service."""
    return built_factory(lambda: version_seal_body(jobs=inputs.jobs))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "version.parts": _version_parts,
        "version.seal": _version_seal,
        "version.verify": _version_verify,
    }
)
