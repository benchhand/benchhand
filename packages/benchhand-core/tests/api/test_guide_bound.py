# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The live flow.guide of the lamp fits the result bound at every shipped stage, for every role the stage names,
through the shipped registry and chain on the ``mcp`` surface (FR-037, FR-063; bead ``bhn-bn3w.9.7``).

A guide over the bound less the chain's reserve leaves as ``chain.result.over_bound``, a fallback with no payload,
so a stage guide that grows past it stops guiding the agent that asked. On main before PR #1602, the parts lead's
guide was 0 bytes under the budget: a version id or condition reason one character longer fell back. Each reply
here is ``ok``, holds its own guide payload, and stays a tenth of the budget under it, so that a longer version
id, condition reason or finding still fits. Each role's reply also holds its own section: a lead's reply carries
no unit's section. The bound is a byte count, not a timing ceiling.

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
HEADROOM_TENTHS = 9
"""A reply is at most this many tenths of the budget: a tenth stays free for the parts of a reply that grow with
the record (bead ``bhn-x0197``)."""
LEAD_NEXT_TOOLS = ["env.doctor", "version.save", "model.build"]
"""The next actions of the lamp's parts guide for the lead."""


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
    """Why the guide ``answer`` isn't a whole live guide of ``stage`` for ``role`` with its headroom, or None."""
    payload = answer.get("payload") or {}
    size = len(to_json(answer))
    if answer["status"] != "ok" or "truncated" in answer or payload.get("role") != role:
        return f"{stage}/{role}: {answer['status']}, {[each['code'] for each in answer.get('findings', [])]}"
    if payload.get("stage") != stage or "conditions" not in payload:
        return f"{stage}/{role}: not the live guide of the stage: {sorted(payload)}"
    if size * 10 > BUDGET_BYTES * HEADROOM_TENTHS:
        return f"{stage}/{role}: {size} bytes, over {HEADROOM_TENTHS} tenths of the budget {BUDGET_BYTES}"
    return None


def _owner(stage: str, role: str, answer: dict[str, Any]) -> str | None:
    """Why the steps of ``answer`` aren't the section of ``role`` itself, or None. A lead's section opens with its
    goal, and a unit's section with the line that names the role it briefs."""
    steps = str(answer["payload"]["steps"])
    opening = next(line for line in steps.splitlines()[1:] if line.strip())
    if role == "lead":
        return None if opening.startswith("Goal: ") else f"{stage}/lead: opens with {opening[:40]!r}"
    named = opening.startswith("You are ") and f"`{role}`" in opening
    return None if named else f"{stage}/{role}: opens with {opening[:60]!r}, not the section of {role}"


def _stray(stage: str, replies: dict[str, dict[str, Any]]) -> list[str]:
    """The roles of ``stage`` whose section the lead's reply holds whole, or the same as the lead's."""
    lead = str(replies["lead"]["payload"]["steps"])
    return [
        f"{stage}: the lead's reply holds {role}'s section"
        for role, answer in replies.items()
        if role != "lead" and str(answer["payload"]["steps"]) in lead
    ]


def test_every_shipped_stage_s_live_guide_fits_the_bound_with_room_and_gives_each_role_its_own_section(
    server: Server,
) -> None:
    settings = (server.folder / "benchhand.toml").read_text(encoding="utf-8")
    assert "[flow]" not in settings
    stages = _stages()
    assert len(stages) == 13
    problems: list[str] = []
    for stage, roles in stages:
        _at(server, settings, stage)
        replies = {role: server.call("flow.guide", {"role": role}) for role in roles}
        for role, answer in replies.items():
            problems += [
                found for found in (_misfit(stage, role, answer), _owner(stage, role, answer)) if found
            ]
        if not problems:
            problems += _stray(stage, replies)
    assert problems == []


def test_the_parts_lead_guide_arrives_whole_with_the_save_and_build_actions(server: Server) -> None:
    """The chain keeps the whole payload and the actions of a guide that fits its budget, and replaces them with
    ``result.retrieve`` when it doesn't: the parts lead's guide is the longest, so it must stay a tenth under it."""
    settings = (server.folder / "benchhand.toml").read_text(encoding="utf-8")
    _at(server, settings, "parts")
    answer = server.call("flow.guide", {"role": "lead"})
    assert answer["status"] == "ok"
    assert "truncated" not in answer
    assert set(answer["payload"]) >= {"stage", "goal", "role", "steps", "tools", "conditions", "fidelity"}
    assert [action["tool"] for action in answer["next_actions"]] == LEAD_NEXT_TOOLS
    assert "result.over_bound" not in [each["code"] for each in answer["findings"]]
    assert len(to_json(answer)) * 10 <= (RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES) * 9
