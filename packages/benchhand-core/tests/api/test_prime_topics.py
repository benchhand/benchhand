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
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_core.checks.mass import mass_target
from benchhand_core.codes import CODES
from benchhand_core.flow.loader import shipped_source
from benchhand_core.guide.topics import CROSS_TOPICS, STAGE_TOPIC_BUDGET_BYTES, TOPIC_BUDGET_BYTES
from benchhand_core.middleware.registry import v8_tool_names
from benchhand_core.process.fdm.plates import Footprint, layout
from benchhand_core.project.checks.requirements import MEASURES
from benchhand_core.project.ulid import new_ulid
from benchhand_core.release.requirements import by_pair, requirements_met
from process.test_fdm import machine as fdm_machine
from process.test_fdm import measured, one, part_file
from project.save_support import saved, world

from api.test_build_tools import Server, make_server

TOOLISH = re.compile(r"`([a-z][a-z0-9_]*)\.(?!(?:py|toml|json|md)`)([a-z][a-z0-9_]*)`")
"""A backquoted dotted name, such as `record.edit` or `motion.hold`: a tool when its first word is a tool family and
it is no finding code, as `machine.missing` is, and no file, as `model.py` is."""
UNBOUND = "requirement.unbound"
MEASURED = {
    "mass_target": ("mass", "<PN>"),
    "no_interference": ("interference", "<instance-a>+<instance-b>"),
    "fdm.fits_build_volume": ("print_volume", "<PN>"),
    "joint_sweep": ("travel", "<joint>/<low|high>"),
    "fea.strength": ("safety_factor", "<PN>/<case>"),
    "fea.stiffness": ("displacement", "<PN>/<case>"),
    "motion.hold": ("drift", "<case>/<joint>"),
}
"""Each check that measures a quantity, with the quantity its result's ``measured`` names and the form of the
subject its results stand on, as the checks' own modules give them: ``mass_target`` on a part number, a pair of
instance paths for ``no_interference``, a joint's side, a part's load case, and a motion case's held joint."""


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
    """bhn-mkq8o: the map and the requirements topic list every check that measures a quantity, with the quantity
    its results carry and the subject they stand on, held to :data:`MEASURED`, not to the table they are made from."""
    texts = [_guide(server, overview=True)["overview"], _guide(server, topic="requirements")["text"]]
    assert sorted(MEASURES) == sorted(MEASURED)
    for check, (quantity, subject) in MEASURED.items():
        line = f"`{check}` measures `{quantity}`, on `{subject}`: "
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
    asked = {"stage": "detail", "role": "cad-part-designer", "compact": True, "unit": "LMP-0001"}
    assert _guide(server, topic="fits", **asked) == alone


def _saved(server: Server, requirements: str) -> dict[str, Any]:
    """The reply of a save of the lamp with ``requirements`` added."""
    with (server.folder / "requirements.toml").open("a", encoding="utf-8") as file:
        file.write(requirements)
    answer = server.call("version.save", {"op_id": new_ulid(), "message": "requirements"})
    assert answer["status"] == "ok", answer
    return answer


def _notes(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The ``requirement.unbound`` notes of a save's reply, by requirement id. Each is an ``info`` finding of the
    reply, and no check's result holds one, so none changes the ``references`` status a flow condition reads."""
    for check in answer["payload"]["checks"]:
        assert all(each["code"] != UNBOUND for each in check.get("report", {}).get("findings", [])), check
    notes = [each for each in answer["findings"] if each["code"] == UNBOUND]
    assert all(each["severity"] == "info" for each in notes), notes
    return {each["subject"]: each for each in notes}


def _references(answer: dict[str, Any]) -> str:
    return next(each["status"] for each in answer["payload"]["checks"] if each["check"] == "references")


def test_a_save_notes_a_measurable_requirement_with_no_verified_by_and_names_its_candidates(
    server: Server,
) -> None:
    """bhn-mkq8o: the walkthrough's build volume and holding requirements, one named by its text and one by its
    quantity, and a mass in grams, get a note naming each candidate check with its subject. A requirement bound to
    its check, a thickness in mm that no check measures, the mass of a load an arm supports, and a quantity that no
    check establishes get none. The notes leave the ``references`` status as it was."""
    before = _references(_saved(server, ""))
    answer = _saved(
        server,
        '\n[REQ-101]\ntext = "Each printed part fits the printer\'s build volume"\npriority = "must"\n'
        '\n[REQ-102]\ntext = "The arm keeps its pose with the head on"\npriority = "must"\nquantity = "drift"\n'
        '\n[REQ-103]\ntext = "The head is at most 50 g"\npriority = "should"\n'
        '\n[REQ-104]\ntext = "The base weighs at most 300 g"\npriority = "should"\nquantity = "mass"\n'
        'limit = { max = 300, unit = "g" }\nverified_by = [{ check = "mass_target", subject = "LMP-0001" }]\n'
        '\n[REQ-105]\ntext = "The shelf is 18 mm thick"\npriority = "must"\n'
        '\n[REQ-106]\ntext = "The arm supports a 0.8 kg head at full reach"\npriority = "must"\n'
        '\n[REQ-107]\ntext = "The lamp weighs little"\npriority = "may"\nquantity = "colour"\n',
    )
    found = _notes(answer)
    assert sorted(found) == ["REQ-101", "REQ-102", "REQ-103"]
    for req, check in (
        ("REQ-101", "fdm.fits_build_volume"),
        ("REQ-102", "motion.hold"),
        ("REQ-103", "mass_target"),
    ):
        assert f"{check} on {MEASURED[check][1]} measures " in found[req]["message"], found[req]
    assert _references(answer) == before


ASSEMBLED_MASS = (
    '\n[REQ-201]\ntext = "The assembled lamp weighs at most 1 kg"\npriority = "must"\nquantity = "mass"\n'
    'limit = { max = 1, unit = "kg" }\n'
)
ON_A_PLATE = '\n[REQ-202]\ntext = "Every part fits on the printer\'s build plate"\npriority = "must"\n'


def _mass(pn: str, grams: float) -> CheckResult:
    part = PartFile.model_validate(
        {
            "title": pn,
            "supply": "make",
            "material": "petg",
            "process": "fdm",
            "mass_target_g": grams,
            "hints": {"fdm": {"infill_pct": 100}},
        }
    )
    return mass_target(pn, part, grams, 10)


def test_a_check_narrower_than_the_requirement_is_a_candidate_whose_scope_says_so_never_an_edit(
    server: Server, tmp_path: Path
) -> None:
    """bhn-z7fc5: an assembled product's mass and a part that must fit a plate match ``mass_target`` and
    ``fdm.fits_build_volume`` by their words, though neither check covers them. The controls show why: two 600 g
    parts each pass ``mass_target`` and, bound to the 1 kg requirement, pass it, though the lamp weighs 1.2 kg; a
    195 mm part passes ``fdm.fits_build_volume`` on a 200 mm bed and is on no plate. So the note and every guide
    that lists the checks say that one judges a part alone and the other the raw build volume, and none tells the
    agent to bind either requirement, or to change its quantity."""
    heavy = [_mass("LMP-0001", 600), _mass("LMP-0002", 600)]
    assert [each.status for each in heavy] == [CheckResultStatus.pass_] * 2
    bound = RequirementsFile.model_validate(
        tomllib.loads(
            ASSEMBLED_MASS + 'verified_by = [{ check = "mass_target", subject = "LMP-0001" }, '
            '{ check = "mass_target", subject = "LMP-0002" }]\n'
        )
    )
    (met,) = requirements_met(bound, by_pair(heavy), {})
    assert met.status is CheckResultStatus.pass_
    wide = measured(box={"bounds_mm": {"min": [0, 0, 0], "max": [195, 195, 50]}})
    bed = fdm_machine(build_volume_mm=[200, 200, 200])
    assert one(tmp_path, part_file(), wide, bed)["fdm.fits_build_volume"].status is CheckResultStatus.pass_
    box = ((0.0, 0.0, 0.0), (195.0, 195.0, 50.0))
    assert layout("bed", [200, 200, 200], [Footprint("LMP-0004", "petg", box, None)]).unplaced == (
        "LMP-0004",
    )

    notes = _notes(_saved(server, ASSEMBLED_MASS + ON_A_PLATE))
    guides = [
        _guide(server, overview=True)["overview"],
        _guide(server, topic="requirements")["text"],
        _guide(server, topic="specify")["text"],
        _guide(server, topic="plates")["text"],
    ]
    mass_scope = ("one part", "never the sum of several parts or the assembled product")
    plate_scope = ("raw build volume", "never the usable plate area")
    for text in [notes["REQ-201"]["message"], *guides[:3]]:
        assert all(each in text for each in mass_scope), text
    for text in [notes["REQ-202"]["message"], *guides[:3]]:
        assert all(each in text for each in plate_scope), text
    assert "raw build volume, not the bed less its margin" in guides[3]
    for note in notes.values():
        assert "verified_by = [" not in note["message"] + note["action"]
        assert "bind a candidate only when it covers" in note["action"]
        assert "quantity" not in note["action"]
    for text in guides:
        assert "Bind a build-volume requirement" not in text
        assert "set `quantity` to" not in text
