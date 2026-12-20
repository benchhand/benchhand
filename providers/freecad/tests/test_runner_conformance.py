# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The test-only ``cad-app`` provider against spec 010's conformance kit, with a stand-in ``freecadcmd`` (spec 015,
FR-056, FR-068).

``just provider-conformance --manifest providers/freecad/tests/cad_app/freecad-test.toml`` runs the same kit,
and finds ``freecadcmd`` on ``PATH`` as this test puts it there.

Spec 010's host doesn't offer the ``artifacts`` feature yet (``negotiation.HOST_FEATURES``), so no provider can
list an artifact through it. The listed-artifact case runs through the kit, which offers the feature and checks
that the call wrote nothing outside ``outDir`` and nothing there it didn't list, and then hands the provider's
answer to the host's own verification, ``calls.outcome_of``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_core.providers.calls import outcome_of
from benchhand_core.providers.connection import HookRequest
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from freecad_stand_in import TEST_MANIFEST, make_stand_in
from provider_conformance.cli import run_provider


@pytest.fixture
def stand_in_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    stand_in = make_stand_in(tmp_path / "freecad")
    monkeypatch.setenv("PATH", f"{stand_in.freecadcmd.parent}:{os.environ['PATH']}")
    monkeypatch.delenv("FREECADCMD", raising=False)
    return stand_in.freecadcmd


@pytest.mark.usefixtures("stand_in_on_path")
def test_provider_conformance_passes_against_the_test_manifest() -> None:
    name, status, report = run_provider(TEST_MANIFEST, None, None)

    assert name == "freecad-test"
    assert status == 0, report
    assert "0 failed, 0 incomplete" in report


def test_result_with_listed_artifact_passes_host_verification(stand_in_on_path: Path, tmp_path: Path) -> None:
    """The job writes ``drawing.pdf`` in ``outDir`` and lists it; its spec and result live in the call's scratch
    folder, which is gone when the call is answered, so ``outDir`` holds only the listed file (FR-068)."""
    manifest = load_manifest(TEST_MANIFEST)
    kit = Kit(
        command=[str(stand_in_on_path), *manifest["command"][1:]],
        scratch=(tmp_path / "kit").resolve(),
        env=provider_environment([]),
        manifest=manifest,
        inputs={"cad-app/drawing": {"call": {"mode": "artifact"}}},
    )
    kit.scratch.mkdir()
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "cad-app/drawing")
        reply = kit.checked_call(session, "cad-app/drawing", params)
        result = reply.message["result"]
        out_dir = Path(params["outDir"])
        scratch = Path(result["output"]["scratch"])
        listed = sorted(path.name for path in out_dir.iterdir())
        scratch_left = scratch.exists()

    outcome = outcome_of(result, HookRequest("cad-app", "drawing", dict(params)))

    assert outcome.coverage == "pass", outcome.reason
    assert [(each.name, each.data) for each in outcome.artifacts] == [
        ("drawing.pdf", b"%PDF-1.7 a test drawing\n")
    ]
    assert listed == ["drawing.pdf"]
    assert not scratch.is_relative_to(out_dir)
    assert result["output"]["cwd"] == str(scratch)
    assert scratch_left is False
