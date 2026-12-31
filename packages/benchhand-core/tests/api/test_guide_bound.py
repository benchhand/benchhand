# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The live flow.guide of the lamp fits the result bound at every shipped stage, for every role the stage names,
through the shipped registry and chain on the ``mcp`` surface (FR-037, FR-063; bead ``bhn-bn3w.9.7``).

A guide over the bound less the chain's reserve leaves as ``chain.result.over_bound``, a fallback with no payload,
so a stage guide that grows past it stops guiding the agent that asked. On main before PR #1602, the parts lead's
guide was 0 bytes under the budget: a version id or condition reason one character longer fell back. Each reply
here is ``ok``, holds its own guide payload, and stays ``MARGIN_BYTES`` under the budget, so that a longer version
id, condition reason or finding still fits. The bound is a byte count, not a timing ceiling.

About 1 s: one lamp save and a guide call per stage and role. PR-justified: it is the one guard that each
shipped stage guide reaches the agent whole (FR-063), and a guide edit that breaks it fails the merge queue's
nightly run, after review."""

from __future__ import annotations

import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.flow.loader import shipped_source
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES
from project.save_support import saved, world
from pydantic_core import to_json

from api.test_build_tools import Server, make_server

BUDGET_BYTES = RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES
"""What the chain sends whole on the ``mcp`` surface: the bound less the chain's reserve."""
MARGIN_BYTES = 1024
"""The room each guide keeps under the budget for the parts of a reply that grow with the record."""
CLEAR_OF_BOUND_BYTES = RESULT_BOUND_BYTES // 10
"""No reply comes within a tenth of the result bound of it (bead ``bhn-x0197``)."""


def _stages() -> list[tuple[str, list[str]]]:
    """Each shipped stage's id, and the roles its guides name, lead first."""
    stages = tomllib.loads(shipped_source().decode("utf-8"))["stages"]
    return [(each["id"], sorted(each["guides"], key=lambda role: (role != "lead", role))) for each in stages]


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    lamp = world(tmp_path, lamp=True)
    found = make_server(tmp_path, lamp, saved(lamp.save("the lamp")).version)
    try:
        yield found
    finally:
        found.close()


def _at(server: Server, settings: str, stage: str) -> None:
    """The lamp at ``stage``, its session bound to it again with ``project.open``."""
    (server.folder / "benchhand.toml").write_text(
        f'{settings}\n[flow]\nstage = "{stage}"\n', encoding="utf-8"
    )
    opened = server.call("project.open", {"folder": str(server.folder)})
    assert opened["status"] == "ok", opened


def _misfit(stage: str, role: str, answer: dict[str, Any]) -> str | None:
    """Why the guide ``answer`` isn't a whole live guide of ``stage`` for ``role`` with the margin, or None."""
    payload = answer.get("payload") or {}
    size = len(to_json(answer))
    if answer["status"] != "ok" or "truncated" in answer or payload.get("role") != role:
        return f"{stage}/{role}: {answer['status']}, {[each['code'] for each in answer.get('findings', [])]}"
    if payload.get("stage") != stage or "conditions" not in payload:
        return f"{stage}/{role}: not the live guide of the stage: {sorted(payload)}"
    if size > BUDGET_BYTES - MARGIN_BYTES:
        return f"{stage}/{role}: {size} bytes, over {BUDGET_BYTES} less {MARGIN_BYTES}"
    if size > RESULT_BOUND_BYTES - CLEAR_OF_BOUND_BYTES:
        return (
            f"{stage}/{role}: {size} bytes, within {CLEAR_OF_BOUND_BYTES} of the bound {RESULT_BOUND_BYTES}"
        )
    return None


def _own_text(answer: dict[str, Any]) -> str:
    """The steps of a guide reply, which is the section its role fetched."""
    return str(answer["payload"]["steps"])


def test_a_lead_reply_carries_no_other_role_s_section_and_each_role_gets_its_own(server: Server) -> None:
    settings = (server.folder / "benchhand.toml").read_text(encoding="utf-8")
    stray: list[str] = []
    sectioned = 0
    for stage, roles in _stages():
        _at(server, settings, stage)
        lead = _own_text(server.call("flow.guide", {"role": "lead"}))
        for role in roles[1:]:
            own = _own_text(server.call("flow.guide", {"role": role}))
            if own != lead and own in lead:
                stray.append(f"{stage}: the lead's reply holds {role}'s section")
            sectioned += own != lead
    assert stray == []
    assert sectioned == 10


def test_every_shipped_stage_s_live_guide_fits_the_bound_with_room_for_each_role(server: Server) -> None:
    settings = (server.folder / "benchhand.toml").read_text(encoding="utf-8")
    assert "[flow]" not in settings
    stages = _stages()
    assert len(stages) == 13
    misfits: list[str] = []
    for stage, roles in stages:
        _at(server, settings, stage)
        for role in roles:
            found = _misfit(stage, role, server.call("flow.guide", {"role": role}))
            misfits += [found] if found is not None else []
    assert misfits == []
