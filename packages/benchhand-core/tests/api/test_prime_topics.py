# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Topic primes and unbound measurable requirements, through the shipped registry and chain on the lamp (beads
bhn-ve3j8 and bhn-mkq8o).

Each test reads what ``flow.guide`` and ``version.save`` serve, never a guide file, and holds it to the source it is
made from: the shipped flow's stages, the stage guides ``flow.guide`` serves with ``stage``, the tool registry and
the checks' table the save judges ``verified_by`` by.

About 2 s: one lamp save, a guide call per topic and three saves. PR-justified: it is the one guard that every topic
reaches the agent whole, within its budget, and that a measurable requirement left unbound is named at the save."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.codes import CODES
from benchhand_core.flow.loader import shipped_source
from benchhand_core.guide.topics import CROSS_TOPICS, STAGE_TOPIC_BUDGET_BYTES, TOPIC_BUDGET_BYTES
from benchhand_core.middleware.registry import v8_tool_names
from benchhand_core.project.checks.requirements import MEASURES
from benchhand_core.project.ulid import new_ulid
from project.save_support import saved, world

from api.test_build_tools import Server, make_server

TOOLISH = re.compile(r"`([a-z][a-z0-9_]*)\.(?!(?:py|toml|json|md)`)([a-z][a-z0-9_]*)`")
"""A backquoted dotted name, such as `record.edit` or `motion.hold`: a tool when its first word is a tool family and
it is no finding code, as `machine.missing` is, and no file, as `model.py` is."""
UNBOUND = "requirement.unbound"


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    lamp = world(tmp_path, lamp=True)
    found = make_server(tmp_path, lamp, saved(lamp.save("the lamp")).version)
    try:
        yield found
    finally:
        found.close()


def _stages() -> list[str]:
    return [each["id"] for each in tomllib.loads(shipped_source().decode("utf-8"))["stages"]]


def _guide(server: Server, **arguments: Any) -> dict[str, Any]:
    answer = server.call("flow.guide", arguments)
    assert answer["status"] == "ok", answer
    return answer["payload"]


def test_the_overview_lists_every_stage_then_every_cross_cutting_topic_and_the_project_s_stage(
    server: Server,
) -> None:
    """bhn-ve3j8: the topics are the flow's stages in order, then the cross-cutting ones, and the overview names the
    stage the lamp is at, whose topic ``benchhand prime`` prints after the map."""
    assert server.call("project.open", {"folder": str(server.folder)})["status"] == "ok"
    overview = _guide(server, overview=True)
    stages = _stages()
    cross = [each.topic for each in CROSS_TOPICS if each.topic not in stages]
    assert [each["topic"] for each in overview["topics"]] == stages + cross
    assert overview["stage"] == stages[0]
    assert all(f"`{each['topic']}`" in overview["overview"] for each in overview["topics"])


def test_every_topic_fits_its_budget_and_names_only_tools_the_registry_holds(server: Server) -> None:
    """bhn-ve3j8: each topic is served whole within its budget, and a tool it names exists: a topic can't point the
    agent at a tool that was renamed or removed."""
    families = {name.partition(".")[0] for name in v8_tool_names()}
    stages = set(_stages())
    misfits = []
    for entry in _guide(server, overview=True)["topics"]:
        payload = _guide(server, topic=entry["topic"])
        size = len(payload["text"].encode())
        budget = STAGE_TOPIC_BUDGET_BYTES if entry["topic"] in stages else TOPIC_BUDGET_BYTES
        named = {f"{one}.{two}" for one, two in TOOLISH.findall(payload["text"]) if one in families} - set(
            CODES
        )
        if payload["topic"] != entry["topic"] or size > budget or named - v8_tool_names():
            misfits.append((entry["topic"], size, budget, sorted(named - v8_tool_names())))
    assert misfits == []


def test_a_stage_topic_is_the_stage_s_lead_guide_and_parts_adds_the_part_designer_s(server: Server) -> None:
    """bhn-ve3j8: a stage's topic is the steps ``flow.guide`` serves for that stage, one source; the ``parts`` topic
    goes on with the part designer's guide, which holds the minimal part and the kernels."""
    for stage in ("layout", "parts"):
        steps = _guide(server, stage=stage)["steps"].strip()
        assert _guide(server, topic=stage)["text"].startswith(steps), stage
    designer = _guide(server, stage="parts", role="cad-part-designer")["steps"].strip()
    assert _guide(server, topic="parts")["text"].rstrip().endswith(designer)


def test_the_requirements_topic_and_the_map_list_each_measuring_check_with_its_quantity_and_subject(
    server: Server,
) -> None:
    """bhn-mkq8o: the map and the requirements topic list every check that measures a quantity, with the subject it
    takes, from the table the save judges by."""
    texts = [_guide(server, overview=True)["overview"], _guide(server, topic="requirements")["text"]]
    for check, measure in MEASURES.items():
        line = f"`{check}` measures `{measure.quantity}`, on `{measure.subject}`"
        assert all(line in text for text in texts), check


def test_an_unknown_topic_is_refused_with_the_overview_as_the_next_action(server: Server) -> None:
    answer = server.call("flow.guide", {"topic": "no-such-topic"})
    assert answer["status"] == "refused"
    assert [each["code"] for each in answer["findings"]] == ["guide.topic_unknown"]
    assert [(each["tool"], each["arguments"]) for each in answer["next_actions"]] == [
        ("flow.guide", {"overview": True})
    ]


def test_a_topic_wins_over_the_stage_role_and_unit(server: Server) -> None:
    alone = _guide(server, topic="fits")
    assert _guide(server, topic="fits", stage="detail", role="cad-part-designer", compact=True) == alone


def _unbound(server: Server, requirements: str) -> dict[str, str]:
    """The ``requirement.unbound`` warnings the save's ``references`` check reports for the lamp with
    ``requirements`` added, by requirement id, each as its action."""
    with (server.folder / "requirements.toml").open("a", encoding="utf-8") as file:
        file.write(requirements)
    answer = server.call("version.save", {"op_id": new_ulid(), "message": "requirements"})
    assert answer["status"] == "ok", answer
    references = next(each for each in answer["payload"]["checks"] if each["check"] == "references")
    found = references["report"]["findings"]
    return {
        each["subject"]: each["action"]
        for each in found
        if each["code"] == UNBOUND and each["status"] == "warn"
    }


def test_a_save_warns_of_a_measurable_requirement_with_no_verified_by_and_names_its_check(
    server: Server,
) -> None:
    """bhn-mkq8o: the walkthrough's build volume and holding requirements, one named by its text and one by its
    quantity, and a mass in grams, warn with the check that measures each in the action. A requirement bound to its
    check, a thickness in mm that no check measures, and the mass of a load an arm supports don't warn."""
    found = _unbound(
        server,
        '\n[REQ-101]\ntext = "Each printed part fits the printer\'s build volume"\npriority = "must"\n'
        '\n[REQ-102]\ntext = "The arm keeps its pose with the head on"\npriority = "must"\nquantity = "drift"\n'
        '\n[REQ-103]\ntext = "The head is at most 50 g"\npriority = "should"\n'
        '\n[REQ-104]\ntext = "The base weighs at most 300 g"\npriority = "should"\nquantity = "mass"\n'
        'limit = { max = 300, unit = "g" }\nverified_by = [{ check = "mass_target", subject = "LMP-0001" }]\n'
        '\n[REQ-105]\ntext = "The shelf is 18 mm thick"\npriority = "must"\n'
        '\n[REQ-106]\ntext = "The arm supports a 0.8 kg head at full reach"\npriority = "must"\n',
    )
    assert sorted(found) == ["REQ-101", "REQ-102", "REQ-103"]
    for req, check in (
        ("REQ-101", "fdm.fits_build_volume"),
        ("REQ-102", "motion.hold"),
        ("REQ-103", "mass_target"),
    ):
        assert f'check = "{check}", subject = "{MEASURES[check].subject}"' in found[req], found[req]
