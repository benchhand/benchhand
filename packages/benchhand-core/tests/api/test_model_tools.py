# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel tools through spec 011's chain (spec 016). Each test loads the shipped registry through
``build_chain`` and calls the real chain, so validation, the payload check and the stamp are the chain's (FR-053).

``sdk.describe`` (FR-049; research R15) answers from the SDK's signature listing with no flag on, starting no
provider and loading no kernel.

The kernel tools (FR-034, FR-035, FR-065) run over a version read from known files, with a fake kernel provider
behind the link (``kernel_support.FakeKernel``): the version is a v8 saved version and the build job that built it,
written below the project as ``built_version`` resolves one (``kernel_support.resolved_version``), whose STEP files
hold their own volume, so a request that reaches the wrong file gives the wrong answer. The version reader proper,
over a saved lamp built through ``model.build``, is tested in ``kernel/test_built_version.py``."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from importlib import metadata
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.export_schema import ExportPayload
from benchhand_contracts.models.model.inspect_schema import InspectPayload
from benchhand_contracts.models.sdk.describe_schema import SdkDescription
from benchhand_core.kernel.tools import export_body, inspect_body
from benchhand_core.middleware import CallContext, Envelope, Surface
from benchhand_core.middleware.step import InputHandle
from benchhand_core.tools import wiring
from benchhand_sdk import describe
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

from api.kernel_support import (
    DENSITY,
    HEAD_PLACEMENT,
    JOB,
    OCCURRENCES,
    SAVED,
    STEP_TABLE,
    STEP_WITNESS,
    FakeKernel,
    FixedReader,
    declared,
    fixed_reader,
    mesh_bytes,
    package_of,
    tree_digest,
)

KERNEL_MODULES = ("OCP", "cadquery", "build123d", "benchhand_kernel")


def kernel_modules_loaded() -> list[str]:
    """Each of ``KERNEL_MODULES`` that is loaded, as a top-level name."""
    return [name for name in KERNEL_MODULES if name in sys.modules]


@pytest.fixture
def no_kernel_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forget any kernel module an earlier test of this process loaded (the kernel package's own tests run in the
    same pytest process), so the test sees only what its own call loads. The modules are put back afterwards."""
    for name in list(sys.modules):
        if name.split(".")[0] in KERNEL_MODULES:
            monkeypatch.delitem(sys.modules, name)


def context(project: Path, surface: Surface = Surface.mcp) -> CallContext:
    return CallContext(
        project_root=project, session_id="s", call_id="c1", benchhand_version="0.3.0", surface=surface
    )


@pytest.mark.usefixtures("no_kernel_loaded")
def test_sdk_describe_through_the_chain_lists_safe_cut_validated_and_stamped_without_a_kernel(
    tmp_path: Path,
) -> None:
    _registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())

    result = chain.call("sdk.describe", b"{}", context(tmp_path))

    assert result.status is EnvelopeStatus.ok
    assert result.findings == []
    description = SdkDescription.model_validate(result.payload)
    assert description.sdk_version == metadata.version("benchhand-sdk")
    safe_cut = next(entry for entry in description.functions if entry.name == "safe_cut")
    assert safe_cut.model_dump(mode="json") == {
        "module": "benchhand_sdk.safe",
        "name": "safe_cut",
        "signature": (
            "(source: Any, *tools: Any, require_change: bool = False, expected_net_mm3: float | None = None, "
            "tolerance_mm3: float | None = None) -> Any"
        ),
        "summary": (
            "``source`` less every one of ``tools``, in one Boolean. "
            "The opt-in guard requires a change and a net removal"
        ),
        "kernels": ["cadquery", "build123d"],
    }
    assert [entry.name for entry in description.functions if entry.module == "benchhand_sdk.safe"] == [
        "safe_cut",
        "safe_fuse",
        "safe_intersect",
    ]
    assert result.provenance is not None
    assert result.provenance.tool == "sdk.describe"
    assert kernel_modules_loaded() == []


def test_sdk_describe_returns_the_listing_the_sdk_ships(tmp_path: Path) -> None:
    _registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())

    result = chain.call("sdk.describe", b"{}", context(tmp_path, Surface.cli))

    assert result.payload is not None
    assert result.payload["functions"] == describe.listing()["functions"]


def test_sdk_describe_refuses_an_argument_its_input_does_not_declare(tmp_path: Path) -> None:
    _registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())

    result = chain.call("sdk.describe", b'{"module": "benchhand_sdk.safe"}', context(tmp_path))

    assert result.status is EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["chain.validation.argument_invalid"]
    assert result.payload is None


# --------------------------------------------------------------------------- the inspect tools


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project folder. ``fixed_reader`` writes below it the files of the build job ``JOB``, which built the saved
    version ``SAVED``, when a call or a test makes the reader."""
    return tmp_path


def call_tool(
    root: Path,
    tool: str,
    arguments: dict[str, Any],
    kernel: FakeKernel,
    reader: FixedReader | None = None,
) -> Envelope:
    """``tool`` through the chain with the kernel flag on, ``kernel`` as the provider and ``reader`` (by default the
    one of ``fixed_reader(root)``) as the version reader."""
    versions = reader or fixed_reader(root)
    make = export_body if tool == "model.export" else lambda link, found: inspect_body(tool, link, found)
    bodies = {**wiring.BODIES, tool: lambda _inputs: make(kernel, versions)}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(wiring, "BODIES", MappingProxyType(bodies))
        _registry, chain = build_chain(
            Inputs(project_root=root), defined_flags=SHIPPED_FLAGS, enabled_flags=("kernel-tools",)
        )
        return chain.call(tool, json.dumps(arguments).encode(), context(root))


STAGED = {"staged": JOB}
MEASURE = {"version": SAVED, "from": {"pn": "LMP-0001", "face": 1}, "to": {"point": [0, 0, 25]}}
SECTION = {"version": SAVED, "plane": {"origin": [0, 0, 6], "normal": [0, 0, 1]}, "parts": ["LMP-0001"]}
MASS = {"version": SAVED, "parts": ["LMP-0001", "LMP-0004"]}
INTERFERENCE = {"version": SAVED}
INSPECT = {"version": SAVED, "parts": ["LMP-0001"]}
CASES = {
    "model.measure": (MEASURE, {"operation": "measure", "distance_mm": 12.5, "method": "exact"}),
    "model.section": (
        SECTION,
        {
            "operation": "section",
            "area_mm2": 100.0,
            "perimeter_mm": 40.0,
            "svg": f".benchhand/exports/{SAVED}/section.svg",
        },
    ),
    "model.mass_props": (
        MASS,
        {
            "operation": "mass_props",
            "parts": [
                {
                    "pn": "LMP-0001",
                    "volume_mm3": 1000.0,
                    "centre_mm": [0.0, 0.0, 0.0],
                    "mass_g": 1000.0 * DENSITY / 1000,
                },
                {
                    "pn": "LMP-0004",
                    "volume_mm3": 4000.0,
                    "centre_mm": [0.0, 0.0, 0.0],
                    "mass_g": 4000.0 * DENSITY / 1000,
                },
            ],
        },
    ),
    "model.inspect": (
        INSPECT,
        {
            "operation": "inspect",
            "parts": [
                {
                    "pn": "LMP-0001",
                    "valid": True,
                    "solids": 1,
                    "strict_boolean": {"status": "pass", "failures": []},
                    "faces": 6,
                    "bounds_mm": {"min": [0.0, 0.0, 0.0], "max": [10.0, 10.0, 10.0]},
                }
            ],
        },
    ),
}


@pytest.mark.parametrize("tool", sorted(CASES))
def test_each_inspect_tool_gives_the_providers_values_as_a_payload_that_validates_against_inspect_payload(
    project: Path, tool: str
) -> None:
    arguments, expected = CASES[tool]

    result = call_tool(project, tool, arguments, FakeKernel())

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    assert result.payload == expected
    assert InspectPayload.model_validate(result.payload).root is not None


@pytest.mark.parametrize("tool", sorted(CASES))
def test_a_malformed_query_gives_one_finding_and_no_payload(project: Path, tool: str) -> None:
    arguments, _expected = CASES[tool]

    result = call_tool(project, tool, arguments, FakeKernel(refuse="kernel.query_invalid"))

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, finding.message) for finding in result.findings] == [
        ("kernel.query_invalid", "the query names a face the part doesn't have")
    ]
    assert result.payload is None


@pytest.mark.parametrize("tool", sorted(CASES))
def test_an_inspection_leaves_the_records_files_byte_identical(project: Path, tool: str) -> None:
    reader = fixed_reader(project)
    before = tree_digest(project, ".benchhand/tmp")
    arguments, _expected = CASES[tool]

    call_tool(project, tool, arguments, FakeKernel(), reader)

    assert before and tree_digest(project, ".benchhand/tmp") == before


def test_interference_checks_the_occurrences_of_the_versions_scene_tree_that_have_geometry(
    project: Path,
) -> None:
    kernel = FakeKernel()

    result = call_tool(project, "model.interference", INTERFERENCE, kernel)

    ((_hook, request),) = kernel.requests
    occurrences = [each["occurrence"] for each in request["occurrences"]]
    assert result.payload is not None
    assert [(pair["a"], pair["b"]) for pair in result.payload["pairs"]] == [
        (a, b) for i, a in enumerate(occurrences) for b in occurrences[i + 1 :]
    ]
    assert {each["pn"] for each in request["geometry"]} == {each["pn"] for each in request["occurrences"]}
    assert {each["occurrence"]: each["placement"] for each in request["occurrences"]}[
        "head"
    ] == HEAD_PLACEMENT
    assert sorted(occurrences) == sorted(name for name, pn in OCCURRENCES.items() if pn != "LMP-0011")
    assert [finding.code for finding in result.findings] == ["envelope.items_left_out"]


def _occurrence_pair(project: Path) -> tuple[str, str]:
    """Two placed occurrences of the staged build, from the request of a plain interference."""
    probe = FakeKernel()
    call_tool(project, "model.interference", INTERFERENCE, probe)
    ((_hook, request),) = probe.requests
    first, second = (each["occurrence"] for each in request["occurrences"][:2])
    return first, second


def test_an_interference_estimated_over_30_s_is_refused_with_job_required_and_sends_nothing(
    project: Path,
) -> None:
    """Spec 011 FR-011: a sync-or-job tool decides before it starts from its own estimate. 10,000 Boolean commons
    are over the threshold, and with no job service the call is refused rather than run in the call, with nothing
    sent."""
    first, second = _occurrence_pair(project)
    kernel = FakeKernel()

    result = call_tool(
        project, "model.interference", {**INTERFERENCE, "pairs": [{"a": first, "b": second}] * 10000}, kernel
    )

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, finding.subject) for finding in result.findings] == [
        ("kernel.job_required", "model.interference")
    ]
    assert "over the 30 s a call may run" in result.findings[0].message
    assert kernel.requests == []


def test_a_malformed_pair_is_refused_by_name_whatever_the_estimate(project: Path) -> None:
    """A self-pair repeated 10,000 times is the query the provider refuses, not a long call."""
    first, _second = _occurrence_pair(project)
    kernel = FakeKernel()

    result = call_tool(
        project, "model.interference", {**INTERFERENCE, "pairs": [{"a": first, "b": first}] * 10000}, kernel
    )

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, finding.message) for finding in result.findings] == [
        ("kernel.query_invalid", f"a pair names the occurrence {first} twice")
    ]
    assert kernel.requests == []


def test_a_step_query_estimated_over_30_s_is_refused_before_the_file_is_read(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The estimate of a STEP query is from the file's size: a 400 MB file is 120 s of reading and checking, so it
    is refused with no byte of it read."""
    (project / "studies").mkdir()
    study = project / "studies" / "large.step"
    with study.open("wb") as handle:
        handle.truncate(400_000_000)  # sparse: no disk is used
    reads: list[int | None] = []
    read = InputHandle.read
    monkeypatch.setattr(InputHandle, "read", lambda self, size=-1: reads.append(size) or read(self, size))
    kernel = FakeKernel()

    result = call_tool(
        project, "model.inspect", {"step": "studies/large.step", "select": {"kind": "faces"}}, kernel
    )

    assert result.status is EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["kernel.job_required"]
    assert kernel.requests == [] and reads == []


def test_a_step_file_that_grows_past_the_estimate_while_it_is_read_is_refused_as_it_passes_it(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 1 MiB STEP file is weighed under the threshold; once its first chunk is read it grows to 400 MB, which
    the bytes read so far are weighed against after each chunk, so the read stops once they pass the threshold and
    nothing is sent."""
    (project / "studies").mkdir()
    study = project / "studies" / "growing.step"
    study.write_bytes(b"\0" * (1 << 20))
    got: list[int] = []
    read = InputHandle.read

    def growing(self: InputHandle, size: int = -1) -> bytes:
        data = read(self, size)
        if not got:
            with study.open("r+b") as handle:
                handle.truncate(400_000_000)  # sparse: no disk is used
        got.append(len(data))
        return data

    monkeypatch.setattr(InputHandle, "read", growing)
    kernel = FakeKernel()

    result = call_tool(
        project, "model.inspect", {"step": "studies/growing.step", "select": {"kind": "faces"}}, kernel
    )

    assert result.status is EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["kernel.job_required"]
    assert kernel.requests == []
    assert sum(got) < 400_000_000 and got[-1] > 0


def test_a_part_whose_process_has_no_checks_is_inspected_with_a_not_applicable_reason(project: Path) -> None:
    """FR-038: the part's measurements, no process check and the reason, from the version's record, apart from the
    strict Boolean report; a part whose process has checks gets no such entry."""
    reader = fixed_reader(
        project, {"LMP-0001": declared("LMP-0001"), "LMP-0004": declared("LMP-0004", process="other")}
    )

    result = call_tool(
        project, "model.inspect", {"version": SAVED, "parts": ["LMP-0001", "LMP-0004"]}, FakeKernel(), reader
    )

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    assert result.payload is not None
    rows = {row["pn"]: row for row in result.payload["parts"]}
    assert "process_checks" not in rows["LMP-0001"]
    assert rows["LMP-0004"]["process_checks"] == {
        "status": "not_applicable",
        "process": "other",
        "reason": "the process other of LMP-0004 has no process checks, so none applies to it",
    }
    assert rows["LMP-0004"]["strict_boolean"] == {"status": "pass", "failures": []}
    assert InspectPayload.model_validate(result.payload).root is not None


@pytest.mark.parametrize("plugin_id", ["fdm", "sheet", "cnc"])
def test_a_part_made_by_a_process_plugin_with_checks_is_inspected_whole_under_the_chain(
    project: Path, plugin_id: str
) -> None:
    """bhn-dsmwi: a part's ``process`` in part.toml is a plugin id (``sheet``), and ``primary_process`` is the record's
    label (``sheet_forming``): the chain must not withhold the payload of a part whose plugin has checks, and such
    a part gets no ``process_checks``."""
    reader = fixed_reader(project, {"LMP-0001": declared("LMP-0001", process=plugin_id)})

    result = call_tool(
        project, "model.inspect", {"version": SAVED, "parts": ["LMP-0001"]}, FakeKernel(), reader
    )

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    assert result.payload is not None
    assert "process_checks" not in result.payload["parts"][0]


def test_a_plugin_id_outside_the_record_s_process_labels_is_inspected_under_the_label_other(
    project: Path,
) -> None:
    """bhn-dsmwi: an id with no plugin is kept by part.toml and its checks are unknown; the payload names it by the
    label ``other`` and the reason names the id the part declares."""
    reader = fixed_reader(project, {"LMP-0004": declared("LMP-0004", process="stamping")})

    result = call_tool(
        project, "model.inspect", {"version": SAVED, "parts": ["LMP-0004"]}, FakeKernel(), reader
    )

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    assert result.payload is not None
    assert result.payload["parts"][0]["process_checks"] == {
        "status": "not_applicable",
        "process": "other",
        "reason": "the process stamping of LMP-0004 has no process checks, so none applies to it",
    }


def test_a_tool_sends_the_provider_geometry_and_only_the_declarations_it_reads(project: Path) -> None:
    mass, section = FakeKernel(), FakeKernel()

    call_tool(project, "model.mass_props", MASS, mass)
    call_tool(project, "model.section", SECTION, section)

    ((_hook, mass_request),) = mass.requests
    ((_hook, section_request),) = section.requests
    assert mass_request["densities"] == [
        {"pn": "LMP-0001", "gPerCm3": DENSITY},
        {"pn": "LMP-0004", "gPerCm3": DENSITY},
    ]
    assert [each["pn"] for each in mass_request["geometry"]] == ["LMP-0001", "LMP-0004"]
    assert "densities" not in section_request
    assert [each["pn"] for each in section_request["geometry"]] == ["LMP-0001"]
    step = Path(section_request["geometry"][0]["step"]["path"])
    assert step == project / f".benchhand/tmp/job-{JOB}/step/LMP-0001.step"


def test_a_section_saves_its_drawing_under_the_versions_exports_and_lists_it_as_an_artifact(
    project: Path,
) -> None:
    result = call_tool(project, "model.section", SECTION, FakeKernel())

    saved = project / ".benchhand" / "exports" / SAVED / "section.svg"
    assert saved.read_bytes() == b"<svg/>\n"
    assert [(each.path, each.role, each.bytes) for each in result.artifacts or []] == [
        (str(saved), "section", 7)
    ]
    assert not list((project / ".benchhand" / "work" / "kernel").iterdir())


def test_a_staged_build_is_inspected_by_its_job_id(project: Path) -> None:
    reader = fixed_reader(project, builds={"build-01JDQ4": {"LMP-0003": 3000.0}})
    kernel = FakeKernel()

    result = call_tool(project, "model.mass_props", {"version": {"staged": "build-01JDQ4"}}, kernel, reader)

    assert result.payload is not None
    assert [(row["pn"], row["volume_mm3"]) for row in result.payload["parts"]] == [("LMP-0003", 3000.0)]
    ((_hook, request),) = kernel.requests
    assert request["geometry"][0]["step"]["path"] == str(
        project / ".benchhand/tmp/job-build-01JDQ4/step/LMP-0003.step"
    )
    assert reader.asked == [({"staged": "build-01JDQ4"}, None)]


def test_a_step_file_query_hashes_the_file_the_call_opened(project: Path) -> None:
    (project / "studies").mkdir()
    study = project / "studies" / "bracket.step"
    study.write_bytes(b"ISO-10303-21;\n")
    kernel = FakeKernel()
    arguments = {"step": "studies/bracket.step", "select": {"kind": "faces"}}

    result = call_tool(project, "model.inspect", arguments, kernel)

    assert result.payload == {"operation": "inspect", "step": {"faces": 18}}
    ((_hook, request),) = kernel.requests
    assert request["operation"] == "step_query"
    assert request["step"] == {"path": str(study), "sha256": hashlib.sha256(study.read_bytes()).hexdigest()}
    assert result.provenance is not None
    assert "studies/bracket.step" in {item.path for item in result.provenance.inputs}


@pytest.mark.parametrize(
    ("select", "step"),
    [
        (
            {"kind": "face_list", "first": 2, "limit": 1},
            {
                "total_faces": 18,
                "first": 2,
                "face_list": [{"face": 2, "type": "plane", "witness": STEP_WITNESS}],
            },
        ),
        (
            {"kind": "features", "features": {"top": {"kind": "plane_face", "faces": [2]}}},
            {"toml": STEP_TABLE},
        ),
    ],
    ids=["face_list", "features"],
)
def test_a_step_file_query_lists_its_faces_and_writes_a_features_table(
    project: Path, select: dict[str, Any], step: dict[str, Any]
) -> None:
    (project / "studies").mkdir()
    (project / "studies" / "bracket.step").write_bytes(b"ISO-10303-21;\n")
    kernel = FakeKernel()

    result = call_tool(project, "model.inspect", {"step": "studies/bracket.step", "select": select}, kernel)

    assert result.payload == {"operation": "inspect", "step": step}
    ((_hook, request),) = kernel.requests
    assert request["select"] == select


# --------------------------------------------------------------------------- model.export

EXPORT = {"version": SAVED, "parts": ["LMP-0001", "LMP-0004"], "formats": ["stl", "3mf"]}
EXPORTS = ".benchhand/exports"


def test_an_export_writes_the_verified_files_under_the_versions_exports_and_returns_an_export_payload(
    project: Path,
) -> None:
    reader = fixed_reader(project)
    built = tree_digest(project, ".benchhand/tmp")

    result = call_tool(project, "model.export", EXPORT, FakeKernel(), reader)

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    payload = ExportPayload.model_validate(result.payload)
    assert [(each.pn, each.format.value, each.path) for each in payload.files] == [
        ("LMP-0001", "stl", f"{EXPORTS}/{SAVED}/LMP-0001.stl"),
        ("LMP-0001", "3mf", f"{EXPORTS}/{SAVED}/LMP-0001.3mf"),
        ("LMP-0004", "stl", f"{EXPORTS}/{SAVED}/LMP-0004.stl"),
        ("LMP-0004", "3mf", f"{EXPORTS}/{SAVED}/LMP-0004.3mf"),
    ]
    assert [(each.pn, each.format.value, each.closed, each.outward) for each in payload.checks] == [
        ("LMP-0001", "stl", True, True),
        ("LMP-0001", "3mf", True, True),
        ("LMP-0004", "stl", True, True),
        ("LMP-0004", "3mf", True, True),
    ]
    for each in payload.files:
        data = (project / each.path).read_bytes()
        assert (each.sha256, each.bytes) == (hashlib.sha256(data).hexdigest(), len(data))
    assert (project / EXPORTS / SAVED / "LMP-0001.3mf").read_bytes() == mesh_bytes(
        "3mf", "3mf LMP-0001 volume=1000.0 #336699 PETG"
    )
    assert (project / EXPORTS / SAVED / "LMP-0004.stl").read_bytes() == mesh_bytes(
        "stl", "stl LMP-0004 volume=4000.0 None PETG"
    )
    assert sorted(path.name for path in (project / EXPORTS / SAVED).iterdir()) == sorted(
        f"{pn}.{fmt}" for pn in ("LMP-0001", "LMP-0004") for fmt in ("stl", "3mf")
    )
    assert tree_digest(project, ".benchhand/tmp") == built
    assert sorted(each.role for each in result.artifacts or []) == ["export-3mf"] * 2 + ["export-stl"] * 2


def test_a_cracked_mesh_gives_one_finding_naming_the_part_and_the_condition_and_its_file_is_not_kept(
    project: Path,
) -> None:
    kernel = FakeKernel(cracked=[("LMP-0001", "stl")])

    result = call_tool(project, "model.export", EXPORT, kernel)

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, finding.subject, finding.message) for finding in result.findings] == [
        (
            "kernel.export_mesh_failed",
            "LMP-0001",
            "the stl of LMP-0001 isn't closed (1 edge isn't shared by two triangles, the first from (0, 0, 0) to "
            "(10, 0, 0)), so it isn't kept",
        )
    ]
    payload = ExportPayload.model_validate(result.payload)
    assert [(each.pn, each.format.value) for each in payload.files] == [
        ("LMP-0001", "3mf"),
        ("LMP-0004", "stl"),
        ("LMP-0004", "3mf"),
    ]
    assert [(each.pn, each.format.value, each.closed) for each in payload.checks][0] == (
        "LMP-0001",
        "stl",
        False,
    )
    assert not (project / EXPORTS / SAVED / "LMP-0001.stl").exists()


def test_a_staged_build_exports_by_its_job_id(project: Path) -> None:
    reader = fixed_reader(project, builds={"build-01JDQ4": {"LMP-0001": 1500.0}})
    built = tree_digest(project, ".benchhand/tmp")

    result = call_tool(
        project,
        "model.export",
        {"version": {"staged": "build-01JDQ4"}, "formats": ["stl"]},
        FakeKernel(),
        reader,
    )

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    payload = ExportPayload.model_validate(result.payload)
    assert [each.path for each in payload.files] == [f"{EXPORTS}/build-01JDQ4/LMP-0001.stl"]
    assert (project / payload.files[0].path).read_bytes() == mesh_bytes(
        "stl", "stl LMP-0001 volume=1500.0 #336699 PETG"
    )
    assert tree_digest(project, ".benchhand/tmp") == built


def test_a_part_the_version_holds_no_geometry_for_is_refused_by_name_and_sends_nothing(project: Path) -> None:
    kernel = FakeKernel()

    result = call_tool(project, "model.export", {**EXPORT, "parts": ["LMP-0001", "LMP-0009"]}, kernel)

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, "LMP-0009" in finding.message) for finding in result.findings] == [
        ("kernel.geometry_missing", True)
    ]
    assert kernel.requests == []
    assert not (project / EXPORTS).exists()


_CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
COMMENTED_TRIANGLE = (
    f'<model unit="millimeter" xmlns="{_CORE}"><resources><object id="1" type="model"><mesh><vertices>'
    '<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/></vertices><triangles>'
    '<!-- <triangle v1="0" v2="1" v3="2"/> --></triangles></mesh></object></resources>'
    '<build><item objectid="1"/></build></model>'
)
"""A model whose one triangle is inside a comment: text that reads as a triangle, and no triangle element."""
NO_MODEL_RELATIONSHIP = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/Metadata/thumbnail.png" Id="rel0" '
    'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"/></Relationships>'
)
"""Relationships that relate the package to no model: its triangles are of no part the package names."""


def mesh_bytes_model() -> str:
    """The model part of a fake 3MF export of one triangle."""
    with zipfile.ZipFile(io.BytesIO(mesh_bytes("3mf", "a model"))) as package:
        return package.read("3D/3dmodel.model").decode()


def cut_after_a_triangle() -> str:
    """The model part of a fake 3MF export cut short just after its first triangle's tag: XML that doesn't end."""
    model = mesh_bytes_model()
    start = model.index("<triangle ")
    return model[: model.index("/>", start) + 2]


@pytest.mark.parametrize(
    ("fmt", "data", "condition"),
    [
        ("stl", b"", "is empty, 0 bytes"),
        ("stl", mesh_bytes("stl", "no triangles")[:80] + b"\0\0\0\0", "holds no triangle"),
        (
            "stl",
            mesh_bytes("stl", "one counted")[:84],
            "is 84 bytes, and the triangle count 1 its header gives takes 134",
        ),
        ("3mf", b"", "is empty, 0 bytes"),
        ("3mf", package_of("<model><resources/></model>"), "holds no triangle"),
        ("3mf", package_of(COMMENTED_TRIANGLE), "holds no triangle"),
        ("3mf", package_of(mesh_bytes_model(), relationships=NO_MODEL_RELATIONSHIP), "holds no triangle"),
        ("3mf", package_of(cut_after_a_triangle()), "isn't a 3MF package that reads"),
    ],
    ids=[
        "stl-0-bytes",
        "stl-0-triangles",
        "stl-counted-triangle-missing",
        "3mf-0-bytes",
        "3mf-0-triangles",
        "3mf-triangle-in-a-comment",
        "3mf-model-not-related",
        "3mf-model-cut-after-a-triangle",
    ],
)
def test_an_empty_mesh_with_a_passing_check_is_not_kept_and_gives_one_finding(
    project: Path, fmt: str, data: bytes, condition: str
) -> None:
    """A provider that lists an empty file with the right length and digest, and a closed, outward check, still
    publishes nothing for it: an empty mesh is no export."""
    kernel = FakeKernel(written={("LMP-0001", fmt): data})

    result = call_tool(project, "model.export", {**EXPORT, "parts": ["LMP-0001"]}, kernel)

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, finding.subject, finding.message) for finding in result.findings] == [
        ("kernel.export_empty", "LMP-0001", f"the {fmt} of LMP-0001 {condition}, so it isn't kept")
    ]
    payload = ExportPayload.model_validate(result.payload)
    other = {"stl": "3mf", "3mf": "stl"}[fmt]
    assert [(each.pn, each.format.value) for each in payload.files] == [("LMP-0001", other)]
    assert not (project / EXPORTS / SAVED / f"LMP-0001.{fmt}").exists()


def test_a_3mf_package_as_the_kernel_providers_writer_writes_it_is_kept_byte_for_byte(project: Path) -> None:
    """The host's emptiness check reads the package the providers write: its relationships name the model, whose
    mesh holds the triangles."""
    from benchhand_kernel import threemf  # noqa: PLC0415  # the providers' writer, on the standard library only

    vertices = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
    data = threemf.dumps(
        vertices, [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)], name="LMP-0001", color="#336699"
    )
    kernel = FakeKernel(written={("LMP-0001", "3mf"): data})

    result = call_tool(project, "model.export", {**EXPORT, "parts": ["LMP-0001"], "formats": ["3mf"]}, kernel)

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    assert (project / EXPORTS / SAVED / "LMP-0001.3mf").read_bytes() == data
