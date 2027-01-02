# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stage a call's work is behind, on a custom flow (bead bhn-i7kb7; PR #1820 review, stage guidance): *behind*
follows the flow's transitions, not the order its stages are declared in, and the next stage it names is one
``flow.advance`` accepts from the current stage.

Each case takes the shipped ``flow.toml``'s stages and replaces its transitions, and reads the warning of a release's
work at a stage."""

from __future__ import annotations

import tomllib
from importlib.resources import files
from pathlib import Path

import pytest
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.project import stage_behind as module
from benchhand_core.project.stage_behind import RELEASE, stage_behind


def _flow(monkeypatch: pytest.MonkeyPatch, transitions: list[tuple[str, str]]) -> None:
    shipped = tomllib.loads(
        files("benchhand_core.flow").joinpath("data/flow.toml").read_text(encoding="utf-8")
    )
    shipped["transitions"] = [{"from": start, "to": end} for start, end in transitions]
    loaded = LoadedFlow(FlowFile.model_validate(shipped), (), shipped=False)
    monkeypatch.setattr(module, "project_flow", lambda _folder: loaded)


def test_the_next_stage_is_a_move_the_flow_has_and_the_count_follows_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # concept skips to the critique, which leads to the release: two moves, though eight stages are declared between.
    _flow(monkeypatch, [("concept", "critique"), ("critique", "release"), ("concept", "layout")])

    behind = stage_behind(tmp_path, "concept", RELEASE, "a release")

    assert behind is not None
    assert "2 stages on" in behind.finding.message
    assert "to critique first" in (behind.finding.action or "")


def test_a_stage_no_transition_leads_on_from_gives_no_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # bom is declared before the release, but no move leads out of it, so no flow.advance could follow a warning.
    _flow(monkeypatch, [("concept", "layout"), ("analysis", "release")])

    assert stage_behind(tmp_path, "bom", RELEASE, "a release") is None


def test_a_stage_in_a_loop_with_the_target_is_not_behind_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _flow(monkeypatch, [("reconcile", "release"), ("release", "reconcile")])

    assert stage_behind(tmp_path, "reconcile", RELEASE, "a release") is None
