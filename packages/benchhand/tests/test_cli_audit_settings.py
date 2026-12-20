# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The audit's retention and rotation from the ``[audit]`` table of ``benchhand.toml`` (spec 011, FR-047 and
FR-071; spec 009, FR-072; bead bhn-3ncn). Each test writes the table into a temp project, builds the edge as
``main()`` does and calls a tool through its chain, so the loader's value reaches ``AuditStep``.

There is no ``budget_bytes`` or ``lock_wait_ms``: the loader retires both (``settings.retired_key``), and the audit
is held by its retention in days and its rotation size only."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from benchhand.cli.edge import Edge, EdgeFailed, require_known_limits
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.middleware import CallState, Envelope
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from test_cli_project import CONFIG_TOOL, _project, _write_registry, project_app

MakeEdge = Callable[..., Edge]


def _edge(make_edge: MakeEdge, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, audit_table: str) -> Edge:
    project = _project(tmp_path / "project")
    (project / "benchhand.toml").write_text(audit_table, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return make_edge(
        ["--project", "project"],
        app=project_app,
        bodies={CONFIG_TOOL: lambda _inputs: _ok_body},
        registry_folder=_write_registry(tmp_path / "tools", CONFIG_TOOL),
    )


def _ok_body(_call: CallState) -> Envelope:
    return Envelope(
        status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
    )


def _call(edge: Edge) -> None:
    envelope = edge.call(CONFIG_TOOL, b"{}")
    assert envelope.status is EnvelopeStatus.ok, envelope.findings


def _aged(folder: Path, name: str, days: int) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("{}\n")
    then = time.time() - days * 86_400
    os.utime(path, (then, then))
    return path


@pytest.mark.parametrize(
    ("retention_days", "kept"), [(2, False), (5, True)], ids=["two days removes it", "five days keeps it"]
)
def test_retention_days_in_the_project_file_decides_which_audit_files_are_removed(
    retention_days: int, kept: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge
) -> None:
    edge = _edge(make_edge, tmp_path, monkeypatch, f"[audit]\nretention_days = {retention_days}\n")
    old = _aged(tmp_path / "project" / AUDIT_PATH, "2020-01-01.jsonl", days=3)

    _call(edge)

    assert old.exists() is kept


@pytest.mark.parametrize(
    ("table", "names"),
    [("[audit]\nrotate_bytes = 1000\n", ["{day}.1.jsonl", "{day}.jsonl"]), ("", ["{day}.jsonl"])],
    ids=["a small rotation size rotates", "the default does not"],
)
def test_rotate_bytes_in_the_project_file_decides_when_a_file_rotates(
    table: str, names: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge
) -> None:
    edge = _edge(make_edge, tmp_path, monkeypatch, table)
    day = f"{datetime.now(UTC):%Y-%m-%d}"

    _call(edge)
    _call(edge)

    folder = tmp_path / "project" / AUDIT_PATH
    assert sorted(path.name for path in folder.iterdir()) == [name.format(day=day) for name in names]


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        (
            '[audit]\nretention_days = "ten"\n',
            ("settings.invalid_value", "benchhand.toml line 2: audit.retention_days must be an integer"),
        ),
        (
            "# note\n[audit]\nrotate_bytes = 0\n",
            (
                "settings.limit_out_of_range",
                "benchhand.toml line 3: audit.rotate_bytes is out of range: it must be 1 to 134217728 bytes",
            ),
        ),
    ],
    ids=["a string", "below the minimum"],
)
def test_an_invalid_audit_value_is_refused_by_the_loader_with_its_line(
    table: str,
    expected: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_edge: MakeEdge,
) -> None:
    edge = _edge(make_edge, tmp_path, monkeypatch, table)

    with pytest.raises(EdgeFailed) as refused:
        require_known_limits(edge, ["version"])

    assert [(finding.code, finding.message) for finding in refused.value.findings] == [expected]
