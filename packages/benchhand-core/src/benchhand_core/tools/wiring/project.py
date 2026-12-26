# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``project.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools.profile_tools import (
    project_check_profile_body,
    project_questions_body,
    project_record_profile_body,
)
from benchhand_core.tools.project_open import project_open_body
from benchhand_core.tools.wiring.shared import built_factory


def _project_open(inputs: RunInputs) -> ToolBody:
    """The ``project.open`` body over the run's session, the ``session`` of the edge's inputs, the runner of the
    versions an open queues, its ``builds`` when it has one, the calling client's state, its ``client`` when it
    has one, what an open that wrote ``benchhand.toml`` tells, its ``settings_written`` when it has one, and how a new
    binding reads its settings, its ``settle_binding`` when it has one (spec 014, FR-027, FR-029, FR-040; design-v8.7
    §5 Open; beads bhn-9v7xw, bhn-04j49)."""
    builds = getattr(inputs, "builds", None)
    client = getattr(inputs, "client", None)
    written = getattr(inputs, "settings_written", None)
    settle = getattr(inputs, "settle_binding", None)
    return built_factory(lambda: project_open_body(inputs.session, builds, client, written, settle))(inputs)


_project_questions = built_factory(project_questions_body)
"""Spec 005's ``project.questions`` body. It reads the project root from each call."""

_project_record_profile = built_factory(project_record_profile_body)
"""Spec 005's ``project.record_profile`` body."""

_project_check_profile = built_factory(project_check_profile_body)
"""Spec 005's ``project.check_profile`` body."""

BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "project.open": _project_open,
        "project.check_profile": _project_check_profile,
        "project.questions": _project_questions,
        "project.record_profile": _project_record_profile,
    }
)
