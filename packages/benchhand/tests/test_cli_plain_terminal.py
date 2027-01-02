# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``plain_terminal`` fixture (conftest.py) pins the help's width wherever the tests run (bead bhn-8vt9p).

CI sets ``GITHUB_ACTIONS``, which makes Typer force a terminal. Rich gives a forced ``TERM=dumb`` terminal 80 columns
and ignores ``COLUMNS``, so a help line a test looks for wrapped in CI and not on a laptop: the provider mount's
``probe: Checks the provider`` test failed once the command list grew a longer name, and only there. ``FORCE_COLOR``
set to anything, ``0`` included, forces it the same way, so the tests below force it themselves."""

import pytest
import typer
import typer.rich_utils
from typer.testing import CliRunner

SUMMARY = (
    "Words a test looks for, long enough that an 80 column help panel has to wrap them onto a second line"
)
"""Longer than 80 columns, shorter than the width the fixture pins."""


def _help() -> str:
    app = typer.Typer()
    app.command("probe", help=SUMMARY)(lambda: None)
    app.command("probe-other", help=SUMMARY)(lambda: None)
    return CliRunner().invoke(app, ["--help"]).output


@pytest.mark.parametrize("forced", [False, True], ids=["plain", "forced-terminal"])
def test_a_help_summary_keeps_to_one_line_whether_or_not_typer_forces_a_terminal(
    forced: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(typer.rich_utils, "FORCE_TERMINAL", forced)
    assert SUMMARY in _help()
