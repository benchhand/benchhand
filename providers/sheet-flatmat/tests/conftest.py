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


def make_kit(scratch: Path) -> Kit:
    scratch.mkdir(exist_ok=True)
    return Kit(
        command=COMMAND, scratch=scratch, env=provider_environment([]), manifest=load_manifest(MANIFEST)
    )


@pytest.fixture
def kit(tmp_path: Path) -> Kit:
    return make_kit(tmp_path / "kit")


@pytest.fixture(scope="module")
def module_kit(tmp_path_factory: pytest.TempPathFactory) -> Kit:
    """One kit for a module whose cases share their provider calls, made once."""
    return make_kit(tmp_path_factory.mktemp("kit"))


K_FIELDS = ("kFactor", "kTable", "kStandard")


def _input(params: dict[str, Any], given: dict[str, Any], dxf: str, default_k: bool = True) -> dict[str, Any]:
    """``given`` with the DXF beneath ``outDir`` and, unless it names a K model or ``default_k`` is off, a scalar K
    of 0.44."""
    named = any(name in given for name in K_FIELDS)
    scalar = {"kFactor": 0.44} if default_k and not named else {}
    return {**scalar, "dxf": f"{params['outDir']}/{dxf}", **given}


def calls(
    kit: Kit, inputs: list[dict[str, Any]], dxf: str = "flat/part.dxf", *, default_k: bool = True
) -> list[dict[str, Any]]:
    """Several ``cad-app/unfold`` calls in one provider process, one after the other: each reply, whole. Each
    input gets a scalar K of 0.44 unless it names a K model. The kit checks that the provider writes only the
    artifacts it lists, under each call's own ``outDir``."""
    replies = []
    with kit.ready() as (session, _):
        for given in inputs:
            params = kit.hook_params(session, METHOD)
            params["input"] = _input(params, given, dxf, default_k)
            replies.append(kit.checked_call(session, METHOD, params).message)
    return replies


def call(kit: Kit, unfold_input: dict[str, Any], dxf: str = "flat/part.dxf") -> tuple[dict[str, Any], str]:
    """One ``cad-app/unfold`` call on a fresh provider: the reply and the request's ``outDir``."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        params["input"] = _input(params, unfold_input, dxf)
        reply = kit.checked_call(session, METHOD, params)
        return reply.message, params["outDir"]
