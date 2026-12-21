# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's downgrade for an unlisted FreeCAD selection, over the FreeCAD provider's runner (spec 015, FR-009,
FR-052; bead bhn-jr6le; spec 010's bead bhn-dfpt).

The provider only reports. Spec 010's host starts the test-only ``cad-app`` provider under a stand-in ``freecadcmd``
that the locator found with a given selection status, and every job here succeeds. The host keeps the status of the
selection and gives UNKNOWN for each verdict of an ``unlisted`` one, or one whose status is missing or unknown to it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand_core.providers.calls import HookOutcome
from freecad_stand_in import (
    WAIT,
    World,
    host_over,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture
)

UNLISTED_REASON = (
    "the FreeCAD in use isn't known to be supported or deprecated, so none of its verdicts counts"
)


@pytest.fixture
def worlds() -> Iterator[list[World]]:
    made: list[World] = []
    yield made
    for world in made:
        world.host.close()


def succeeding_job_under(tmp_path: Path, worlds: list[World], status: str | None) -> HookOutcome:
    """The outcome of a ``cad-app/drawing`` call whose job succeeds, under a selection with ``status``."""
    world = host_over(tmp_path, make_stand_in(tmp_path / "freecad"), status=status)
    worlds.append(world)
    lease = world.lease()
    return lease.call("cad-app/drawing", world.params(world.out_dir(), mode="ok")).result(WAIT)


@pytest.mark.parametrize("status", ["supported", "deprecated"])
def test_a_listed_selection_keeps_the_hooks_own_verdict(
    tmp_path: Path, worlds: list[World], status: str
) -> None:
    outcome = succeeding_job_under(tmp_path, worlds, status)

    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert outcome.findings == ()


def test_unlisted_selection_gives_unknown_on_hook_success(tmp_path: Path, worlds: list[World]) -> None:
    """A job that succeeded under an ``unlisted`` selection is UNKNOWN, never PASS: the call itself still succeeded,
    its output is the job's own, and the host's finding says why."""
    outcome = succeeding_job_under(tmp_path, worlds, "unlisted")

    assert outcome.failure is None
    assert outcome.coverage == "unknown"
    assert outcome.reason == UNLISTED_REASON
    assert outcome.result is not None
    assert outcome.result["coverage"] == {"status": "unknown", "reason": UNLISTED_REASON}
    assert outcome.result is not None
    assert outcome.result["output"] == {"mode": "ok"}
    assert [finding.diagnostic for finding in outcome.findings] == ["freecad-unlisted"]


@pytest.mark.parametrize(
    "status", [None, "removed", "something-new", ""], ids=["none", "removed", "new", "empty"]
)
def test_missing_status_gives_unknown(tmp_path: Path, worlds: list[World], status: str | None) -> None:
    """A selection with no status, or one the host doesn't know, counts as ``unlisted`` (FR-052)."""
    outcome = succeeding_job_under(tmp_path, worlds, status)

    assert outcome.failure is None
    assert outcome.coverage == "unknown"
    assert outcome.reason == UNLISTED_REASON
    assert [finding.diagnostic for finding in outcome.findings] == ["freecad-unlisted"]
