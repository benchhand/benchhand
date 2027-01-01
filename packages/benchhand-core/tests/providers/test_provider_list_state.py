# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state ``provider.list`` gives a provider (beads bhn-sdf1k, bhn-3ed7c): ``ready`` only when its environment is
built and nothing it needs is missing, ``missing`` for a prerequisite that isn't there, and ``unknown`` for all that a
listing can't see, with a reason that says which. It is never ``ready`` on a guess."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.provider.protocol_schema import Needs
from benchhand_core.providers.discovery import Source
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, FreeCADNotFound
from benchhand_core.providers.environments.warmer import EnvironmentState
from benchhand_core.providers.inspection import ProviderInspection
from benchhand_core.tools.provider_list import state_of


def inspected(
    kind: str = "uv",
    authorization: str = "runnable",
    *,
    freecad: bool = False,
    failure: object = None,
) -> ProviderInspection:
    """A provider of environment ``kind``, the way the inspection reports it."""
    return ProviderInspection(
        name="thing",
        version="1.0.0",
        source=Source.BUILTIN,
        label="built in",
        authorization=authorization,  # type: ignore[arg-type]
        kinds=("cli",),
        hooks=(),
        environment=EnvironmentState("thing", "missing", "unavailable", failure=failure),  # type: ignore[arg-type]
        environment_kind=kind,
        builds_environment=kind == "uv",
        needs=Needs(freecad=freecad, chromium=False, network=False),
        cli=(),
        findings=(),
    )


FOUND = FreeCADInterpreter(
    Path("/opt/freecad/bin/freecadcmd"), status="supported", place="path", version="1.1.4"
)
ABSENT = FreeCADNotFound("No FreeCAD was found.", "run benchhand setup")


def test_a_built_environment_with_nothing_missing_is_ready_with_no_reason() -> None:
    assert state_of(inspected(), None, True) == ("ready", None, None)


def test_an_environment_that_isnt_built_is_unknown_and_says_what_builds_it() -> None:
    state, reason, fix = state_of(inspected(), None, False)

    assert state == "unknown"
    assert reason is not None and "isn't built" in reason
    assert fix is not None and "doctor --warm" in fix


def test_an_environment_nobody_could_read_is_unknown_never_ready() -> None:
    assert state_of(inspected(), None, None)[0] == "unknown"


def test_no_freecad_makes_a_provider_that_needs_it_missing_with_the_fix() -> None:
    state, reason, fix = state_of(inspected(freecad=True), ABSENT, True)

    assert (state, reason, fix is not None and "benchhand setup" in fix) == (
        "missing",
        "No FreeCAD was found.",
        True,
    )


@pytest.mark.parametrize("status", ["unlisted", None, "nonsense"])
def test_a_freecad_the_list_doesnt_hold_is_unknown_even_with_a_built_environment(status: str | None) -> None:
    found = FreeCADInterpreter(Path("/opt/freecad/bin/freecadcmd"), status=status)

    assert state_of(inspected(freecad=True), found, True)[0] == "unknown"


def test_a_freecad_provider_is_never_ready_because_its_environment_is_built_when_it_starts() -> None:
    state, reason, _fix = state_of(inspected("freecad"), FOUND, None)

    assert state == "unknown"
    assert reason is not None and "built when it starts" in reason


def test_a_provider_whose_last_build_failed_is_missing() -> None:
    assert state_of(inspected(failure=object()), None, True)[0] == "missing"


def test_a_provider_a_name_collision_refused_is_missing() -> None:
    assert state_of(inspected(authorization="refused"), None, True)[0] == "missing"


def test_a_provider_the_project_doesnt_select_is_unknown_and_says_so() -> None:
    state, reason, _fix = state_of(inspected(authorization="unselected"), None, True)

    assert (state, reason) == ("unknown", "the project doesn't select it, so nothing of it was looked at")


def test_a_system_provider_is_unknown_because_its_program_isnt_looked_for() -> None:
    assert state_of(inspected("system"), None, None)[0] == "unknown"
