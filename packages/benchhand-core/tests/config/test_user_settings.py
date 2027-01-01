# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``[user]`` table of ``benchhand.toml``: ``name`` is who the user is, for an approval whose call omits ``by``
(bead bhn-41rth). Only the user's own file sets it: a project's table is ignored with ``settings.user_only``, so a
committed file never names the approver. A name the contract refuses is dropped with a finding and gives no name."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.config import SETTINGS_INVALID_VALUE, SETTINGS_USER_ONLY, load_config
from benchhand_core.project.approver import configured_name

from .test_retired_keys import _only, _paths


def test_the_user_files_name_is_the_configured_name(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, user='[user]\nname = "Ada Lovelace"\n'))

    assert loaded.findings == ()
    assert configured_name(loaded.config) == "Ada Lovelace"


def test_a_project_files_user_table_warns_at_its_line_and_is_ignored(tmp_path: Path) -> None:
    project = '[flow]\nmax_issues = 5\n\n[user]\nname = "Mallory"\n'

    loaded = load_config(_paths(tmp_path, user='[user]\nname = "Ada Lovelace"\n', project=project))

    finding = _only(loaded.findings)
    assert (finding.code, finding.severity, finding.line, finding.pointer) == (
        SETTINGS_USER_ONLY,
        Severity.warning,
        4,
        "/user",
    )
    assert "Mallory" not in finding.message
    assert configured_name(loaded.config) == "Ada Lovelace"
    assert loaded.config.flow is not None and loaded.config.flow.max_issues == 5
    assert loaded.unusable == ()


def test_a_project_files_user_table_alone_gives_no_name(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, project='[user]\nname = "Mallory"\n'))

    assert _only(loaded.findings).code == SETTINGS_USER_ONLY
    assert configured_name(loaded.config) is None


def test_a_blank_name_is_refused_and_gives_no_name(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, user='[user]\nname = "  "\n'))

    assert _only(loaded.findings).code == SETTINGS_INVALID_VALUE
    assert configured_name(loaded.config) is None
