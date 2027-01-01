# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``project.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools.project_open import NewBinding, project_open_body
from benchhand_core.tools.wiring.shared import built_factory, placeholder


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
    gate = getattr(inputs, "init_gate", None)
    binding = None if settle is None and gate is None else NewBinding(settle, gate)
    return built_factory(lambda: project_open_body(inputs.session, builds, client, written, binding))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "project.open": _project_open,
        # M5.7 slice (f2): spec 005's profile tools read the old layout's record; slice (h) drops their contracts.
        "project.check_profile": placeholder("project.check_profile"),
        "project.questions": placeholder("project.questions"),
        "project.record_profile": placeholder("project.record_profile"),
    }
)
