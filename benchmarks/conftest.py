# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures of the CodSpeed benchmarks (`just codspeed`). Every input is built here, outside the measured region.

Each project is built from the reference lamp-arm record, converted once per session. The benchmarks read it and
write nothing into it, apart from the project lock a flow call takes."""

from __future__ import annotations

import copy
import functools
import shutil
from datetime import date
from pathlib import Path

import pytest
from bench_support import (
    SyntaxOnlyCel,
    add_fastening_steps,
    change_material_grade,
    convert_lamp_arm,
    grow_parts,
    prototype_flow_source,
    seal_legacy_version,
    verified_bundles,
)
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decision_writer import FlowDecisionWriter, declared_edges
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.transition import TransitionState
from benchhand_core.record import store
from benchhand_core.record.formats import parse_yaml

PART_COUNT = 50
FASTENING_STEPS = 400


@pytest.fixture(scope="session")
def lamp_arm_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A project root whose design/ is the lamp-arm record, converted to the current record version."""
    return convert_lamp_arm(tmp_path_factory.mktemp("lamp-arm-template"))


@pytest.fixture
def lamp_arm(tmp_path: Path, lamp_arm_template: Path) -> Path:
    """A fresh copy of the converted lamp-arm project."""
    root = tmp_path / "lamp-arm"
    shutil.copytree(lamp_arm_template, root)
    return root


@pytest.fixture
def lamp_arm_50_parts(lamp_arm: Path) -> Path:
    """The lamp arm grown to 50 parts and sealed as v1, then given a changed material grade, so the current record
    differs from the sealed version."""
    grow_parts(lamp_arm, PART_COUNT)
    seal_legacy_version(lamp_arm)
    change_material_grade(lamp_arm)
    return lamp_arm


@pytest.fixture
def lamp_arm_long_order(lamp_arm: Path) -> Path:
    """The lamp arm with 400 more steps, each fastening an occurrence of its own."""
    add_fastening_steps(lamp_arm, FASTENING_STEPS)
    return lamp_arm


@pytest.fixture(scope="session")
def intent_flow() -> LoadedFlow:
    """The prototype flow with the intent gate's selection requirement dropped, loaded."""
    load = load_flow(prototype_flow_source(), cel=SyntaxOnlyCel(), rule_lists=verified_bundles())
    assert load.flow is not None, load.issues
    return load.flow


@pytest.fixture
def parsed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The record store's YAML parse, kept per text for the process, as the flow tests keep it
    (packages/benchhand-core/tests/flow/conftest.py). One flow call reads the whole record about ten times, and the
    pure-Python parser would be most of what the flow benchmarks measure. The record benchmarks keep the real parse
    and measure it."""

    @functools.lru_cache(maxsize=4096)
    def parsed(text: str) -> object:
        return parse_yaml(text)

    def parse(text: str, *, line_offset: int = 0) -> object:
        if line_offset:
            return parse_yaml(text, line_offset=line_offset)
        return copy.deepcopy(parsed(text))

    monkeypatch.setattr(store, "parse_yaml", parse)


@pytest.fixture
def flow_state(lamp_arm: Path, intent_flow: LoadedFlow, parsed_once: None) -> TransitionState:
    """The flow's call state over the lamp-arm project, at its layout stage, with the parse cache warm."""
    writer = FlowDecisionWriter(declared_edges(intent_flow.flow))
    return TransitionState(
        WriteBoundary(lamp_arm, writer), intent_flow, SyntaxOnlyCel(), date(2026, 12, 11), legacy_record=True
    )
