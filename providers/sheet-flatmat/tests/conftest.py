# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider as the host starts it, ``python -m benchhand_sheet_flatmat``, driven by the conformance kit."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment

FOLDER = Path(__file__).resolve().parents[1]
MANIFEST = FOLDER / "benchhand-provider.toml"


def launch_command(manifest: dict[str, Any]) -> list[str]:
    """The manifest's own ``command``, with this interpreter, which has the provider installed, for ``python``."""
    command = list(manifest["command"])
    if command[0] == "python":
        command[0] = sys.executable
    return command


COMMAND = launch_command(load_manifest(MANIFEST))
METHOD = "cad-app/unfold"


@pytest.fixture
def kit(tmp_path: Path) -> Kit:
    scratch = tmp_path / "kit"
    scratch.mkdir()
    return Kit(
        command=COMMAND, scratch=scratch, env=provider_environment([]), manifest=load_manifest(MANIFEST)
    )


def call(kit: Kit, unfold_input: dict[str, Any], dxf: str = "flat/part.dxf") -> tuple[dict[str, Any], str]:
    """One ``cad-app/unfold`` call on a fresh provider: the reply and the request's ``outDir``. The input's ``dxf``
    is ``dxf`` beneath ``outDir`` unless ``unfold_input`` names one. The kit checks that the provider writes only
    the artifacts it lists, under ``outDir``."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        params["input"] = {"kFactor": 0.44, "dxf": f"{params['outDir']}/{dxf}", **unfold_input}
        reply = kit.checked_call(session, METHOD, params)
        return reply.message, params["outDir"]
