# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stage guides that ``benchhand mcp`` serves, judged against the tools the same server lists and against what
those tools do (PR #1711 review r1; bead bhn-8riz8).

Each test talks to ``serve()`` through the scripted stdio client of ``test_server_stdio``, with the shipped flags, or,
for a build, the server of ``test_server_build``, whose fixture kernel builds a copy of ``tests/fixtures/lamp-fdm``.
The guides are read as ``flow.guide`` serves them, never as files, and the tools are called as an agent calls them.

- A unit's edits are a proposal no saved version holds: a build of the version its brief named is attached and reads
  the saved bytes, never the edit, so no unit guide offers a build and the lead's acceptance is the build of the
  version it saves after the merge.
- ``record.read`` reads the project's files as they are now: an analyst that reads a version's load case first asks
  ``version.diff`` whether the files still hold that version, and a load changed from 10 N to 20 N since the save says
  they don't.
- A new project has no ``requirements.toml`` or ``interfaces.toml``, and ``record.edit`` refuses a file that doesn't
  exist, so the specify guide creates each with an editor first.
- Every dotted name a served guide puts in backticks, in its steps or in a tool's note, is a tool the server lists, a
  code the core defines, a check id or a payload field; ``jobs.start``, which the registry defines behind a flag the
  shipped flags leave off, is none of them."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
import typing
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import benchhand_core.flow as flow_package
import pytest
from benchhand import flags
from benchhand.cli.edge import build_edge
from benchhand_contracts.models.model.build_schema import BuildPayload
from benchhand_contracts.models.project.decision_schema import DecisionFile
from benchhand_core.checks.expected import DEFERRED, names
from benchhand_core.codes import CODES
from benchhand_core.middleware.registry import v8_tool_names
from benchhand_core.process.fdm.readback import PRINT_READBACK
from benchhand_core.project.checks.requirements import MEASURES
from pydantic import BaseModel
from test_server_build import (
    Served,
    World,
    _finished,
    _initialised,
    _locked,
    _no_freecad,
    _ok,
    _save,
    _serve,
    served,
    world,
)
from test_server_stdio import Client, host

__all__ = ["_locked", "_no_freecad", "served", "world"]  # the fixtures, imported so pytest finds them

SHIPPED = Path(flow_package.__file__).resolve().parent / "data"
STAGES = {
    stage["id"]: tuple(stage["guides"])
    for stage in tomllib.loads((SHIPPED / "flow.toml").read_text(encoding="utf-8"))["stages"]
}
TOOL_NOTES = SHIPPED / "guides" / "tools.md"

REFERENCE = re.compile(r"`([a-z][a-z_]*(?:\.[a-z0-9_*]+)+)`")
"""A dotted name in backticks: a tool, a code, a check or a payload field. A version such as `v0.1.0` isn't one."""
FILE_SUFFIXES = (".toml", ".py", ".md", ".json", ".csv", ".pdf", ".yaml", ".txt", ".zip")
FIELD_OWNERS: Mapping[str, type[BaseModel]] = {"attach": BuildPayload, "approval": DecisionFile}
"""The payload field a guide may name by its dotted path, by its first segment: `attach.outcome` of a build's
payload, and `approval.status` and `approval.decision_sha256` of a decision."""
CHECK_IDS = frozenset(each.check for each in DEFERRED) | frozenset(MEASURES) | {PRINT_READBACK}

LOAD_CASE = '\n[[load_case]]\nid = "head"\nfixed = ["mount_slots"]\nforces = [{{ feature = "seat", n = [0.0, 0.0, {n}] }}]\n'
PROPOSAL = "\n# A unit's proposal: a wall it thickened, not yet in any saved version.\n"


# --- the names a served guide uses -------------------------------------------------------------------------------------


def _models(annotation: object) -> list[type[BaseModel]]:
    """The models an annotation such as ``BuildAttach | None`` names."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [model for arg in typing.get_args(annotation) for model in _models(arg)]


def _is_field(name: str) -> bool:
    """Whether ``name`` is a field path of a payload in ``FIELD_OWNERS``, such as `attach.outcome`."""
    head, _, tail = name.partition(".")
    owner = FIELD_OWNERS.get(head)
    if owner is None or head not in owner.model_fields:
        return False
    return any(tail in model.model_fields for model in _models(owner.model_fields[head].annotation))


def _is_check(name: str) -> bool:
    return name in CHECK_IDS or (name.endswith(".*") and any(names(name, check) for check in CHECK_IDS))


def unknown_references(text: str, tools: Iterable[str]) -> list[str]:
    """Each dotted name in backticks in ``text`` that is no listed tool, no code, no check and no payload field."""
    listed = set(tools)
    found = [name for name in REFERENCE.findall(text) if not name.endswith(FILE_SUFFIXES)]
    known = (lambda name: name in listed, CODES.__contains__, _is_check, _is_field)
    return sorted({name for name in found if not any(each(name) for each in known)})


def _listed(client: Client) -> set[str]:
    return {tool["name"] for tool in client.request("tools/list", {})["result"]["tools"]}


def _guide(client: Client, stage: str, role: str) -> dict[str, Any]:
    payload = _ok(client.call("flow.guide", {"stage": stage, "role": role}))
    assert payload["stage"] == stage
    return payload


def _served_text(payload: Mapping[str, Any]) -> tuple[str, str]:
    """The served steps and the served tools' notes."""
    return str(payload["steps"]), "\n".join(str(tool["note"]) for tool in payload["tools"])


def _tool_notes() -> dict[str, str]:
    text = TOOL_NOTES.read_text(encoding="utf-8")
    parts = re.split(r"^## (\S+)\n", text, flags=re.MULTILINE)
    return {parts[index]: parts[index + 1].strip() for index in range(1, len(parts), 2)}


@dataclass(frozen=True)
class Guides:
    """What one unbound server with the shipped flags lists and serves: its tools, the guide for each stage and
    role, the agent map and the text of each topic."""

    listed: set[str]
    stages: dict[tuple[str, str], Any]
    overview: str
    topics: dict[str, str]


@pytest.fixture(scope="module")
def guides(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Guides]:
    """Everything ``Guides`` holds, read through one client, which the tests of this module share."""
    base = tmp_path_factory.mktemp("guides")
    work = base / "work"
    work.mkdir()
    client = Client(build_edge(None, host(work, base), server=True))
    try:
        stages = {
            (stage, role): _guide(client, stage, role) for stage, roles in STAGES.items() for role in roles
        }
        overview = _ok(client.call("flow.guide", {"overview": True}))
        topics = {
            entry["topic"]: str(_ok(client.call("flow.guide", {"topic": entry["topic"]}))["text"])
            for entry in overview["topics"]
        }
        yield Guides(_listed(client), stages, str(overview["overview"]), topics)
    finally:
        client.end_input()


def test_every_name_a_served_guide_uses_in_its_steps_or_notes_is_a_listed_tool_a_code_a_check_or_a_field(
    guides: Guides,
) -> None:
    listed, served = guides.listed, guides.stages
    problems = {}
    for (stage, role), payload in served.items():
        steps, notes = _served_text(payload)
        offered = {tool["tool"] for tool in payload["tools"]}
        bad = unknown_references(f"{steps}\n{notes}", listed) + sorted(offered - listed)
        bad += [tool["tool"] for tool in payload["tools"] if not str(tool["note"]).strip()]
        if bad:
            problems[f"{stage}/{role}"] = bad
    assert problems == {}
    assert len(served) == sum(len(roles) for roles in STAGES.values())


def test_every_name_the_served_map_and_topics_use_is_a_listed_tool_a_code_a_check_or_a_field(
    guides: Guides,
) -> None:
    """bhn-ve3j8 and bhn-nipd6: the agent map and each topic, as each stage's guide, name only what the server
    lists or the core defines, so none can point the agent at a tool or a code that was renamed, removed or left
    off by a flag (`jobs.start`)."""
    texts = {"overview": guides.overview, **guides.topics}
    assert guides.topics, "the server served no topic"
    problems = {name: bad for name, text in texts.items() if (bad := unknown_references(text, guides.listed))}
    assert problems == {}


def test_the_served_map_names_every_tool_the_server_lists_and_not_one_a_flag_leaves_off(
    guides: Guides,
) -> None:
    """bhn-nipd6: the map's family lines hold each tool the server lists and no other; with the shipped flags, which
    leave `jobs.start` off, the `jobs` line holds the other jobs tools."""
    named = set(REFERENCE.findall(guides.overview))
    assert sorted(name for name in guides.listed if f"`{name}`" not in guides.overview) == []
    assert "jobs.start" not in guides.listed and "jobs.start" not in named
    assert {"jobs.status", "jobs.result"} <= named


def test_tools_md_holds_a_note_only_for_a_tool_the_registry_defines(guides: Guides) -> None:
    """Every note's heading is a tool an agent may call on a v8 project, whatever the run's flags turn on; and the
    shipped flags leave `jobs.start` out of the list."""
    assert sorted(set(_tool_notes()) - v8_tool_names()) == []
    assert "jobs.start" not in guides.listed


# --- the guides of a run with kernel-tools off -------------------------------------------------------------------

KERNEL_TOOLS = "kernel-tools"
TURNED_OFF = f"the feature flag `{KERNEL_TOOLS}` is off in this run"
CODE_TOOL = re.compile(r"`(model\.[a-z_]+)(?:\([^`\n]*\))?`( \(off\))?")
"""A model tool in backticks, and the mark that follows it when it is off."""


def _flags(folder: Path, *, kernel_tools: bool) -> Path:
    document = json.loads(flags.FLAGS_FILE.read_text(encoding="utf-8"))
    document["flags"][KERNEL_TOOLS]["defaultVariant"] = "on" if kernel_tools else "off"
    path = folder / f"flags-{KERNEL_TOOLS}-{kernel_tools}.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _model_mentions(text: str) -> list[tuple[str, bool]]:
    """Each model tool ``text`` names in backticks, with whether it is marked off, outside the closing paragraphs
    that say how to turn each off tool on. A file such as `model.py` is no tool."""
    prose = "\n".join(line for line in text.splitlines() if not line.startswith("Off: "))
    tools = v8_tool_names()
    return [(name, bool(mark)) for name, mark in CODE_TOOL.findall(prose) if name in tools]


@pytest.mark.parametrize("kernel_tools", [False, True], ids=["kernel-tools-off", "kernel-tools-on"])
def test_a_guide_marks_each_tool_a_flag_leaves_off_and_says_how_to_turn_it_on(
    kernel_tools: bool, world: World, served: list[Served]
) -> None:
    """GPT r1 on PR #1840, P1: with `kernel-tools` off, `tools/list` holds no model tool, and the map, the analysis
    guide and its notes, the analysis and fea topics and a live unmet build condition each mark every model tool
    they name off and say how to turn the flag on, while the server instructions name no `model` family. With the
    flag on, each names `model.build` plainly and none says off."""
    world = replace(world, flags=_flags(world.tmp_path, kernel_tools=kernel_tools))
    _initialised(world, served)
    with (world.lamp / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write('\n[flow]\nstage = "parts"\n')
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    client = server.client

    listed = _listed(client)
    analysis = _guide(client, "analysis", "lead")
    texts = {
        "map": str(_ok(client.call("flow.guide", {"overview": True}))["overview"]),
        "analysis steps": _served_text(analysis)[0],
        "analysis notes": _served_text(analysis)[1],
        **{
            topic: str(_ok(client.call("flow.guide", {"topic": topic}))["text"])
            for topic in ("analysis", "fea")
        },
    }
    live = client.call("flow.guide", {})
    [build] = [each for each in live["payload"]["conditions"] if each["next"].startswith("model.build")]
    unmet = [each for each in live["findings"] if each["code"] == "flow.condition_unmet"]
    instructions = str(client.initialized["result"]["instructions"])

    assert ("model.build" in listed) is kernel_tools
    assert ("`model`" in instructions) is kernel_tools
    offered = {action["tool"] for action in live["next_actions"]} | {
        tool["tool"] for tool in analysis["tools"]
    }
    assert ("model.build" in offered) is kernel_tools
    assert build["result"] != "pass" and build["next"] in {each["action"] for each in unmet}
    for name, text in texts.items():
        mentions = _model_mentions(text)
        assert ("model.build", not kernel_tools) in mentions or name == "analysis notes", name
        assert all(off is not kernel_tools for _, off in mentions), (name, mentions)
        assert (TURNED_OFF in text) is (bool(mentions) and not kernel_tools), name
    if kernel_tools:
        assert build["next"] == "model.build"
    else:
        assert build["next"].startswith("model.build (off): ") and TURNED_OFF in build["next"]
        assert not {name for name in listed if name.startswith("model.")}


@pytest.mark.parametrize(
    ("where", "planted"),
    [
        ("steps", "1. Start the build with `jobs.start`, then read it."),
        ("steps", "1. Read the case with `analysis.nonexistent`."),
        ("notes", "Use it as `jobs.start` would."),
        ("notes", "It reads what `analysis.nonexistent` gives."),
    ],
    ids=[
        "disabled-tool-in-a-step",
        "unknown-name-in-a-step",
        "disabled-tool-in-a-note",
        "unknown-name-in-a-note",
    ],
)
def test_a_planted_name_in_a_step_or_a_note_is_reported(where: str, planted: str, guides: Guides) -> None:
    listed = guides.listed
    payload = guides.stages[("analysis", "lead")]
    steps, notes = _served_text(payload)
    if where == "steps":
        steps = f"{steps}\n{planted}"
    else:
        tools = [{**tool, "note": f"{tool['note']} {planted}"} for tool in payload["tools"]]
        notes = _served_text({**payload, "tools": tools})[1]
    name = REFERENCE.search(planted)
    assert name is not None
    assert unknown_references(_served_text(payload)[0] + _served_text(payload)[1], listed) == []
    assert unknown_references(f"{steps}\n{notes}", listed) == [name.group(1)]


def test_the_name_check_keeps_codes_checks_fields_and_files_apart_from_tools() -> None:
    text = "`record.missing` `fea.*` `drawing.sheet` `attach.outcome` `approval.decision_sha256` `part.toml` `v0.1.0`"
    assert unknown_references(text, ()) == []
    assert unknown_references("`attach.verdict` `approval.colour`", ()) == [
        "approval.colour",
        "attach.verdict",
    ]


# --- a unit's proposal and the build that judges it ----------------------------------------------------------------


def _build(server: Served, version: str) -> dict[str, Any]:
    """The kept result payload of a build of ``version``, once its job ended."""
    job_id = server.call("model.build", {"version": version})["job"]["jobId"]
    assert _finished(server, job_id)["status"] == "succeeded"
    return _ok(server.call("jobs.result", {"job_id": job_id}))["result"]["payload"]


def _model_digest(world: World, payload: Mapping[str, Any], pn: str) -> str:
    """The sha256 of the part's `model.py` in the source the build's job materialised and built from."""
    job = world.lamp / ".benchhand" / "tmp" / f"job-{payload['job_id']}"
    return hashlib.sha256((job / "source" / "parts" / pn / "model.py").read_bytes()).hexdigest()


def _bound(world: World, served: list[Served]) -> Served:
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    return server


@pytest.mark.parametrize("stage", ["parts", "detail"])
def test_a_unit_s_unsaved_edit_is_never_in_the_attached_build_of_the_version_its_brief_named(
    stage: str, world: World, served: list[Served]
) -> None:
    """PR #1711 review r1, P0: the unit edits its parts and the build of the version its brief named still attaches,
    from the saved bytes. That build is no evidence for the edit, so the served unit offers no build and claims none,
    and the lead judges the delivery on the build of the version it saves after the merge, which reads the edit."""
    server = _bound(world, served)
    base = _save(server)
    model = world.lamp / "parts" / "LMP-0004" / "model.py"
    saved = hashlib.sha256(model.read_bytes()).hexdigest()
    model.write_text(model.read_text(encoding="utf-8") + PROPOSAL, encoding="utf-8")
    proposed = hashlib.sha256(model.read_bytes()).hexdigest()

    old = _build(server, base)

    assert (old["version"], old["attach"]["outcome"]) == (base, "attached")
    assert _model_digest(world, old, "LMP-0004") == saved != proposed
    unit = _guide(server.client, stage, "cad-part-designer")
    assert {tool["tool"] for tool in unit["tools"]} == {"record.read"}
    assert "claim no build, check result" in " ".join(str(unit["steps"]).split())
    for lead_stage in ("parts", "detail", "reconcile"):
        lead = " ".join(str(_guide(server.client, lead_stage, "lead")["steps"]).split())
        assert "a build of the version its brief named doesn't hold its edits" in lead, lead_stage
        assert "is the one `version.save` returned" in lead, lead_stage
    merged = _ok(
        server.call("version.save", {"message": "The unit's proposal", "op_id": "01JH0000000000000000000002"})
    )

    new = _build(server, str(merged["version"]))

    assert (new["version"], new["attach"]["outcome"]) == (merged["version"], "attached")
    assert _model_digest(world, new, "LMP-0004") == proposed


def test_an_analyst_never_reads_a_load_changed_since_the_save_as_the_built_version_s(
    world: World, served: list[Served]
) -> None:
    """PR #1711 review r1, P0: the version is saved with a 10 N load and the files now hold 20 N. `record.read` gives
    20 N, so the served analyst compares the version with the files first, and `version.diff` lists the change: the
    analyst reads nothing as the version's load and reports the analysis unavailable."""
    part = world.lamp / "parts" / "LMP-0001" / "part.toml"
    part.write_text(part.read_text(encoding="utf-8") + LOAD_CASE.format(n="-10.0"), encoding="utf-8")
    server = _bound(world, served)
    version = _save(server)
    part.write_text(part.read_text(encoding="utf-8").replace("-10.0", "-20.0"), encoding="utf-8")
    analyst = _guide(server.client, "analysis", "cad-analyst")
    steps = " ".join(str(analyst["steps"]).split())

    read = _ok(server.call("record.read", {"path": "parts/LMP-0001/part.toml"}))
    diff = _ok(server.call("version.diff", {"from": version, "to": "@working"}))

    assert "-20.0" in read["text"] and "-10.0" not in read["text"]
    forces = [
        (change["before"][0]["n"][2], change["after"][0]["n"][2])
        for change in diff["changes"]
        if (change["kind"], change.get("field")) == ("load_case", "forces")
    ]
    assert forces == [(-10, -20)], diff["changes"]
    assert {"version.diff", "record.read"} <= {tool["tool"] for tool in analyst["tools"]}
    assert steps.index("`version.diff`") < steps.index("read the case with `record.read`")
    assert "When it lists any change, or gives an error" in steps and "`RESULT: NO-RESULT`" in steps


def test_a_new_project_s_requirements_and_interfaces_are_created_with_an_editor_before_record_edit(
    tmp_path: Path,
) -> None:
    """PR #1711 review r1, P0: a project that `init` just made holds no `requirements.toml` or `interfaces.toml`, and
    `record.edit` refuses a file that doesn't exist with `record.missing`. The served specify guide creates each with
    an editor first; `record.edit` then changes it."""
    work, folder = tmp_path / "work", tmp_path / "bracket"
    work.mkdir()
    folder.mkdir()
    client = Client(build_edge(None, host(work, tmp_path), server=True))
    try:
        _ok(client.call("project.open", {"folder": str(folder), "init": True}))
        assert not (folder / "requirements.toml").exists() and not (folder / "interfaces.toml").exists()
        steps = " ".join(str(_guide(client, "specify", "lead")["steps"]).split())
        empty = hashlib.sha256(b"").hexdigest()

        refused = client.call("record.edit", {"path": "requirements.toml", "start": empty, "text": "\n"})

        assert refused["status"] == "error"
        assert [each["code"] for each in refused["findings"]] == ["record.missing"]
        assert not (folder / "requirements.toml").exists()
        assert "create the file with your own editor first, then change it with `record.edit`" in steps
        assert "Create the file with your own editor when the project has none" in steps
        (folder / "requirements.toml").write_text("", encoding="utf-8")
        start = _ok(client.call("record.read", {"path": "requirements.toml"}))["sha256"]
        text = '[REQ-001]\ntext = "Holds the head"\npriority = "must"\n'
        edited = client.call("record.edit", {"path": "requirements.toml", "start": start, "text": text})
        assert edited["status"] == "ok", edited
    finally:
        client.end_input()
