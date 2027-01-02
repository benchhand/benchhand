# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rc.11 design walkthrough's guide findings, through the shipped registry and chain on the lamp (beads
bhn-6p7we, bhn-kycoq, bhn-9z7ad, bhn-fbxmp, bhn-jas5j, bhn-ymorx, bhn-t7y8r, bhn-4nv94, bhn-ic2be, bhn-wzuto and bhn-qmp47).

Each test reads what ``flow.guide`` serves, never a guide file, and holds it to the source the guide must not copy:
the shipped flow's transitions, the contracts' examples, the tool registry and the kernel contract.

About 1 s: one lamp save, then a guide call per stage. PR-justified: it is the one guard that the served guidance
agrees with the flow, the contracts and the registry it is made from."""

from __future__ import annotations

import http.client
import json
import re
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit

import pytest
import yaml
from benchhand_contracts import schema_at
from benchhand_contracts.models.project.decision_schema import ProjectApprovalChannel
from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_core.flow.loader import shipped_source
from benchhand_core.guide.bootstrap import BOOTSTRAP_MESSAGE, INSTRUCTIONS_BUDGET_BYTES, server_instructions
from benchhand_core.kernel.part_plan import DEFAULT_KERNEL
from benchhand_core.middleware.registry import served_tool_names, v8_tool_names
from benchhand_core.project.ulid import new_ulid
from project.save_support import saved, world
from project.test_explorations import PNG
from pydantic_core import to_json

from api.test_build_tools import Server, make_server

FENCE = re.compile(
    r"^```(?P<language>[a-z]+) (?P<source>\S+)(?: (?P<index>[0-9]+))?\n(?P<body>.*?)^```$", re.M | re.S
)
"""A served example: its language, the contract ``$id`` or shipped example it comes from, and its body."""
MAP_BUDGET_BYTES = 8_192
"""The most the whole agent map may hold: it is read once, at the start."""


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    lamp = world(tmp_path, lamp=True)
    found = make_server(tmp_path, lamp, saved(lamp.save("the lamp")).version)
    try:
        yield found
    finally:
        found.close()


def _flow() -> dict[str, Any]:
    return tomllib.loads(shipped_source().decode("utf-8"))


def _targets(stage: str) -> list[str]:
    return [edge["to"] for edge in _flow()["transitions"] if edge["from"] == stage]


def _roles() -> list[tuple[str, str]]:
    return [(each["id"], role) for each in _flow()["stages"] for role in each["guides"]]


def _at(server: Server, stage: str) -> None:
    """The lamp at ``stage``, its session bound to it again."""
    config = server.folder / "benchhand.toml"
    text = re.sub(r"(?ms)^\[flow\]\n.*?(?=^\[|\Z)", "", config.read_text(encoding="utf-8"))
    config.write_text(f'{text}\n[flow]\nstage = "{stage}"\n', encoding="utf-8")
    assert server.call("project.open", {"folder": str(server.folder)})["status"] == "ok"


def _guide(server: Server, **arguments: Any) -> dict[str, Any]:
    answer = server.call("flow.guide", arguments)
    assert answer["status"] == "ok", answer
    return answer


def _steps(server: Server, stage: str, role: str = "lead") -> str:
    return str(_guide(server, stage=stage, role=role)["payload"]["steps"])


def test_the_live_guide_lists_the_stages_flow_advance_may_move_to_and_a_wrong_one_is_refused_naming_them(
    server: Server,
) -> None:
    """bhn-6p7we: at each stage the guide's transitions are the flow's, the lead's steps name each one as the `to`
    of `flow.advance`, and a `to` no transition reaches is refused with the ones that do."""
    wrong: dict[str, list[str]] = {}
    for stage in [each["id"] for each in _flow()["stages"]]:
        _at(server, stage)
        payload = _guide(server)["payload"]
        assert payload.get("transitions") == _targets(stage), stage
        steps = str(payload["steps"])
        wrong |= {stage: [to for to in _targets(stage) if f"with `to` set to `{to}`" not in steps]}
    assert {stage: missing for stage, missing in wrong.items() if missing} == {}
    _at(server, "ground")
    refused = server.call("flow.advance", {"op_id": new_ulid(), "to": "specify"})
    assert refused["status"] == "refused"
    assert "flow.no_transition" in [each["code"] for each in refused["findings"]]
    (then,) = [action for action in refused["next_actions"] if action["tool"] == "flow.guide"]
    assert _guide(server, **then.get("arguments", {}))["payload"]["transitions"] == _targets("ground")


def test_every_served_example_is_the_contract_s_own_example(server: Server) -> None:
    """bhn-kycoq: each example fence that any stage serves any role is, once parsed, an example of the contract it
    names, never a hand-written copy."""
    copies: list[str] = []
    seen = 0
    for stage, role in _roles():
        for fence in FENCE.finditer(_steps(server, stage, role)):
            if fence["source"].startswith("example:"):
                continue
            seen += 1
            examples = schema_at(fence["source"])["examples"]
            parsed = tomllib.loads(fence["body"]) if fence["language"] == "toml" else _other(fence)
            if parsed not in examples:
                copies.append(f"{stage}/{role}: {fence['source']}")
    assert seen >= len({stage for stage, _ in _roles()}) - 1
    assert copies == []


def _other(fence: re.Match[str]) -> object:
    return json.loads(fence["body"]) if fence["language"] == "json" else yaml.safe_load(fence["body"])


def test_the_part_designer_is_served_a_part_that_saves_with_no_error(server: Server) -> None:
    """bhn-fbxmp: the served part designer's guide holds a `part.toml` and a `model.py`; written into the lamp as a
    new part, the save reports no error for it. Its model imports each kernel name by name, never with ``*``
    (bhn-xsy5u): an agent's editor can't resolve the kernel, so a star import flags every name as undefined."""
    fences = {
        fence["language"]: fence["body"]
        for fence in FENCE.finditer(_steps(server, "parts", "cad-part-designer"))
    }
    assert set(fences) >= {"toml", "python"}
    assert "from build123d import Box, Part, Pos" in fences["python"] and "import *" not in fences["python"]
    part = server.folder / "parts" / "LMP-0099"
    part.mkdir()
    # The example's model imports the default kernel and the guide tells the designer to name the kernel a part
    # builds on; the lamp builds on another, so the part names the default as its own `kernel`.
    (part / "part.toml").write_text(f'kernel = "{DEFAULT_KERNEL.value}"\n{fences["toml"]}', encoding="utf-8")
    (part / "model.py").write_text(fences["python"], encoding="utf-8")
    answer = server.call("version.save", {"op_id": new_ulid(), "message": "the guide's example part"})
    assert answer["status"] == "ok", answer
    errors = [
        each
        for each in answer["findings"]
        if each["severity"] == "error" and "LMP-0099" in to_json(each).decode()
    ]
    assert errors == []


def test_the_concept_guides_promise_a_sketch_comparison_and_never_3d(server: Server) -> None:
    """bhn-jas5j, bhn-wzuto and bhn-ggtmx: the concept stage's guide and the agent map describe the comparison as
    sketches on the Design page, and never as variants in 3D, which a round's actions don't build."""
    overview = str(_guide(server, overview=True)["payload"]["overview"])
    concept = _steps(server, "concept")
    assert "compares the variants in 3D" not in concept
    assert "sketch" in concept and "Design page" in concept
    assert "Design page" in overview
    assert "a tag that stays" in concept and "a tag that stays" in overview
    assert "serve.start" in [action["tool"] for action in _at_concept(server)["next_actions"]]


def _at_concept(server: Server) -> dict[str, Any]:
    _at(server, "concept")
    return _guide(server)


@pytest.mark.enable_socket
def test_a_concept_round_shows_its_sketches_through_the_actions_it_returns(server: Server) -> None:
    """bhn-jas5j and bhn-ggtmx: on a project with two concepts and no build, following the round's own next actions,
    a save the user approved then the viewer, gives a saved version whose exploration answer holds both sketches,
    each one a file the viewer serves. Opening the exploration returns no action; the save needs the user's yes."""
    _at(server, "concept")
    created = server.call(
        "record.write_exploration",
        {"op_id": new_ulid(), "action": "create", "title": "Shades", "question": "Which?"},
    )
    assert created["status"] == "ok", created
    assert [each["tool"] for each in created["next_actions"]] == []
    for name in ("low", "high"):
        (server.folder / f"{name}.png").write_bytes(PNG)
    concepts = [
        {"id": "low", "label": "Low base", "status": "open"},
        {"id": "high", "label": "High base", "status": "open"},
    ]
    exploration = created["payload"]["exploration"]
    added = server.call(
        "record.write_exploration",
        {
            "op_id": new_ulid(),
            "action": "add_round",
            "exploration": exploration,
            "round": {"title": "First sketches", "stage": "concept", "concepts": concepts},
            "sketches": [{"concept": "low", "from": "low.png"}, {"concept": "high", "from": "high.png"}],
        },
    )
    assert added["status"] == "ok", added
    save, serve = added["next_actions"]
    assert (save["tool"], save["needs_user"], serve["tool"]) == ("version.save", True, "serve.start")
    saved_round = server.call("version.save", {**save["arguments"], "op_id": new_ulid()})
    assert saved_round["status"] == "ok", saved_round
    started = server.call("serve.start", serve["arguments"])
    assert started["status"] == "ok", started
    try:
        address = urlsplit(started["payload"]["url"])
        version = saved_round["payload"]["version"]
        status, body = _get(address, f"/api/explorations/{exploration}?version={version}")
        assert status == 200, body[:400]
        (round_one,) = json.loads(body)["rounds"]
        sketches = {each["id"]: each["sketch"] for each in round_one["concepts"]}
        assert all(sketches.values()), sketches
        assert [_get(address, each["url"]) for each in sketches.values()] == [(200, PNG), (200, PNG)]
    finally:
        server.call("serve.stop", {})


def _get(address: SplitResult, path: str) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection(address.hostname or "127.0.0.1", address.port, timeout=30)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def test_a_compact_guide_leaves_out_the_steps_and_tools_and_keeps_the_rest(server: Server) -> None:
    """bhn-ymorx: `compact` drops the steps and tools the agent read already, says so, and keeps the stage, the
    transitions and the next actions; `stage` previews another stage's guide."""
    _at(server, "parts")
    whole, compact = _guide(server), _guide(server, compact=True)
    assert "steps" not in compact["payload"] and "tools" not in compact["payload"]
    assert compact["payload"]["compact"] is True
    kept = {key: value for key, value in whole["payload"].items() if key not in ("steps", "tools")}
    assert {key: value for key, value in compact["payload"].items() if key != "compact"} == kept
    assert compact["next_actions"] == whole["next_actions"]
    assert len(to_json(compact)) * 2 < len(to_json(whole))
    preview = _guide(server, stage="detail")["payload"]
    assert (preview["stage"], preview["reference"]) == ("detail", True)


def test_overview_wins_over_the_other_arguments(server: Server) -> None:
    """bhn-4nv94: the contract says `overview` ignores the other arguments, and the served answer does."""
    alone = _guide(server, overview=True)["payload"]
    assert _guide(server, overview=True, compact=True, stage="detail", role="lead")["payload"] == alone
    assert _guide(server, overview=True, role="no-such-role")["payload"] == alone


def test_the_approve_note_says_which_channel_fits_each_place_the_user_answers(server: Server) -> None:
    """bhn-t7y8r: the served note of `record.approve_decision` names each channel the contract allows, so an
    answer given in another tool has a channel."""
    _at(server, "parts")
    notes = {tool["tool"]: tool["note"] for tool in _guide(server)["payload"]["tools"]}
    note = notes["record.approve_decision"]
    assert [each.value for each in ProjectApprovalChannel if f"`{each.value}`" not in note] == []


def test_the_agent_map_lists_every_stage_tool_and_kernel_within_its_budget(server: Server) -> None:
    """bhn-4nv94 and bhn-ic2be: the map names each stage with the stages it moves to, each tool an agent may call,
    the default kernel and every kernel, and fits its budget. The part designer's guide names the kernels too. The
    map names a build's files by the job ``model.build`` returned (bhn-y7jka: an agent read the oldest job's)."""
    overview = str(_guide(server, overview=True)["payload"]["overview"])
    assert len(overview.encode()) <= MAP_BUDGET_BYTES
    assert "`.benchhand/tmp/job-<job_id>/`" in overview
    assert [tool for tool in v8_tool_names() if f"`{tool}`" not in overview] == []
    for stage in [each["id"] for each in _flow()["stages"]]:
        line = next(each for each in overview.splitlines() if re.match(rf"\d+\. `{stage}`", each))
        assert all(f"`{to}`" in line for to in _targets(stage)), line
    kernels = [f"`{DEFAULT_KERNEL.value}` unless", *(f"`{each.value}`" for each in KernelName)]
    designer = _steps(server, "parts", "cad-part-designer")
    assert [k for k in kernels if k not in overview] == [] and [k for k in kernels if k not in designer] == []


def test_the_initialize_instructions_open_with_the_bootstrap_and_give_the_map_in_brief() -> None:
    """bhn-4nv94: the instructions hold the bootstrap message first, then every stage and tool family, within their
    budget. The stdio server sends them byte for byte (packages/benchhand/tests/api/test_server_stdio.py)."""
    text = server_instructions(("kernel-tools", "jobs-start"))
    assert text.startswith(BOOTSTRAP_MESSAGE)
    assert len(text.encode()) <= INSTRUCTIONS_BUDGET_BYTES
    families = {tool.partition(".")[0] for tool in v8_tool_names()}
    assert [family for family in sorted(families) if f"`{family}`" not in text] == []
    assert [each["id"] for each in _flow()["stages"] if each["id"] not in text] == []


def test_the_instructions_and_the_map_name_only_the_tools_a_run_serves() -> None:
    """bhn-nipd6: with every flag off the instructions leave out the family of tools a flag gates (`model`), and the
    registry's served set holds no flagged tool; the flags the edge turns on bring them back."""
    every = ("kernel-tools", "jobs-start")
    off, on = server_instructions(()), server_instructions(every)
    assert served_tool_names(every) == v8_tool_names()
    assert {tool for tool in v8_tool_names() - served_tool_names(())} >= {"jobs.start", "model.build"}
    assert "`model`" in on and "`model`" not in off
