# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state ``provider.list`` gives a provider (beads bhn-sdf1k, bhn-3ed7c; PR #1816 review r1): ``missing`` for a
prerequisite a passive read shows isn't there, and ``unknown`` for everything else, with a reason that says what the
listing couldn't see. A listing runs no program, so it never says a provider runs: not even for an environment its
warm-up built and checked, whose provider can still lack what it runs outside it. Whether the commands are mounted
follows the mount's own rules."""

from __future__ import annotations

import pytest
from benchhand_contracts.models.provider.manifest_schema import CliItem
from benchhand_contracts.models.provider.protocol_schema import Needs
from benchhand_core.providers.discovery import Source
from benchhand_core.providers.environments.warmer import EnvironmentState
from benchhand_core.providers.inspection import ProviderInspection
from benchhand_core.tools.provider_list import mount_of, state_of


def inspected(  # noqa: PLR0913 - each keyword is one fact of the inspection
    kind: str = "uv",
    authorization: str = "runnable",
    *,
    freecad: bool = False,
    failure: object = None,
    availability: str = "unavailable",
    name: str = "thing",
    commands: bool = True,
) -> ProviderInspection:
    """A provider of environment ``kind``, the way the inspection reports it."""
    return ProviderInspection(
        name=name,
        version="1.0.0",
        source=Source.BUILTIN,
        label="built in",
        authorization=authorization,  # type: ignore[arg-type]
        kinds=("cli",),
        hooks=(),
        environment=EnvironmentState(name, "missing", availability, failure=failure),  # type: ignore[arg-type]
        environment_kind=kind,
        builds_environment=kind == "uv",
        needs=Needs(freecad=freecad, chromium=False, network=False),
        cli=(CliItem(name="probe", summary="Checks it"),) if commands else (),
        findings=(),
    )


@pytest.mark.parametrize("availability", ["ready", "prebuilt"])
def test_an_environment_the_warm_up_built_and_checked_is_still_unknown_never_ready(availability: str) -> None:
    """The warm-up's availability reruns the builder's whole check (marker, layout, records, pinned files), and it
    still says nothing of what the provider runs outside its environment, as gmsh and ccx are for CalculiX."""
    state, reason, fix = state_of(inspected(availability=availability), True)

    assert state == "unknown"
    assert "built and checked" in reason and "outside that environment" in reason
    assert fix == "Run benchhand thing probe to start it and check it."


def test_an_environment_a_listing_can_not_key_is_unknown_and_says_why() -> None:
    state, reason, fix = state_of(inspected(), None)

    assert state == "unknown"
    assert "neither Python nor uv" in reason
    assert fix is not None and "benchhand thing probe" in fix and "doctor --warm" in fix


@pytest.mark.parametrize("provider", [inspected(freecad=True), inspected("freecad")])
def test_no_freecad_executable_makes_a_provider_that_runs_under_it_missing(
    provider: ProviderInspection,
) -> None:
    state, reason, fix = state_of(provider, False)

    assert (state, "FREECADCMD" in reason) == ("missing", True)
    assert fix is not None and "benchhand setup" in fix


@pytest.mark.parametrize("present", [True, None])
def test_a_freecad_there_or_not_looked_for_is_unknown_since_only_a_launch_reads_its_version(
    present: bool | None,
) -> None:
    state, reason, _fix = state_of(inspected("freecad"), present)

    assert state == "unknown"
    assert "only a launch reads" in reason


def test_a_provider_whose_last_build_failed_is_missing() -> None:
    assert state_of(inspected(failure=object()), None)[0] == "missing"


def test_a_provider_a_name_collision_refused_is_missing() -> None:
    assert state_of(inspected(authorization="refused"), None)[0] == "missing"


def test_a_provider_the_project_doesnt_select_is_unknown_and_says_so() -> None:
    state, reason, _fix = state_of(inspected(authorization="unselected"), None)

    assert (state, reason) == ("unknown", "the project doesn't select it, so nothing of it was looked at")


def test_a_system_provider_is_unknown_because_its_program_isnt_run() -> None:
    assert state_of(inspected("system"), None)[0] == "unknown"


def test_a_runnable_provider_whose_name_no_core_command_takes_is_mounted() -> None:
    assert mount_of(inspected(), frozenset({"doctor"})) is None


@pytest.mark.parametrize(
    ("provider", "words"),
    [
        (inspected(name="providers"), "core command"),
        (inspected(name="completion"), "core command"),
        (inspected(authorization="unselected"), "doesn't select"),
        (inspected(authorization="refused"), "refused"),
        (inspected(commands=False), "declares no commands"),
    ],
)
def test_a_provider_the_mount_skips_says_why_its_commands_are_unreachable(
    provider: ProviderInspection, words: str
) -> None:
    reason = mount_of(provider, frozenset({"providers", "completion"}))

    assert reason is not None and words in reason
