# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel work folder a request root is made in (spec 016, FR-065; bead bhn-qzg9g): the seven non-build model
tools (the five inspections, ``model.export`` and ``model.diff``) open ``.benchhand/work/kernel/`` from the project
folder down with no link followed. A link at ``.benchhand``, ``work`` or ``kernel``, or a file in the place of
``work`` or ``kernel``, ends the call in an error with ``kernel.work_refused`` before a scratch folder is made or
the provider is sent anything, and nothing is written where the link points."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import benchhand_contracts
import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.diff_schema import DiffInput
from benchhand_contracts.models.model.export_schema import ExportInput
from benchhand_contracts.models.model.inspect_schema import (
    InspectInput,
    InterferenceInput,
    MassPropsInput,
    MeasureInput,
    SectionInput,
)
from benchhand_core.kernel.diffing import diff_body
from benchhand_core.kernel.exporting import export_body
from benchhand_core.kernel.inspecting import INSPECT_TOOLS, inspect_body
from benchhand_core.kernel.link import KernelReply
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.providers.calls import HookOutcome

from kernel.test_built_version import context


@dataclass
class Link:
    """A kernel provider behind the link that records each request it is sent."""

    requests: list[str] = field(default_factory=list)

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        self.requests.append(hook_id)
        return KernelReply(HookOutcome("pass", None, {}), "kernel-build123d")


def _unread(call: CallState, selector: object, preflight: object = None, parts: object = None) -> Envelope:
    """A version reader that no call here reaches: the work folder is refused before any version is read."""
    raise AssertionError("a version was read before the work folder was checked")


def _body(tool: str, link: Link) -> ToolBody:
    if tool == "model.export":
        return export_body(link, _unread)
    if tool == "model.diff":
        return diff_body(link)
    return inspect_body(tool, link, _unread)


_INSPECT_INPUTS: dict[str, tuple[Any, str]] = {
    "model.measure": (MeasureInput, "MeasureInput"),
    "model.section": (SectionInput, "SectionInput"),
    "model.mass_props": (MassPropsInput, "MassPropsInput"),
    "model.interference": (InterferenceInput, "InterferenceInput"),
    "model.inspect": (InspectInput, "InspectInput"),
}


def _published(definition: str) -> dict[str, Any]:
    """The first valid example the inspect contract publishes for ``definition``."""
    path = Path(benchhand_contracts.__file__).parent / "examples" / "model" / "inspect.examples.json"
    schema_id = f"https://benchhand.dev/contracts/model/inspect.schema.json#/$defs/{definition}"
    (case,) = [each for each in json.loads(path.read_text())["cases"] if each["schema_id"] == schema_id]
    return case["valid"][0]  # type: ignore[no-any-return]


def _input(tool: str) -> Any:
    if tool == "model.export":
        return ExportInput.model_validate({"version": "v1", "formats": ["stl"]})
    if tool == "model.diff":
        return DiffInput.model_validate({"a": "0.1.0", "b": "0.1.1"})
    model, definition = _INSPECT_INPUTS[tool]
    return model.model_validate(_published(definition))


TOOLS = sorted({*INSPECT_TOOLS, "model.export", "model.diff"})


def _call(tool: str, project: Path, link: Link) -> Envelope:
    call = CallState(descriptor=None, context=context(project))
    call.input = _input(tool)
    return _body(tool, link)(call)


@pytest.fixture
def scratch_attempts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The ``prefix`` of each scratch folder the call under test tried to make, with the real ``mkdtemp`` behind it."""
    attempts: list[str] = []
    real = tempfile.mkdtemp

    def recording(suffix: str | None = None, prefix: str | None = None, dir: Any = None) -> str:
        attempts.append(str(prefix))
        return real(suffix, prefix, dir)

    monkeypatch.setattr(tempfile, "mkdtemp", recording)
    return attempts


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    return project


def test_the_seven_tools_are_the_five_inspections_the_export_and_the_diff() -> None:
    assert TOOLS == [
        "model.diff",
        "model.export",
        "model.inspect",
        "model.interference",
        "model.mass_props",
        "model.measure",
        "model.section",
    ]


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    ("place", "above"),
    [
        (".benchhand", []),
        (".benchhand/work", [".benchhand"]),
        (".benchhand/work/kernel", [".benchhand", ".benchhand/work"]),
    ],
)
def test_a_linked_folder_on_the_way_to_the_work_folder_is_refused_before_anything_is_written(
    tmp_path: Path, scratch_attempts: list[str], tool: str, place: str, above: list[str]
) -> None:
    project = _project(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for folder in above:
        (project / folder).mkdir()
    (project / place).symlink_to(elsewhere, target_is_directory=True)
    link = Link()

    result = _call(tool, project, link)

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, finding.subject) for finding in result.findings] == [("kernel.work_refused", tool)]
    assert result.payload is None
    assert link.requests == []
    assert scratch_attempts == []
    assert list(elsewhere.iterdir()) == []


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    ("place", "above"),
    [
        (".benchhand/work/kernel", [".benchhand", ".benchhand/work"]),
        (".benchhand/work", [".benchhand"]),
        (".benchhand", []),
    ],
)
def test_a_file_in_the_place_of_a_work_folder_is_refused_and_keeps_its_bytes(
    tmp_path: Path, scratch_attempts: list[str], tool: str, place: str, above: list[str]
) -> None:
    project = _project(tmp_path)
    for folder in above:
        (project / folder).mkdir()
    (project / place).write_bytes(b"a file")
    link = Link()

    result = _call(tool, project, link)

    assert [(finding.code, finding.subject) for finding in result.findings] == [("kernel.work_refused", tool)]
    assert link.requests == []
    assert scratch_attempts == []
    assert (project / place).read_bytes() == b"a file"
