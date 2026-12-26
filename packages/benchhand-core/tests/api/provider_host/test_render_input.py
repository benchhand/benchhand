# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's check of a `solver/render` call's input (`providers/render_input.py`; M6.8b), against a synthetic
provider that declares the hook: the input before it is sent."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.providers import HookRequest, call_hook

from .support import KILLED_SECONDS, PROTOCOL_SCHEMA, Session, manifest

RENDER = ("solver", "render")
SHA = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
SUGGESTION = {"status": "unknown", "reason": "a picture judges nothing"}


def render_input(tmp_path: Path, **changes: Any) -> dict[str, Any]:
    """A `SolverRenderInput` whose mesh, group map and results are files beside `outDir`, with `changes`."""
    files = tmp_path / "cache"
    files.mkdir(exist_ok=True)
    for name in ("mesh.msh", "groups.json", "results.frd"):
        (files / name).write_text("x", encoding="ascii")
    return {
        "solve": {
            "mesh": str(files / "mesh.msh"),
            "meshSha256": SHA,
            "groupMap": str(files / "groups.json"),
            "material": {"eMpa": 2000.0, "nu": 0.35},
            "held": [1],
            "forces": [{"group": 2, "forceN": [0.0, -10.0, 0.0]}],
            "excludeMm": 20.0,
        },
        "results": str(files / "results.frd"),
        "resultsSha256": SHA,
        "image": str(tmp_path / "out" / "tip.png"),
        "level": 3,
        "converged": True,
        "label": "homogeneous solid model",
        **changes,
    }


def render_call(session: Callable[..., Session], tmp_path: Path, **changes: Any) -> tuple[Any, Session]:
    """One `solver/render` call through `call_hook`; `changes` change the input."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    config = {
        "reply": {"hooks": [{"kind": "solver", "id": "render"}]},
        "result": {"coverage": SUGGESTION, "artifacts": []},
    }
    each = session(config, manifest(RENDER))
    each.connection.start()
    params = {"projectRoot": str(tmp_path), "outDir": str(out), "input": render_input(tmp_path, **changes)}
    return call_hook([each.connection], HookRequest(*RENDER, params)).result(timeout=KILLED_SECONDS), each


def _refused(outcome: Any, each: Session, pointer: str) -> str:
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.invalid_params"
    assert outcome.failure.pointer == pointer
    assert outcome.coverage == "unknown"
    assert "solver/render" not in each.methods()
    return outcome.failure.message


def test_an_input_that_breaks_its_definition_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, each = render_call(session, tmp_path, level=0)

    _refused(outcome, each, "/input/level")
    assert (
        outcome.failure.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/SolverRenderInput/properties/level/minimum"
    )


@pytest.mark.parametrize("place", ["/project/out/tip.png", "@out/../tip.png", "@out"])
def test_an_image_outside_its_out_dir_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path, place: str
) -> None:
    image = place.replace("@out", str(tmp_path / "out"))
    outcome, each = render_call(session, tmp_path, image=image)

    assert _refused(outcome, each, "/input/image") == (
        f"the solver/render input image {image} is not a plain path beneath the request's outDir"
    )


@pytest.mark.parametrize("source", ["results", "mesh", "groupMap"])
def test_an_image_that_is_a_file_the_render_reads_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path, source: str
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    read = out / "read.bin"
    read.write_text("x", encoding="ascii")
    base = render_input(tmp_path)
    changes = (
        {"results": str(read)} if source == "results" else {"solve": {**base["solve"], source: str(read)}}
    )
    outcome, each = render_call(session, tmp_path, image=str(read), **changes)

    message = _refused(outcome, each, "/input/image")
    assert message.endswith("so writing the picture would replace a file the render reads")
    assert source in message
