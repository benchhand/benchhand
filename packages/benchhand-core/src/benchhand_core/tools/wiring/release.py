# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``release.*`` tools' body factories (design-v8.7 §5 Release; M4.5, M4.6 and M5.3)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.project.approver import configured_name
from benchhand_core.tools.release_tools import (
    release_approve_body,
    release_compose_body,
    release_prepare_body,
    release_withdraw_body,
)
from benchhand_core.tools.wiring.shared import built_factory


def _release_prepare(inputs: RunInputs) -> ToolBody:
    """``release.prepare``, the gate view of a version and its kept build, its digest, and the approver a call
    that omits ``by`` gets."""
    return built_factory(lambda: release_prepare_body(configured_name(inputs.config())))(inputs)


def _release_approve(inputs: RunInputs) -> ToolBody:
    """``release.approve``, the user's approval of a release, on the project the session bound."""
    return built_factory(lambda: release_approve_body(inputs.session, configured_name(inputs.config())))(
        inputs
    )


def _release_compose(inputs: RunInputs) -> ToolBody:
    """``release.compose``, the zip and the release tag of an approved release, on the project the session bound."""
    return built_factory(lambda: release_compose_body(inputs.session))(inputs)


def _release_withdraw(inputs: RunInputs) -> ToolBody:
    """``release.withdraw``, the pending release cleared, on the project the session bound (bead bhn-dvcjf.3)."""
    return built_factory(lambda: release_withdraw_body(inputs.session))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "release.approve": _release_approve,
        "release.compose": _release_compose,
        "release.prepare": _release_prepare,
        "release.withdraw": _release_withdraw,
    }
)
