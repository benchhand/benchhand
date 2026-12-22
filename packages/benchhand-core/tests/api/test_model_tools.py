# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel tools through spec 011's chain (spec 016). Each test loads the shipped registry through
``build_chain`` and calls the real chain, so validation, the payload check and the stamp are the chain's (FR-053).

``sdk.describe`` (FR-049; research R15) answers from the SDK's signature listing with no flag on, starting no
provider and loading no kernel.

The inspect tools (FR-034, FR-035, FR-065) run over the real storage, with a fake kernel provider behind the link
(``kernel_support.FakeKernel``): a lamp-arm project with a sealed version or a staged build, whose STEP files hold
their own volume, so a request that reaches the wrong file gives the wrong answer."""

from __future__ import annotations

import hashlib
import json
import sys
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
from benchhand_core.tools import wiring
from benchhand_sdk import describe
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

from api.kernel_support import (
    DENSITY,
    FakeKernel,
    lamp_arm,
    publish,
    set_density,
    stage,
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
def project(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The lamp-arm project with v1 sealed."""
    root = lamp_arm(tmp_path, tmp_path_factory)
    publish(root)
    return root


def call_tool(
    root: Path, tool: str, arguments: dict[str, Any], kernel: FakeKernel, monkeypatch: pytest.MonkeyPatch
) -> Envelope:
    """``tool`` through the chain with the kernel flag on, over the real storage and ``kernel`` as the provider."""
    make = export_body if tool == "model.export" else lambda link: inspect_body(tool, link)
    bodies = {**wiring.BODIES, tool: lambda _inputs: make(kernel)}
    monkeypatch.setattr(wiring, "BODIES", MappingProxyType(bodies))
    _registry, chain = build_chain(
        Inputs(project_root=root), defined_flags=SHIPPED_FLAGS, enabled_flags=("kernel-tools",)
    )
    return chain.call(tool, json.dumps(arguments).encode(), context(root))


MEASURE = {"version": "v1", "from": {"pn": "LMP-0001", "face": 1}, "to": {"point": [0, 0, 25]}}
SECTION = {"version": "v1", "plane": {"origin": [0, 0, 6], "normal": [0, 0, 1]}, "parts": ["LMP-0001"]}
MASS = {"version": "v1", "parts": ["LMP-0001", "LMP-0004"]}
INTERFERENCE = {"version": "v1"}
INSPECT = {"version": "v1", "parts": ["LMP-0001"]}
CASES = {
    "model.measure": (MEASURE, {"operation": "measure", "distance_mm": 12.5, "method": "exact"}),
    "model.section": (
        SECTION,
        {
            "operation": "section",
            "area_mm2": 100.0,
            "perimeter_mm": 40.0,
            "svg": ".benchhand/exports/v1/section.svg",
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
    project: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    arguments, expected = CASES[tool]

    result = call_tool(project, tool, arguments, FakeKernel(), monkeypatch)

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    assert result.payload == expected
    assert InspectPayload.model_validate(result.payload).root is not None


@pytest.mark.parametrize("tool", sorted(CASES))
def test_a_malformed_query_gives_one_finding_and_no_payload(
    project: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    arguments, _expected = CASES[tool]

    result = call_tool(project, tool, arguments, FakeKernel(refuse="kernel.query_invalid"), monkeypatch)

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, finding.message) for finding in result.findings] == [
        ("kernel.query_invalid", "the query names a face the part doesn't have")
    ]
    assert result.payload is None


@pytest.mark.parametrize("tool", sorted(CASES))
def test_an_inspection_leaves_the_records_files_byte_identical(
    project: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    before = tree_digest(project, "design", ".benchhand/sealed")
    arguments, _expected = CASES[tool]

    call_tool(project, tool, arguments, FakeKernel(), monkeypatch)

    assert before and tree_digest(project, "design", ".benchhand/sealed") == before


def test_interference_checks_the_placed_occurrences_of_the_versions_assembly(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = FakeKernel()

    result = call_tool(project, "model.interference", INTERFERENCE, kernel, monkeypatch)

    ((_hook, request),) = kernel.requests
    occurrences = [each["occurrence"] for each in request["occurrences"]]
    assert result.payload is not None
    assert [(pair["a"], pair["b"]) for pair in result.payload["pairs"]] == [
        (a, b) for i, a in enumerate(occurrences) for b in occurrences[i + 1 :]
    ]
    assert {each["pn"] for each in request["geometry"]} == {each["pn"] for each in request["occurrences"]}
    assert [finding.code for finding in result.findings] == ["envelope.items_left_out"]


def test_an_old_version_is_inspected_after_working_tree_geometry_and_material_change(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec 016 FR-065: the tool resolves v1 through its snapshot, so a density changed in the working record and a
    model whose STEP is another volume now change nothing: v1 keeps its own volume and mass."""
    set_density(project, 9.99)
    sealed = project / ".benchhand" / "sealed" / "versions" / "v1" / "build" / "parts" / "LMP-0001.step"
    working = project / "design" / "parts" / "LMP-0001" / "model.py"
    working.write_text(working.read_text(encoding="utf-8") + "\n# a longer part now\n", encoding="utf-8")

    result = call_tool(project, "model.mass_props", MASS, FakeKernel(), monkeypatch)

    assert sealed.read_bytes() == b"volume=1000.0\n"
    assert result.payload is not None
    assert [(row["volume_mm3"], row["mass_g"]) for row in result.payload["parts"]] == [
        (1000.0, 1000.0 * DENSITY / 1000),
        (4000.0, 4000.0 * DENSITY / 1000),
    ]


def test_a_tool_sends_the_provider_geometry_and_only_the_declarations_it_reads(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mass, section = FakeKernel(), FakeKernel()

    call_tool(project, "model.mass_props", MASS, mass, monkeypatch)
    call_tool(project, "model.section", SECTION, section, monkeypatch)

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
    assert step == project / ".benchhand/sealed/versions/v1/build/parts/LMP-0001.step"


def test_a_section_saves_its_drawing_under_the_versions_exports_and_lists_it_as_an_artifact(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = call_tool(project, "model.section", SECTION, FakeKernel(), monkeypatch)

    saved = project / ".benchhand" / "exports" / "v1" / "section.svg"
    assert saved.read_bytes() == b"<svg/>\n"
    assert [(each.path, each.role, each.bytes) for each in result.artifacts or []] == [
        (str(saved), "section", 7)
    ]
    assert not list((project / ".benchhand" / "work" / "kernel").iterdir())


def test_a_staged_build_is_inspected_by_its_job_id(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stage(project, "build-01JDQ4", {"LMP-0003": 3000.0})
    kernel = FakeKernel()

    result = call_tool(
        project, "model.mass_props", {"version": {"staged": "build-01JDQ4"}}, kernel, monkeypatch
    )

    assert result.payload is not None
    assert [(row["pn"], row["volume_mm3"]) for row in result.payload["parts"]] == [("LMP-0003", 3000.0)]
    ((_hook, request),) = kernel.requests
    assert request["geometry"][0]["step"]["path"] == str(
        project / ".benchhand/staging/build-01JDQ4/build/parts/LMP-0003.step"
    )


def test_a_version_that_isnt_sealed_gives_spec_003s_finding_and_sends_nothing(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = FakeKernel()

    result = call_tool(project, "model.measure", {**MEASURE, "version": "v9"}, kernel, monkeypatch)

    assert (result.status, [finding.code for finding in result.findings]) == (
        EnvelopeStatus.error,
        ["version.not_sealed"],
    )
    assert kernel.requests == []


def test_a_step_file_query_hashes_the_file_the_call_opened(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "design" / "studies").mkdir()
    study = project / "design" / "studies" / "bracket.step"
    study.write_bytes(b"ISO-10303-21;\n")
    kernel = FakeKernel()
    arguments = {"step": "design/studies/bracket.step", "select": {"kind": "faces"}}

    result = call_tool(project, "model.inspect", arguments, kernel, monkeypatch)

    assert result.payload == {"operation": "inspect", "step": {"faces": 18}}
    ((_hook, request),) = kernel.requests
    assert request["operation"] == "step_query"
    assert request["step"] == {"path": str(study), "sha256": hashlib.sha256(study.read_bytes()).hexdigest()}
    assert result.provenance is not None
    assert "design/studies/bracket.step" in {item.path for item in result.provenance.inputs}


# --------------------------------------------------------------------------- model.export

EXPORT = {"version": "v1", "parts": ["LMP-0001", "LMP-0004"], "formats": ["stl", "3mf"]}
EXPORTS = ".benchhand/exports"


def test_an_export_writes_the_verified_files_under_the_versions_exports_and_returns_an_export_payload(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sealed, staging = tree_digest(project, ".benchhand/sealed"), tree_digest(project, ".benchhand/staging")

    result = call_tool(project, "model.export", EXPORT, FakeKernel(), monkeypatch)

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    payload = ExportPayload.model_validate(result.payload)
    assert [(each.pn, each.format.value, each.path) for each in payload.files] == [
        ("LMP-0001", "stl", f"{EXPORTS}/v1/LMP-0001.stl"),
        ("LMP-0001", "3mf", f"{EXPORTS}/v1/LMP-0001.3mf"),
        ("LMP-0004", "stl", f"{EXPORTS}/v1/LMP-0004.stl"),
        ("LMP-0004", "3mf", f"{EXPORTS}/v1/LMP-0004.3mf"),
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
    assert (
        project / EXPORTS / "v1" / "LMP-0001.3mf"
    ).read_bytes() == b"3mf LMP-0001 volume=1000.0 #336699 PETG\n"
    assert sorted(path.name for path in (project / EXPORTS / "v1").iterdir()) == sorted(
        f"{pn}.{fmt}" for pn in ("LMP-0001", "LMP-0004") for fmt in ("stl", "3mf")
    )
    assert (tree_digest(project, ".benchhand/sealed"), tree_digest(project, ".benchhand/staging")) == (
        sealed,
        staging,
    )
    assert sorted(each.role for each in result.artifacts or []) == ["export-3mf"] * 2 + ["export-stl"] * 2


def test_a_cracked_mesh_gives_one_finding_naming_the_part_and_the_condition_and_its_file_is_not_kept(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = FakeKernel(cracked=[("LMP-0001", "stl")])

    result = call_tool(project, "model.export", EXPORT, kernel, monkeypatch)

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
    assert not (project / EXPORTS / "v1" / "LMP-0001.stl").exists()


def test_an_old_version_exports_its_own_geometry_after_a_working_tree_change(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-065: v1's geometry and its record's colour, not the working tree's: the working part has since got another
    colour and a longer model."""
    part_yaml = project / "design" / "parts" / "LMP-0001" / "part.yaml"
    part_yaml.write_text(
        part_yaml.read_text(encoding="utf-8").replace("#336699", "#FF0000"), encoding="utf-8"
    )
    working = project / "design" / "parts" / "LMP-0001" / "model.py"
    working.write_text(working.read_text(encoding="utf-8") + "\n# longer\n", encoding="utf-8")
    kernel = FakeKernel()

    result = call_tool(project, "model.export", {**EXPORT, "parts": ["LMP-0001"]}, kernel, monkeypatch)

    assert result.status is EnvelopeStatus.ok
    assert (
        project / EXPORTS / "v1" / "LMP-0001.3mf"
    ).read_bytes() == b"3mf LMP-0001 volume=1000.0 #336699 PETG\n"
    ((_hook, request),) = kernel.requests
    assert request["parts"] == [{"pn": "LMP-0001", "colour": "#336699", "material": "PETG"}]


def test_a_staged_build_exports_by_its_job_id(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stage(project, "build-01JDQ4", {"LMP-0001": 1500.0})
    staging = tree_digest(project, ".benchhand/staging")
    sealed = tree_digest(project, ".benchhand/sealed")

    result = call_tool(
        project,
        "model.export",
        {"version": {"staged": "build-01JDQ4"}, "formats": ["stl"]},
        FakeKernel(),
        monkeypatch,
    )

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    payload = ExportPayload.model_validate(result.payload)
    assert [each.path for each in payload.files] == [f"{EXPORTS}/build-01JDQ4/LMP-0001.stl"]
    assert (project / payload.files[0].path).read_bytes() == b"stl LMP-0001 volume=1500.0 #336699 PETG\n"
    assert (tree_digest(project, ".benchhand/staging"), tree_digest(project, ".benchhand/sealed")) == (
        staging,
        sealed,
    )


def test_a_staged_builds_part_whose_record_changed_since_the_build_is_exported_without_its_declarations(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage(project, "build-01JDQ4", {"LMP-0001": 1500.0})
    part = project / "design" / "parts" / "LMP-0001" / "part.yaml"
    part.write_text(part.read_text(encoding="utf-8").replace("#336699", "#00FF00"), encoding="utf-8")
    kernel = FakeKernel()

    result = call_tool(
        project,
        "model.export",
        {"version": {"staged": "build-01JDQ4"}, "formats": ["stl"]},
        kernel,
        monkeypatch,
    )

    assert result.status is EnvelopeStatus.ok
    assert [finding.code for finding in result.findings] == ["kernel.declaration_moved"]
    ((_hook, request),) = kernel.requests
    assert request["parts"] == [{"pn": "LMP-0001"}]


def test_a_part_the_version_holds_no_geometry_for_is_refused_by_name_and_sends_nothing(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = FakeKernel()

    result = call_tool(
        project, "model.export", {**EXPORT, "parts": ["LMP-0001", "LMP-0009"]}, kernel, monkeypatch
    )

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, "LMP-0009" in finding.message) for finding in result.findings] == [
        ("kernel.geometry_missing", True)
    ]
    assert kernel.requests == []
    assert not (project / EXPORTS).exists()
