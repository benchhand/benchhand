# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``model.*`` kernel tools on a v8 project's version trees (design-v8.7 C-27; M3.1b, bead bhn-ni4ib.35).

A saved lamp-fdm is built by the real ``model.build`` through a job service of its own, whose work runs the real
``build_version`` with the in-process stand-in kernel of ``test_build_job.py``, so each build has its journal row,
its kept result and its job directory. Each tool then runs through spec 011's chain with ``built_reader`` over that
job service as its version reader and a link that records the request the provider would be sent, so the test reads
what the host put in it: which files, which densities, which occurrences. The working tree and the job's staged
source change after the save, and no answer does."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.jobs import JobService
from benchhand_core.kernel import build_evidence, built_version
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.built_version import built_reader
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.tools import export_body, inspect_body
from benchhand_core.kernel.version_reads import report_reads
from benchhand_core.middleware import CallContext, CallState, Envelope, ServerSession, Surface
from benchhand_core.middleware.build import RunInputs
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.tools import model_build, wiring
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from project.save_support import World, saved, world
from wait_support import poll

from kernel.test_build_job import LAMP_PARTS, FakeKernel
from kernel.test_build_lock import Launching

PETG_DENSITY = 1.27
"""The density of the lamp's ``petg`` in its saved ``materials.toml``."""
LAMP_OCCURRENCES = ["base", "base-bushing", "upper-link", "head", "head-bushing", "head-insert"]
KERNEL_TOOLS = (
    "model.export",
    "model.inspect",
    "model.interference",
    "model.mass_props",
    "model.measure",
    "model.section",
)
SECTION = {"plane": {"origin": [0, 0, 6], "normal": [0, 0, 1]}, "parts": ["LMP-0001"]}
WAIT_SECONDS = 60.0


@dataclass
class Link:
    """A kernel provider behind the link: it records each request and answers the operation with a valid one."""

    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        self.requests.append((hook_id, input_value))
        operation = input_value["operation"]
        rows = [
            {"pn": each["pn"], "volume_mm3": 1.0, "centre_mm": [0.0, 0.0, 0.0]}
            for each in input_value["geometry"]
        ]
        artifacts: tuple[VerifiedArtifact, ...] = ()
        if operation == "section":
            svg = Path(input_value["svg"])
            data = b"<svg/>\n"
            svg.write_bytes(data)
            sha256 = hashlib.sha256(data).hexdigest()
            artifacts = (VerifiedArtifact(svg.name, "image/svg+xml", "section", len(data), sha256, data),)
        values: dict[str, Any] = {
            "mass_props": {"parts": rows},
            "interference": {"pairs": []},
            "measure": {"distance_mm": 1.0, "method": "exact"},
            "section": {"area_mm2": 100.0, "perimeter_mm": 40.0, "svg": input_value.get("svg")},
        }[operation]
        output = {
            "operation": operation,
            "kernel": {"name": "build123d", "version": "0.13.0"},
            "values": values,
        }
        outcome = HookOutcome("pass", None, {"coverage": {"status": "pass"}, "output": output}, artifacts)
        return KernelReply(outcome, "kernel-build123d")


@dataclass
class Port:
    """The run's job port over one job service."""

    service: JobService

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        return operation(self.service)


@dataclass
class Served:
    """A copy of the saved lamp with a job service and a chain of its own: ``model.build`` as shipped, and the kernel
    tools over ``link``."""

    project: World
    version: str
    link: Link
    call_chain: Callable[[str, dict[str, Any]], Envelope]

    def call(self, tool: str, arguments: dict[str, Any]) -> Envelope:
        return self.call_chain(tool, arguments)

    def job_dir(self, job_id: str) -> Path:
        return self.project.folder / ".benchhand" / "tmp" / f"job-{job_id}"

    def build(self, parts: list[str] | None = None) -> str:
        """Build the version, or ``parts`` of it, through ``model.build``, and give its job id once it succeeded."""
        arguments: dict[str, Any] = {"version": self.version, **({"parts": parts} if parts else {})}
        started = self.call("model.build", arguments)
        assert started.status is EnvelopeStatus.pending and started.job is not None, started
        job_id = started.job.job_id
        ended: list[Envelope] = []

        def finished() -> bool:
            ended.append(self.call("jobs.status", {"job_id": job_id}))
            payload = ended[-1].payload or {}
            return payload.get("status") not in ("queued", "running")

        assert poll(finished, WAIT_SECONDS), ended[-1]
        assert (ended[-1].payload or {}).get("status") == "succeeded", self.call(
            "jobs.result", {"job_id": job_id}
        )
        return job_id


def _in_process(self: Any, work: Any, job_id: str) -> BuildDone | Any:
    """The build job's work on the stand-in kernel, in place of the provider host's: the in-process kernel of
    ``kernel/test_attach.py``, with a launch record and the FDM plugin, so a build of every part is whole, its job
    succeeds and it attaches (design-v8.7 §5 Attach)."""
    arguments = self._arguments
    parts = list(arguments.parts) if arguments.parts else None
    kernel = Launching()
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(arguments.version, job_id, parts, work.cancel.is_set, processes=processes)
    return build_version(self._opened, kernel, call)


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


@pytest.fixture
def served(
    lamp: tuple[World, str, pygit2.Oid], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Served]:
    """A copy of the saved lamp, not built yet, with its job service and its chain."""
    source, version, _commit = lamp
    copy = tmp_path / "copy"
    shutil.copytree(source.root, copy, symlinks=True)
    project = World(copy, copy / source.folder.relative_to(source.root), source.library)
    link = Link()

    def kernel_tool(tool: str) -> Callable[[RunInputs], Any]:
        def factory(inputs: RunInputs) -> Any:
            versions = built_reader(inputs.jobs)
            return (
                export_body(link, versions) if tool == "model.export" else inspect_body(tool, link, versions)
            )

        return factory

    monkeypatch.setattr(
        wiring,
        "BODIES",
        MappingProxyType({**wiring.BODIES, **{tool: kernel_tool(tool) for tool in KERNEL_TOOLS}}),
    )
    monkeypatch.setattr(model_build._Building, "_build", _in_process)
    service = JobService(project.folder, grace_seconds=0.5)
    inputs = Inputs(project_root=project.folder, session=ServerSession(), jobs=Port(service))
    _registry, chain = build_chain(
        inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=("kernel-tools", "jobs-start")
    )

    def call(tool: str, arguments: dict[str, Any]) -> Envelope:
        return chain.call(tool, json.dumps(arguments).encode(), context(project.folder))

    try:
        yield Served(project, version, link, call)
    finally:
        service.close()


@pytest.fixture
def built(served: Served) -> tuple[Served, str]:
    """The served lamp with its one whole build, and that build's job id."""
    return served, served.build()


def context(project: Path) -> CallContext:
    return CallContext(
        project_root=project,
        session_id="s",
        call_id=f"c-{new_ulid()}",
        benchhand_version="0.3.0",
        surface=Surface.mcp,
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def staged(served: Served, job_id: str, relative: str) -> Path:
    """The job's staged copy of ``relative``, made writable, as an editor or a stray process might change it."""
    path = served.job_dir(job_id) / "source" / relative
    os.chmod(path, 0o644)
    return path


def test_a_saved_version_is_read_from_the_steps_its_build_s_receipt_lists_and_not_the_working_tree(
    built: tuple[Served, str],
) -> None:
    served, job_id = built
    # After the save the working tree changes: the lamp's density.
    materials = served.project.folder / "materials.toml"
    materials.write_text(materials.read_text().replace("density_g_cm3 = 1.27", "density_g_cm3 = 9.99"))

    result = served.call("model.mass_props", {"version": served.version, "parts": ["LMP-0001"]})

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    ((hook, request),) = served.link.requests
    folder = served.job_dir(job_id)
    receipt = json.loads((folder / "receipt.json").read_bytes())
    (listed,) = [row["sha256"] for row in receipt["outputs"] if row["role"] == "step/LMP-0001.step"]
    assert hook == "inspect"
    assert request["geometry"] == [
        {
            "pn": "LMP-0001",
            "step": {"path": str(folder / "step" / "LMP-0001.step"), "sha256": listed},
            "glb": {
                "path": str(folder / "kernel" / "cadquery" / "parts" / "LMP-0001" / "part.glb"),
                "sha256": sha256(folder / "kernel" / "cadquery" / "parts" / "LMP-0001" / "part.glb"),
            },
            "source": "built",
        }
    ]
    assert request["densities"] == [{"pn": "LMP-0001", "gPerCm3": PETG_DENSITY}]


def test_a_saved_version_s_density_comes_from_its_commit_and_not_the_job_s_staged_materials(
    built: tuple[Served, str],
) -> None:
    """PR #1295 review r1, P1: the staged copy of materials.toml is changed after the receipt is published; the
    density sent is the version commit's."""
    served, job_id = built
    materials = staged(served, job_id, "materials.toml")
    materials.write_text(materials.read_text().replace("density_g_cm3 = 1.27", "density_g_cm3 = 9.99"))

    result = served.call("model.mass_props", {"version": served.version, "parts": ["LMP-0001"]})

    assert result.status is EnvelopeStatus.ok, result.findings
    ((_, request),) = served.link.requests
    assert request["densities"] == [{"pn": "LMP-0001", "gPerCm3": PETG_DENSITY}]


def test_an_interference_places_the_commit_s_occurrences_and_not_the_job_s_staged_assembly(
    built: tuple[Served, str],
) -> None:
    """PR #1295 review r1, P1: an occurrence added to the job's staged assembly.toml after the build isn't sent."""
    served, job_id = built
    assembly = staged(served, job_id, "assembly.toml")
    assembly.write_text(assembly.read_text() + '\n[occurrence.extra]\npn = "LMP-0001"\n')

    result = served.call("model.interference", {"version": served.version})

    assert (result.status, [each.code for each in result.findings]) == (EnvelopeStatus.ok, [])
    ((_, request),) = served.link.requests
    assert sorted(each["occurrence"] for each in request["occurrences"]) == sorted(LAMP_OCCURRENCES)


def test_a_named_build_job_is_the_version_a_call_reads(built: tuple[Served, str]) -> None:
    served, job_id = built

    result = served.call("model.mass_props", {"version": {"staged": job_id}, "parts": ["LMP-0004"]})

    assert result.status is EnvelopeStatus.ok
    ((_, request),) = served.link.requests
    assert [each["pn"] for each in request["geometry"]] == ["LMP-0004"]
    assert request["geometry"][0]["step"]["path"] == str(served.job_dir(job_id) / "step" / "LMP-0004.step")


def test_a_version_resolves_to_the_newest_build_that_names_its_commit(built: tuple[Served, str]) -> None:
    """Over 1 s: two builds through the job service. PR tier because it is the one check of which of several
    credited builds a saved name reads."""
    served, first = built
    second = served.build()
    assert second > first

    served.call("model.mass_props", {"version": served.version, "parts": ["LMP-0001"]})

    ((_, request),) = served.link.requests
    assert request["geometry"][0]["step"]["path"] == str(served.job_dir(second) / "step" / "LMP-0001.step")


def test_a_newer_build_of_fewer_parts_is_passed_over_for_the_build_that_holds_every_part(
    built: tuple[Served, str],
) -> None:
    """PR #1295 review r1, P1: the whole lamp is built, then LMP-0001 alone. A mass_props of the saved name with no
    parts reads the whole build, never the newer subset. Over 1 s: two builds through the job service. PR tier because
    a regression answers ok with fewer parts than the call asked for, a false result no other test catches."""
    served, whole = built
    served.build(["LMP-0001"])

    result = served.call("model.mass_props", {"version": served.version})

    assert (result.status, [each.code for each in result.findings]) == (EnvelopeStatus.ok, [])
    ((_, request),) = served.link.requests
    assert sorted(each["pn"] for each in request["geometry"]) == sorted(LAMP_PARTS)
    assert {
        Path(each["step"]["path"]).is_relative_to(served.job_dir(whole)) for each in request["geometry"]
    } == {True}


def test_a_saved_version_with_a_build_of_only_some_parts_is_geometry_missing_naming_a_part_it_lacks(
    served: Served,
) -> None:
    """PR #1295 review r1, P1: with only a build of LMP-0001, a call that needs every part names one it lacks and
    sends nothing; a call that needs LMP-0001 alone reads it, and so does the build job named."""
    job_id = served.build(["LMP-0001"])

    whole = served.call("model.mass_props", {"version": served.version})
    one = served.call("model.mass_props", {"version": served.version, "parts": ["LMP-0001"]})
    named = served.call("model.mass_props", {"version": {"staged": job_id}})

    assert whole.status is EnvelopeStatus.error
    assert [(each.code, each.subject) for each in whole.findings] == [("kernel.geometry_missing", "LMP-0003")]
    assert (one.status, named.status) == (EnvelopeStatus.ok, EnvelopeStatus.ok)
    assert [[each["pn"] for each in request["geometry"]] for _, request in served.link.requests] == [
        ["LMP-0001"],
        ["LMP-0001"],
    ]


def test_coverage_is_checked_on_the_verified_receipt_and_not_the_listing_that_chose_it(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1295 final review, P2: the listing of receipts says the build of LMP-0001 alone holds every part, as a
    receipt replaced before it was credited would. A call that needs every part is geometry missing and sends
    nothing."""
    job_id = served.build(["LMP-0001"])
    monkeypatch.setattr(
        built_version, "receipts_of", lambda _root, _commit: [(job_id, frozenset(LAMP_PARTS))]
    )

    result = served.call("model.mass_props", {"version": served.version})

    assert result.status is EnvelopeStatus.error
    assert [(each.code, each.subject) for each in result.findings] == [
        ("kernel.geometry_missing", "LMP-0003")
    ]
    assert served.link.requests == []


def test_the_receipt_a_call_reports_reading_is_the_bytes_its_credit_check_parsed(
    built: tuple[Served, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1295 review r1, P1: the receipt is replaced after the credit check parsed it, with another sha256 for one
    output, before the call reports its reads. The receipt reported is the one whose geometry was sent."""
    served, job_id = built
    receipt = served.job_dir(job_id) / "receipt.json"
    checked = receipt.read_bytes()
    document = json.loads(checked)
    document["outputs"][0]["sha256"] = "0" * 64
    real = build_evidence._built_part
    replaced: list[bool] = []

    def replacing(*args: Any) -> Any:
        if not replaced:
            swap = receipt.with_name("receipt.swap")
            swap.write_text(json.dumps(document))
            os.replace(swap, receipt)
            replaced.append(True)
        return real(*args)

    monkeypatch.setattr(build_evidence, "_built_part", replacing)
    reported: list[dict[str, str]] = []

    def reporting(report: Any, reads: dict[str, str]) -> None:
        reported.append(dict(reads))
        report_reads(report, reads)

    monkeypatch.setattr(built_version, "report_reads", reporting)

    served.call("model.mass_props", {"version": served.version, "parts": ["LMP-0001"]})

    assert replaced == [True]
    assert reported == [{f".benchhand/tmp/job-{job_id}/receipt.json": hashlib.sha256(checked).hexdigest()}]


def test_a_section_s_drawing_is_saved_in_the_version_s_export_folder(built: tuple[Served, str]) -> None:
    served, _job_id = built

    result = served.call("model.section", {"version": served.version, **SECTION})

    assert (result.status, [each.code for each in result.findings]) == (EnvelopeStatus.ok, [])
    saved_svg = served.project.folder / ".benchhand" / "exports" / served.version / "section.svg"
    assert saved_svg.read_bytes() == b"<svg/>\n"
    assert (result.payload or {})["svg"] == f".benchhand/exports/{served.version}/section.svg"


def test_a_section_never_writes_through_a_linked_export_folder(
    built: tuple[Served, str], tmp_path: Path
) -> None:
    """PR #1295 review r1, P1: the version's export folder is a link to a folder that holds a user's section.svg. The
    section is refused with kernel.export_refused, and the user's file keeps its bytes."""
    served, _job_id = built
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "section.svg").write_bytes(b"the user's drawing\n")
    exports = served.project.folder / ".benchhand" / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    (exports / served.version).symlink_to(elsewhere, target_is_directory=True)

    result = served.call("model.section", {"version": served.version, **SECTION})

    assert result.status is EnvelopeStatus.error
    assert [each.code for each in result.findings] == ["kernel.export_refused"]
    assert (elsewhere / "section.svg").read_bytes() == b"the user's drawing\n"
    assert sorted(each.name for each in elsewhere.iterdir()) == ["section.svg"]


@pytest.mark.parametrize("how", ["folder", "link"])
def test_a_section_never_writes_into_a_project_moved_while_the_request_ran(
    built: tuple[Served, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """PR #1295 delta review: the project moves after the request started, and another folder, or a link to one, is
    put at its old path. The section is refused with kernel.export_refused and the other folder gets no export."""
    served, _job_id = built
    folder = served.project.folder
    other = tmp_path / "other"
    (other / ".benchhand" / "exports").mkdir(parents=True)
    real_send = served.link.send

    def moving(call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        reply = real_send(call, hook_id, out_dir, input_value)
        folder.rename(tmp_path / "moved")
        if how == "link":
            folder.symlink_to(other, target_is_directory=True)
        else:
            other.rename(folder)
        return reply

    monkeypatch.setattr(served.link, "send", moving)

    result = served.call("model.section", {"version": served.version, **SECTION})

    assert result.status is EnvelopeStatus.error
    assert "kernel.export_refused" in [
        each.code for each in result.findings
    ]  # the audit's write may be refused too
    assert list((other if how == "link" else folder).joinpath(".benchhand", "exports").iterdir()) == []


def test_a_saved_version_with_no_build_is_geometry_missing_and_names_model_build(served: Served) -> None:
    result = served.call("model.mass_props", {"version": served.version})

    assert result.status is EnvelopeStatus.error
    assert [(each.code, each.action) for each in result.findings] == [
        ("kernel.geometry_missing", "Build the version with model.build, then call again.")
    ]
    assert served.link.requests == []


def test_a_build_with_a_receipt_and_no_succeeded_job_is_never_read(
    served: Served, lamp: tuple[World, str, pygit2.Oid]
) -> None:
    """A job directory with a whole receipt that no job of the journal reports succeeded, as build_version leaves it
    run outside a job, is credited nothing by either selector."""
    done = build_version(served.project.open(), FakeKernel(), BuildCall(served.version, new_ulid()))
    assert isinstance(done, BuildDone), done

    by_name = served.call("model.mass_props", {"version": served.version})
    by_job = served.call("model.mass_props", {"version": {"staged": done.job_id}})

    assert [each.code for each in by_name.findings] == ["build.evidence_missing"]
    assert [each.code for each in by_job.findings] == ["build.evidence_missing"]
    assert served.link.requests == []


def test_a_version_the_project_never_saved_is_build_version_unknown(built: tuple[Served, str]) -> None:
    served, _job_id = built

    result = served.call("model.mass_props", {"version": "7.7.7"})

    assert [each.code for each in result.findings] == ["build.version_unknown"]
    assert served.link.requests == []


def test_a_build_whose_step_changed_after_its_receipt_is_credited_nothing(built: tuple[Served, str]) -> None:
    served, job_id = built
    (served.job_dir(job_id) / "step" / "LMP-0001.step").write_bytes(b"another STEP\n")

    result = served.call("model.mass_props", {"version": served.version})

    assert result.status is EnvelopeStatus.error
    assert [each.code for each in result.findings] == ["build.evidence_missing"]
    assert served.link.requests == []


def test_an_interference_places_the_occurrences_of_the_saved_assembly_s_scene_tree(
    built: tuple[Served, str],
) -> None:
    served, _job_id = built
    # An occurrence added to the working assembly after the save isn't in the saved version's tree.
    assembly = served.project.folder / "assembly.toml"
    assembly.write_text(assembly.read_text() + '\n[occurrence.extra]\npn = "LMP-0001"\n')

    result = served.call("model.interference", {"version": served.version})

    assert (result.status, [each.code for each in result.findings]) == (EnvelopeStatus.ok, [])
    ((_, request),) = served.link.requests
    assert sorted(each["occurrence"] for each in request["occurrences"]) == sorted(LAMP_OCCURRENCES)


def test_a_part_with_no_row_in_the_receipt_has_no_geometry_to_export(built: tuple[Served, str]) -> None:
    served, _job_id = built

    result = served.call(
        "model.export", {"version": served.version, "parts": ["LMP-9999"], "formats": ["stl"]}
    )

    assert [each.code for each in result.findings] == ["kernel.geometry_missing"]


def test_every_part_with_a_row_in_the_receipt_is_a_part_of_the_version_s_geometry(
    built: tuple[Served, str],
) -> None:
    served, _job_id = built

    served.call("model.mass_props", {"version": served.version})

    ((_, request),) = served.link.requests
    assert sorted(each["pn"] for each in request["geometry"]) == sorted(LAMP_PARTS)
