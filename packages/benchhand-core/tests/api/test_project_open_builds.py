# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The builds an open starts by itself are bounded by what its payload can name (bead bhn-2folh; PR #1805 review
r1)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from benchhand_contracts.models.server.project_open_schema import ProjectOpenPayload
from benchhand_core.tools import project_open

QUEUED = 1001
"""One more queued version than the payload's ``builds`` names (``server/project-open``, at most 1,000)."""


class _Runner:
    """A runner that starts a job of each version it is given, and keeps what it was given."""

    def __init__(self) -> None:
        self.given: dict[str, str] = {}

    def dispatch(self, _context: Any, _root: Path, versions: Mapping[str, str]) -> Mapping[str, str]:
        self.given = dict(versions)
        return {version: f"job-{index}" for index, version in enumerate(versions)}


def test_an_open_that_queued_more_versions_than_its_payload_names_starts_only_as_many_and_reports_them(
    tmp_path: Path,
) -> None:
    """PR #1805 review r1 (P2): an open that queued 1,001 versions dispatches the first 1,000, in the queue's order,
    and its payload names each of them; the last stays queued for the next open (at ed83b73ee all 1,001 started, and
    the payload's 1,000-row bound then refused the open after it had)."""
    queued = {f"0.{index}.0": f"{index:040x}" for index in range(QUEUED)}
    opened = SimpleNamespace(
        settings_write=None, queued=tuple(queued), queued_commits=queued, folder=tmp_path
    )
    runner = _Runner()
    call = SimpleNamespace(context=None)

    started = project_open._after_open(call, opened, runner, lambda *_: None)  # type: ignore[arg-type]

    assert list(runner.given) == list(queued)[: QUEUED - 1]
    fields = {"root": str(tmp_path), "source": "project_open", "project_id": "01KDFZ8Q3M6V0R5T2N7XWJ4C9B"}
    builds = [
        {"version": version, "job_id": f"01KDG1JK4V2X6C8M0N{index:08d}"}
        for index, version in enumerate(started)
    ]
    assert (
        len(ProjectOpenPayload.model_validate({**fields, "read_only": False, "builds": builds}).builds or [])
        == 1000
    )
