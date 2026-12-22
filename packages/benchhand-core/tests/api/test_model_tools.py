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
from benchhand_contracts.models.model.inspect_schema import InspectPayload
from benchhand_contracts.models.sdk.describe_schema import SdkDescription
from benchhand_core.kernel.tools import inspect_body
from benchhand_core.middleware import CallContext, Envelope, Surface
from benchhand_core.tools import wiring
from benchhand_sdk import describe
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

from api.kernel_support import DENSITY, FakeKernel, lamp_arm, publish, set_density, stage, tree_digest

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
    bodies = {**wiring.BODIES, tool: lambda _inputs: inspect_body(tool, kernel)}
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
