# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The machine library, resolver and ``machine.*`` tools (design-v8.7 §7; §14 M2.5; bead bhn-gp6tx.6) [FI-2, C-57].

Each case calls a tool through the shipped registry and chain, as an MCP client does, with the user's home in the
test's own folder, so the library is ``<home>/.config/benchhand/machines.toml``. The project is the lamp fixture on
real git, opened by ``project.open``. An editor's save is made at a named fault point of the write, so no case has
timing in it."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.machines.library import read_library
from benchhand_core.machines.resolve import ResolvedMachine, resolve
from benchhand_core.machines.snapshot import snapshot_documents, snapshot_hashes
from benchhand_core.middleware import (
    BoundProject,
    CallContext,
    CallState,
    Chain,
    Envelope,
    JobServicePort,
    NoJobService,
    ProjectBinding,
    ProjectSession,
    ServerSession,
    Surface,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.slots import LIBRARY, read_slots
from benchhand_core.storage.lock import hold_library_lock
from git_support import lamp, plain_git, snapshot
from repo_support import CHECKOUT

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it

FLAGS = defined_flags(CHECKOUT / "packages" / "benchhand" / "src" / "benchhand" / "flags.json")
H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350}
H2D_TOML = b"""# my printers
[h2d]
process = "fdm"
build_volume_mm = [325, 320, 325]
nozzle_mm = [0.4]
hotend_max_c = 350
bed_max_c = 120  # from the vendor page

[h2d.calibrated]
min_feature_mm = 0.45
"""
EDITOR_TOML = H2D_TOML + b"\n# added by my editor\n"


class SessionSlot:
    """The session of the module's chain, swapped for each test, so the registry and chain are built once."""

    def __init__(self) -> None:
        self.current: ProjectSession = ServerSession()

    def binding(self) -> ProjectBinding | None:
        return self.current.binding()

    def bind(self, folder: Path, project: BoundProject | None = None) -> ProjectBinding:
        return self.current.bind(folder, project)

    def accepts(self, folder: Path) -> bool:
        return self.current.accepts(folder)

    def reserved(self, folder: Path) -> AbstractContextManager[None]:
        return self.current.reserved(folder)

    @property
    def v8_layout(self) -> bool:
        return True


@dataclass
class Inputs:
    """A run's inputs whose session and home folder a test swaps, so the registry and chain are built once."""

    session: SessionSlot = field(default_factory=SessionSlot)
    home: Path | None = None
    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    jobs: JobServicePort = field(default_factory=NoJobService)
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Chain]:
    inputs = Inputs()
    _registry, chain = build_chain(inputs, defined_flags=FLAGS, enabled_flags=FLAGS)
    return inputs, chain


@dataclass
class World:
    """A user's home with no library yet, and a call path through the chain."""

    chain: Chain
    home: Path

    @property
    def library(self) -> Path:
        return self.home / ".config" / "benchhand"

    def call(self, tool: str, arguments: dict[str, object]) -> dict[str, Any]:
        context = CallContext(
            project_root=None, session_id="s", call_id="c", benchhand_version="0.0.0", surface=Surface.mcp
        )
        result: Envelope = self.chain.call(tool, json.dumps(arguments).encode(), context)
        return result.model_dump(mode="json", exclude_none=True)


@pytest.fixture
def world(run: tuple[Inputs, Chain], tmp_path: Path) -> World:
    inputs, chain = run
    inputs.home = tmp_path / "home"
    inputs.session.current = ServerSession()
    return World(chain, inputs.home)


def _codes(result: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in result["findings"]]


def _with_library(world: World, data: bytes = H2D_TOML) -> Path:
    world.library.mkdir(parents=True)
    file = world.library / "machines.toml"
    file.write_bytes(data)
    return file


def _project(world: World, tmp_path: Path, *, machines: bool = True, override: str | None = None) -> Path:
    """The lamp project, opened by ``project.open`` for the world's session; ``machines`` False drops its
    ``[machines]`` table, and ``override`` is the text of its ``machines.toml``."""
    folder = lamp(tmp_path / "lamp")
    if not machines:
        text = (folder / "benchhand.toml").read_text()
        (folder / "benchhand.toml").write_text(text.replace('[machines]\nfdm = "h2d"\n\n', ""))
    if override is not None:
        (folder / "machines.toml").write_text(override)
    opened = world.call("project.open", {"folder": str(folder), "init": True})
    assert opened["status"] == "ok", opened
    return folder


# --- the resolver and the snapshot ------------------------------------------------------------------------------


def test_a_project_override_merges_field_by_field_and_each_field_names_its_source(
    world: World, tmp_path: Path
) -> None:
    _with_library(world)
    _project(
        world,
        tmp_path,
        override="[h2d]\nnozzle_mm = [0.4, 0.6]\n\n[h2d.calibrated]\nhole_offset_mm = 0.15\n",
    )

    shown = world.call("machine.show", {})

    assert shown["status"] == "ok", shown
    assert shown["payload"] == {
        "id": "h2d",
        "process": "fdm",
        "machine": {
            "process": "fdm",
            "build_volume_mm": [325, 320, 325],
            "nozzle_mm": [0.4, 0.6],
            "hotend_max_c": 350,
            "bed_max_c": 120,
            "calibrated": {"hole_offset_mm": 0.15, "min_feature_mm": 0.45},
        },
        "provenance": {
            "process": "library",
            "build_volume_mm": "library",
            "nozzle_mm": "project",
            "hotend_max_c": "library",
            "bed_max_c": "library",
            "calibrated.min_feature_mm": "library",
            "calibrated.hole_offset_mm": "project",
        },
    }


def test_an_id_the_library_lacks_must_be_complete_in_the_project_file() -> None:
    complete = resolve("shop", None, dict(H2D, process="fdm"))
    partial = resolve("shop", None, {"process": "fdm", "nozzle_mm": [0.4]})

    assert isinstance(complete, ResolvedMachine)
    assert dict(complete.provenance) == {
        "process": "project",
        "build_volume_mm": "project",
        "nozzle_mm": "project",
        "hotend_max_c": "project",
    }
    assert isinstance(partial, tuple)
    assert [(finding.code, finding.message.split(": ")[1]) for finding in partial] == [
        ("machine.invalid", "build_volume_mm"),
        ("machine.invalid", "hotend_max_c"),
    ]


def test_the_snapshot_holds_the_values_and_their_sources_and_the_manifest_the_hash_of_its_bytes() -> None:
    merged = resolve("h2d", dict(H2D, process="fdm"), {"nozzle_mm": [0.4, 0.6]})
    assert isinstance(merged, ResolvedMachine)

    documents = snapshot_documents({"fdm": merged})

    expected = (
        '{"format":"benchhand.machine.fdm/1","id":"h2d","machine":{"build_volume_mm":[325,320,325],'
        '"hotend_max_c":350,"nozzle_mm":[0.4,0.6],"process":"fdm"},"process":"fdm","provenance":'
        '{"build_volume_mm":"library","hotend_max_c":"library","nozzle_mm":"project","process":"library"}}'
    )
    assert documents == {".benchhand/version/machines/fdm.json": expected.encode()}
    assert snapshot_hashes({"fdm": merged}) == {"fdm": hashlib.sha256(expected.encode()).hexdigest()}


# --- machine.new ------------------------------------------------------------------------------------------------


def test_machine_new_with_fields_missing_returns_them_and_writes_nothing(
    world: World, tmp_path: Path
) -> None:
    before = snapshot(tmp_path)

    result = world.call("machine.new", {"process": "fdm", "id": "h2d", "fields": {"nozzle_mm": [0.4]}})

    assert result["status"] == "refused"
    assert _codes(result) == [
        "machine.field_missing",
        "machine.field_missing",
        "machine.field_unset",  # bed_max_c and materials, which a check reads (bead bhn-cx23l)
        "machine.field_unset",
    ]
    assert result["payload"] == {
        "id": "h2d",
        "process": "fdm",
        "written": False,
        "missing": [
            {
                "field": "build_volume_mm",
                "type": "list of 3 numbers",
                "help": "The build volume, [x, y, z], from the vendor's spec sheet",
                "example": [325, 320, 325],
                "unit": "mm",
            },
            {
                "field": "hotend_max_c",
                "type": "number",
                "help": "The hotend's highest temperature, from the vendor's spec sheet",
                "example": 350,
                "unit": "degC",
            },
        ],
    }
    assert [(action["tool"], action["arguments"]) for action in result["next_actions"]] == [
        ("machine.new", {"process": "fdm", "id": "h2d", "fields": {"nozzle_mm": [0.4]}})
    ]
    assert snapshot(tmp_path) == before


def test_machine_new_writes_a_complete_machine_to_a_new_library_and_refuses_the_same_id_again(
    world: World,
) -> None:
    written = world.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D})

    assert written["status"] == "ok", written
    assert written["payload"] == {
        "id": "h2d",
        "process": "fdm",
        "written": True,
        "machine": {"process": "fdm", **H2D},
        "missing": [],
    }
    file = world.library / "machines.toml"
    assert file.read_text() == (
        '[h2d]\nprocess = "fdm"\nbuild_volume_mm = [325, 320, 325]\nnozzle_mm = [0.4]\nhotend_max_c = 350\n'
    )
    again = world.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D})
    assert again["status"] == "refused"
    assert _codes(again) == ["machine.exists"]
    assert [action["tool"] for action in again["next_actions"]] == ["machine.edit"]
    assert file.read_text().count("[h2d]") == 1


def test_machine_new_adds_to_an_existing_library_and_keeps_the_users_comments(world: World) -> None:
    file = _with_library(world)

    result = world.call("machine.new", {"process": "fdm", "id": "mk4", "fields": H2D})

    assert result["status"] == "ok", result
    assert file.read_text() == H2D_TOML.decode() + (
        '\n[mk4]\nprocess = "fdm"\nbuild_volume_mm = [325, 320, 325]\nnozzle_mm = [0.4]\nhotend_max_c = 350\n'
    )


def test_machine_new_writes_nothing_for_a_machine_that_breaks_a_rule_across_fields(world: World) -> None:
    fields = dict(H2D, chamber_max_c=60)

    result = world.call("machine.new", {"process": "fdm", "id": "h2d", "fields": fields})

    assert result["status"] == "error"
    assert _codes(result) == ["machine.library_invalid"]
    assert "h2d" in result["findings"][0]["message"]
    assert not (world.library / "machines.toml").exists()


# --- machine.edit and the library's one-path write ---------------------------------------------------------------


def test_machine_edit_sets_fields_and_keeps_comments_and_the_bytes_it_replaced_as_the_only_copy(
    world: World,
) -> None:
    file = _with_library(world)

    result = world.call(
        "machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110, "calibrated": {"hole_offset_mm": 0.15}}}
    )

    assert result["status"] == "ok", result
    assert result["payload"]["changed"] == ["bed_max_c", "calibrated.hole_offset_mm"]
    assert file.read_text() == (
        H2D_TOML.decode()
        .replace("bed_max_c = 120  # from", "bed_max_c = 110  # from")
        .replace("min_feature_mm = 0.45\n", "min_feature_mm = 0.45\nhole_offset_mm = 0.15\n")
    )
    plans = sorted((world.library / "recovered").iterdir())
    assert len(plans) == 1
    slots = read_slots(world.library, plans[0].name, LIBRARY)
    assert not isinstance(slots, Finding)
    assert [(slot.record.path, slot.record.start_held_by, slot.file.read_bytes()) for slot in slots] == [
        ("machines.toml", "none", H2D_TOML)
    ]
    assert not list((world.library / ".tmp").iterdir())


def test_an_editor_save_during_machine_edit_is_a_write_conflict_and_its_bytes_stay(world: World) -> None:
    file = _with_library(world)

    def editor(point: str) -> None:
        if point == "plan.synced":
            saved = file.with_name(".machines.toml.editor")
            saved.write_bytes(EDITOR_TOML)
            os.rename(saved, file)

    with fault_hook(editor):
        conflict = world.call("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110}})

    assert conflict["status"] == "refused"
    assert _codes(conflict) == ["write.conflict"]
    assert file.read_bytes() == EDITOR_TOML
    assert [(action["tool"], action["arguments"]) for action in conflict["next_actions"]] == [
        ("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110}})
    ]
    retried = world.call("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110}})
    assert retried["status"] == "ok", retried
    assert file.read_text() == EDITOR_TOML.decode().replace("bed_max_c = 120", "bed_max_c = 110")


def test_the_next_machine_call_rolls_back_an_edit_that_a_kill_interrupted(world: World) -> None:
    file = _with_library(world)

    def killed(point: str) -> None:
        if point == "displaced":
            raise RuntimeError("the process died here")

    with fault_hook(killed):
        world.call("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110}})
    assert not file.exists()

    listed = world.call("machine.list", {})

    assert listed["status"] == "ok", listed
    assert file.read_bytes() == H2D_TOML
    assert [entry["id"] for entry in listed["payload"]["library"]] == ["h2d"]


def test_machine_edit_of_an_unknown_id_is_an_error_and_writes_nothing(world: World) -> None:
    file = _with_library(world)

    result = world.call("machine.edit", {"id": "mk4", "fields": {"bed_max_c": 110}})

    assert result["status"] == "error"
    assert _codes(result) == ["machine.not_found"]
    assert file.read_bytes() == H2D_TOML
    assert not (world.library / "recovered").exists()


# --- machine.list, machine.show and a project without a machine ---------------------------------------------------


def test_machine_list_shows_the_library_the_project_and_the_machine_in_use(
    world: World, tmp_path: Path
) -> None:
    _with_library(
        world,
        H2D_TOML
        + b'\n[mk4]\nprocess = "fdm"\nbuild_volume_mm = [250, 210, 220]\nnozzle_mm = [0.4]\nhotend_max_c = 290\n',
    )
    _project(world, tmp_path, override="[h2d]\nbed_max_c = 100\n")

    listed = world.call("machine.list", {})

    assert listed["status"] == "ok", listed
    assert listed["payload"] == {
        "library": [
            {"id": "h2d", "process": "fdm", "calibrated": True},
            {"id": "mk4", "process": "fdm", "calibrated": False},
        ],
        "project": ["h2d"],
        "in_use": [{"process": "fdm", "id": "h2d", "resolved": True}],
        "uncalibrated": ["mk4"],
    }
    assert listed["findings"] == []


def test_a_project_without_a_machine_gets_machine_missing_and_the_next_action_machine_new(
    world: World, tmp_path: Path
) -> None:
    _with_library(world)
    _project(world, tmp_path, machines=False)

    listed = world.call("machine.list", {})
    shown = world.call("machine.show", {})

    assert listed["status"] == "ok"
    assert _codes(listed) == ["machine.missing"]
    assert [(action["tool"], action["arguments"]) for action in listed["next_actions"]] == [
        ("machine.new", {"process": "fdm"})
    ]
    assert shown["status"] == "refused"
    assert _codes(shown) == ["machine.missing"]
    assert [(action["tool"], action["arguments"]) for action in shown["next_actions"]] == [
        ("machine.new", {"process": "fdm"})
    ]


def test_machine_show_of_an_id_gives_the_library_entry_with_every_field_from_the_library(
    world: World,
) -> None:
    _with_library(world)

    shown = world.call("machine.show", {"id": "h2d"})

    assert shown["status"] == "ok", shown
    assert shown["payload"]["provenance"] == {
        "process": "library",
        "build_volume_mm": "library",
        "nozzle_mm": "library",
        "hotend_max_c": "library",
        "bed_max_c": "library",
        "calibrated.min_feature_mm": "library",
    }


def test_a_library_that_breaks_its_contract_gives_no_machine_and_is_never_written(world: World) -> None:
    file = _with_library(world, b'[h2d]\nprocess = "fdm"\nnozzle_mm = [0.4]\n')

    listed = world.call("machine.list", {})
    edited = world.call("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110}})

    assert (listed["status"], edited["status"]) == ("error", "error")
    assert set(_codes(listed)) == {"machine.library_invalid"}
    assert file.read_bytes() == b'[h2d]\nprocess = "fdm"\nnozzle_mm = [0.4]\n'
    assert read_library(world.library).entries == {}


# --- review fixes: inline tables, a failed override, cross-field rules, diagnostics, recovery ---------------------

INLINE_TOML = b"""# my printers
[h2d]
process = "fdm"
build_volume_mm = [325, 320, 325]
nozzle_mm = [0.4]
hotend_max_c = 350
calibrated = { min_feature_mm = 0.45 }  # measured
"""


def test_machine_edit_of_an_inline_calibrated_table_keeps_its_other_fields(world: World) -> None:
    file = _with_library(world, INLINE_TOML)

    result = world.call("machine.edit", {"id": "h2d", "fields": {"calibrated": {"hole_offset_mm": 0.15}}})

    assert result["status"] == "ok", result
    assert result["payload"]["changed"] == ["calibrated.hole_offset_mm"]
    calibrated = {"min_feature_mm": 0.45, "hole_offset_mm": 0.15}
    assert result["payload"]["machine"]["calibrated"] == calibrated
    assert read_library(world.library).entries["h2d"]["calibrated"] == calibrated
    assert file.read_text().startswith("# my printers\n")
    assert "# measured" in file.read_text()


TYPO_OVERRIDE = "[h2d]\nbed_max_c = 90\n\n[mk4]\nnozle_mm = [0.4]\n"


def test_an_override_file_that_fails_to_load_resolves_no_machine(world: World, tmp_path: Path) -> None:
    _with_library(world)
    _project(world, tmp_path, override=TYPO_OVERRIDE)

    listed = world.call("machine.list", {})
    shown = world.call("machine.show", {})
    by_id = world.call("machine.show", {"id": "h2d"})

    assert listed["status"] == "ok", listed
    assert listed["payload"]["in_use"] == [{"process": "fdm", "id": "h2d", "resolved": False}]
    assert any(finding.get("path") == "machines.toml" for finding in listed["findings"])
    for answer in (shown, by_id):
        assert answer["status"] == "error", answer
        assert "payload" not in answer
        assert any(finding.get("path") == "machines.toml" for finding in answer["findings"])


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        ({"layer_max_mm": 0.5}, "machine.layer_range"),
        ({"layer_min_mm": 0.3, "layer_max_mm": 0.2}, "machine.layer_range"),
        ({"layer_min_mm": 0.2, "layer_max_mm": 0.2}, "machine.layer_range"),
        ({"hotends": 2, "material_slots": 1}, "machine.material_slots"),
    ],
)
def test_machine_new_writes_nothing_for_a_machine_that_breaks_a_sanity_rule(
    world: World, extra: dict[str, Any], code: str
) -> None:
    result = world.call("machine.new", {"process": "fdm", "id": "h2d", "fields": dict(H2D, **extra)})

    assert result["status"] == "error", result
    assert _codes(result) == [code]
    assert not (world.library / "machines.toml").exists()


def test_a_machine_at_the_edges_of_the_sanity_rules_is_written(world: World) -> None:
    fields = dict(H2D, layer_min_mm=0.08, layer_max_mm=0.32, hotends=2, material_slots=2)

    result = world.call("machine.new", {"process": "fdm", "id": "h2d", "fields": fields})

    assert result["status"] == "ok", result


def test_an_override_that_breaks_a_sanity_rule_on_the_merged_machine_resolves_nothing() -> None:
    library = dict(H2D, process="fdm", layer_max_mm=0.28, hotends=2, material_slots=4)

    thin = resolve("h2d", library, {"nozzle_mm": [0.2]})
    short = resolve("h2d", library, {"material_slots": 1})

    assert isinstance(thin, tuple) and [finding.code for finding in thin] == ["machine.layer_range"]
    assert isinstance(short, tuple) and [finding.code for finding in short] == ["machine.material_slots"]


def test_library_findings_name_no_host_path_and_no_rejected_value(world: World) -> None:
    _with_library(world, H2D_TOML.replace(b"hotend_max_c = 350", b"hotend_max_c = 9876"))

    listed = world.call("machine.list", {})

    assert listed["status"] == "error"
    assert _codes(listed) == ["machine.library_invalid"]
    assert [finding["host_path"] for finding in listed["findings"]] == ["machines.toml"]
    text = json.dumps(listed)
    assert "9876" not in text
    assert str(world.home) not in text


def test_a_held_library_lock_is_storage_busy_naming_no_host_path(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_library(world)
    monkeypatch.setattr("benchhand_core.storage.lock.LOCK_WAIT_SECONDS", 0.05)

    with hold_library_lock(world.library):
        result = world.call("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110}})

    assert result["status"] == "error"
    assert [(finding["code"], finding.get("host_path")) for finding in result["findings"]] == [
        ("storage.busy", "machines.lock")
    ]
    assert str(world.home) not in json.dumps(result)


def test_a_read_that_finds_the_library_displaced_after_its_check_settles_the_plan_first(world: World) -> None:
    file = _with_library(world)

    def killed(point: str) -> None:
        if point == "displaced":
            raise RuntimeError("the process died here")

    def writer_between(point: str) -> None:
        if point == "library.checked":  # a writer starts after the read's check and is killed displaced
            with fault_hook(killed):
                world.call("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110}})

    with fault_hook(writer_between):
        listed = world.call("machine.list", {})

    assert listed["status"] == "ok", listed
    assert [entry["id"] for entry in listed["payload"]["library"]] == ["h2d"]
    assert file.read_bytes() == H2D_TOML


def test_a_write_that_recovers_a_plan_reports_where_the_recovered_bytes_went(world: World) -> None:
    file = _with_library(world)

    def killed(point: str) -> None:
        if point == "displaced":
            raise RuntimeError("the process died here")

    with fault_hook(killed):
        world.call("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 110}})
    file.write_bytes(EDITOR_TOML)  # an editor saves while the plan waits

    result = world.call("machine.edit", {"id": "h2d", "fields": {"bed_max_c": 105}})

    assert result["status"] == "ok", result
    assert _codes(result) == ["write.conflict"]
    assert result["findings"][0]["severity"] == "warning"
    assert file.read_text() == EDITOR_TOML.decode().replace("bed_max_c = 120", "bed_max_c = 105")


def test_a_selected_machine_in_neither_source_gets_the_next_action_machine_new_with_its_id(
    world: World, tmp_path: Path
) -> None:
    _project(world, tmp_path)  # [machines] fdm = "h2d", and no library

    listed = world.call("machine.list", {})
    shown = world.call("machine.show", {})

    assert listed["payload"]["in_use"] == [{"process": "fdm", "id": "h2d", "resolved": False}]
    assert _codes(listed) == ["machine.not_found"]
    expected = [("machine.new", {"process": "fdm", "id": "h2d"})]
    assert [(action["tool"], action["arguments"]) for action in listed["next_actions"]] == expected
    assert shown["status"] == "refused", shown
    assert _codes(shown) == ["machine.not_found"]
    assert [(action["tool"], action["arguments"]) for action in shown["next_actions"]] == expected
