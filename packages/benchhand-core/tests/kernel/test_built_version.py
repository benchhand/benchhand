# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``model.*`` kernel tools on a v8 project's version trees (design-v8.7 C-27; M3.1b, bead bhn-ni4ib.35).

A saved lamp-fdm is built with the in-process stand-in kernel of ``test_build_job.py`` into its job directory. Each
tool then runs through spec 011's chain with ``resolved_built`` as its version reader and a link that records the
request the provider would be sent, so the test reads what the host put in it: which files, which densities, which
occurrences. The working tree changes after the save, and no answer does."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.built_version import resolved_built
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.tools import export_body, inspect_body
from benchhand_core.middleware import CallContext, CallState, Envelope, Surface
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.tools import wiring
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from project.save_support import World, saved, world

from kernel.test_build_job import LAMP_PARTS, FakeKernel, step_of

PETG_DENSITY = 1.27
"""The density of the lamp's ``petg`` in its saved ``materials.toml``."""
LAMP_OCCURRENCES = ["base", "base-bushing", "upper-link", "head", "head-bushing", "head-insert"]


@dataclass
class Link:
    """A kernel provider behind the link: it records each request and answers the operation with a valid empty one."""

    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        self.requests.append((hook_id, input_value))
        operation = input_value["operation"]
        rows = [
            {"pn": each["pn"], "volume_mm3": 1.0, "centre_mm": [0.0, 0.0, 0.0]}
            for each in input_value["geometry"]
        ]
        values: dict[str, Any] = {
            "mass_props": {"parts": rows},
            "interference": {"pairs": []},
            "measure": {"distance_mm": 1.0, "method": "exact"},
        }[operation]
        output = {
            "operation": operation,
            "kernel": {"name": "build123d", "version": "0.13.0"},
            "values": values,
        }
        coverage = {"status": "pass"}
        outcome = HookOutcome("pass", None, {"coverage": coverage, "output": output}, ())
        return KernelReply(outcome, "kernel-build123d")


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def build(project: World, version: str) -> BuildDone:
    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid()))
    assert isinstance(done, BuildDone), done
    return done


@pytest.fixture
def built(lamp: tuple[World, str, pygit2.Oid], tmp_path: Path) -> tuple[World, str, BuildDone]:
    """A copy of the saved lamp with its one build, so a test may change the folder."""
    source, version, _commit = lamp
    copy = tmp_path / "copy"
    shutil.copytree(source.root, copy, symlinks=True)
    project = World(copy, copy / source.folder.relative_to(source.root), source.library)
    return project, version, build(project, version)


def context(project: Path) -> CallContext:
    return CallContext(
        project_root=project, session_id="s", call_id="c1", benchhand_version="0.3.0", surface=Surface.mcp
    )


def call_tool(
    project: World, tool: str, arguments: dict[str, Any], link: Link, monkeypatch: pytest.MonkeyPatch
) -> Envelope:
    """``tool`` through the chain, reading its version as a v8 project's session does, over ``link``."""
    make: Callable[[], Any] = (
        (lambda: export_body(link, resolved_built))
        if tool == "model.export"
        else (lambda: inspect_body(tool, link, resolved_built))
    )
    monkeypatch.setattr(wiring, "BODIES", MappingProxyType({**wiring.BODIES, tool: lambda _inputs: make()}))
    _registry, chain = build_chain(
        Inputs(project_root=project.folder), defined_flags=SHIPPED_FLAGS, enabled_flags=("kernel-tools",)
    )
    return chain.call(tool, json.dumps(arguments).encode(), context(project.folder))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_saved_version_is_read_from_the_steps_its_build_s_receipt_lists_and_not_the_working_tree(
    built: tuple[World, str, BuildDone], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version, done = built
    # After the save the working tree changes: the part's STEP source and the lamp's density.
    materials = project.folder / "materials.toml"
    materials.write_text(materials.read_text().replace("density_g_cm3 = 1.27", "density_g_cm3 = 9.99"))
    link = Link()

    result = call_tool(
        project, "model.mass_props", {"version": version, "parts": ["LMP-0001"]}, link, monkeypatch
    )

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    ((hook, request),) = link.requests
    folder = done.job.folder
    assert hook == "inspect"
    assert request["geometry"] == [
        {
            "pn": "LMP-0001",
            "step": {
                "path": str(folder / "step" / "LMP-0001.step"),
                "sha256": hashlib.sha256(step_of("LMP-0001")).hexdigest(),
            },
            "glb": {
                "path": str(folder / "kernel" / "cadquery" / "parts" / "LMP-0001" / "part.glb"),
                "sha256": sha256(folder / "kernel" / "cadquery" / "parts" / "LMP-0001" / "part.glb"),
            },
            "source": "built",
        }
    ]
    assert request["densities"] == [{"pn": "LMP-0001", "gPerCm3": PETG_DENSITY}]


def test_a_named_build_job_is_the_version_a_call_reads(
    built: tuple[World, str, BuildDone], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _version, done = built
    link = Link()

    result = call_tool(
        project,
        "model.mass_props",
        {"version": {"staged": done.job_id}, "parts": ["LMP-0004"]},
        link,
        monkeypatch,
    )

    assert result.status is EnvelopeStatus.ok
    ((_, request),) = link.requests
    assert [each["pn"] for each in request["geometry"]] == ["LMP-0004"]
    assert request["geometry"][0]["step"]["path"] == str(done.job.folder / "step" / "LMP-0004.step")


def test_a_version_resolves_to_the_newest_build_that_names_its_commit(
    built: tuple[World, str, BuildDone], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version, first = built
    second = build(project, version)
    assert second.job_id > first.job_id
    link = Link()

    call_tool(project, "model.mass_props", {"version": version, "parts": ["LMP-0001"]}, link, monkeypatch)

    ((_, request),) = link.requests
    assert request["geometry"][0]["step"]["path"] == str(second.job.folder / "step" / "LMP-0001.step")


def test_a_saved_version_with_no_build_is_geometry_missing_and_names_model_build(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source, version, _commit = lamp
    copy = tmp_path / "copy"
    shutil.copytree(source.root, copy, symlinks=True)
    shutil.rmtree(copy / source.folder.relative_to(source.root) / ".benchhand" / "tmp", ignore_errors=True)
    project = World(copy, copy / source.folder.relative_to(source.root), source.library)
    link = Link()

    result = call_tool(project, "model.mass_props", {"version": version}, link, monkeypatch)

    assert result.status is EnvelopeStatus.error
    assert [(each.code, each.action) for each in result.findings] == [
        ("kernel.geometry_missing", "Build the version with model.build, then call again.")
    ]
    assert link.requests == []


def test_a_version_the_project_never_saved_is_build_version_unknown(
    built: tuple[World, str, BuildDone], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _version, _done = built
    link = Link()

    result = call_tool(project, "model.mass_props", {"version": "7.7.7"}, link, monkeypatch)

    assert [each.code for each in result.findings] == ["build.version_unknown"]
    assert link.requests == []


def test_a_build_whose_step_changed_after_its_receipt_is_credited_nothing(
    built: tuple[World, str, BuildDone], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version, done = built
    (done.job.folder / "step" / "LMP-0001.step").write_bytes(b"another STEP\n")
    link = Link()

    result = call_tool(project, "model.mass_props", {"version": version}, link, monkeypatch)

    assert result.status is EnvelopeStatus.error
    assert [each.code for each in result.findings] == ["build.evidence_missing"]
    assert link.requests == []


def test_an_interference_places_the_occurrences_of_the_saved_assembly_s_scene_tree(
    built: tuple[World, str, BuildDone], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version, _done = built
    # An occurrence added to the working assembly after the save isn't in the saved version's tree.
    assembly = project.folder / "assembly.toml"
    assembly.write_text(assembly.read_text() + '\n[occurrence.extra]\npn = "LMP-0001"\n')
    link = Link()

    result = call_tool(project, "model.interference", {"version": version}, link, monkeypatch)

    assert (result.status, [each.code for each in result.findings]) == (EnvelopeStatus.ok, [])
    ((_, request),) = link.requests
    assert sorted(each["occurrence"] for each in request["occurrences"]) == sorted(LAMP_OCCURRENCES)


def test_a_part_with_no_row_in_the_receipt_has_no_geometry_to_export(
    built: tuple[World, str, BuildDone], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version, _done = built

    result = call_tool(
        project,
        "model.export",
        {"version": version, "parts": ["LMP-9999"], "formats": ["stl"]},
        Link(),
        monkeypatch,
    )

    assert [each.code for each in result.findings] == ["kernel.geometry_missing"]


def test_every_part_with_a_row_in_the_receipt_is_a_part_of_the_version_s_geometry(
    built: tuple[World, str, BuildDone], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version, _done = built
    link = Link()

    call_tool(project, "model.mass_props", {"version": version}, link, monkeypatch)

    ((_, request),) = link.requests
    assert sorted(each["pn"] for each in request["geometry"]) == sorted(LAMP_PARTS)
