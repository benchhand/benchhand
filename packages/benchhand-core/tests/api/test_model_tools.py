# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel tools through spec 011's chain (spec 016). Each test loads the shipped registry through
``build_chain`` and calls the real chain, so validation, the payload check and the stamp are the chain's (FR-053).

``sdk.describe`` (FR-049; research R15) answers from the SDK's signature listing with no flag on, starting no
provider and loading no kernel."""

from __future__ import annotations

import sys
from importlib import metadata
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.sdk.describe_schema import SdkDescription
from benchhand_core.middleware import CallContext, Surface
from benchhand_sdk import describe
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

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
