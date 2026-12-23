# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the provider refuses before flatmat or OCP sees the request, and the features it requires."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from conftest import METHOD, call, launch_command
from parts import Part, folded, write_step

L_PART = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 2.0),))
MAX_STEP_BYTES = 256 * 1024**2


def _files(*roots: Path) -> set[Path]:
    return {path for root in roots for path in root.rglob("*")}


def _error(message: dict[str, Any]) -> tuple[str, str]:
    return message["error"]["data"]["code"], message["error"]["message"]


@pytest.mark.parametrize("target", ["inside", "outside"])
def test_a_dxf_whose_parent_is_a_link_is_refused_before_anything_is_written(
    kit: Kit, tmp_path: Path, target: str
) -> None:
    step = write_step(folded(L_PART), tmp_path / "l.step")
    outside = tmp_path / "outside"
    outside.mkdir()
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        out_dir = Path(params["outDir"])
        pointed = out_dir / "real" if target == "inside" else outside
        pointed.mkdir(exist_ok=True)
        (out_dir / "flat").symlink_to(pointed, target_is_directory=True)
        before = _files(out_dir, outside)
        params["input"] = {"step": str(step), "kFactor": 0.44, "dxf": f"{out_dir}/flat/part.dxf"}
        message = kit.checked_call(session, METHOD, params).message
        after = _files(out_dir, outside)
    assert _error(message) == (
        "invalid-params",
        "the input's dxf passes through a symbolic link beneath the request's outDir",
    )
    assert after == before


def test_a_dxf_that_is_itself_a_link_is_refused(kit: Kit, tmp_path: Path) -> None:
    step = write_step(folded(L_PART), tmp_path / "l.step")
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        out_dir = Path(params["outDir"])
        (out_dir / "part.dxf").symlink_to(out_dir / "elsewhere.dxf")
        params["input"] = {"step": str(step), "kFactor": 0.44, "dxf": f"{out_dir}/part.dxf"}
        message = kit.checked_call(session, METHOD, params).message
    assert _error(message)[0] == "invalid-params"
    assert not (out_dir / "elsewhere.dxf").exists()


def _fifo(tmp_path: Path) -> Path:
    path = tmp_path / "part.step"
    os.mkfifo(path)
    return path


def _link(tmp_path: Path) -> Path:
    path = tmp_path / "part.step"
    path.symlink_to(write_step(folded(L_PART), tmp_path / "real.step"))
    return path


def _oversized(tmp_path: Path) -> Path:
    path = tmp_path / "part.step"
    with path.open("wb") as stream:
        stream.truncate(MAX_STEP_BYTES + 1)  # sparse, on Linux and macOS alike
    return path


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (_fifo, "the input's step is not a regular file: a link, a pipe or a device is refused"),
        (_link, "the input's step is not a regular file: a link, a pipe or a device is refused"),
        (_oversized, f"the input's step is {MAX_STEP_BYTES + 1} bytes, over the limit of {MAX_STEP_BYTES}"),
        (lambda tmp_path: tmp_path / "missing.step", "the input's step doesn't exist"),
    ],
    ids=["fifo", "symlink", "oversized", "missing"],
)
def test_a_step_that_isnt_a_readable_regular_file_within_the_limit_is_refused(
    kit: Kit, tmp_path: Path, make, message: str
) -> None:
    step = make(tmp_path)
    reply, out_dir = call(kit, {"step": str(step)})
    assert _error(reply) == ("invalid-params", message)
    assert _files(Path(out_dir)) == set()


def test_a_host_that_doesnt_offer_artifacts_gets_required_feature_missing(kit: Kit) -> None:
    with kit.session() as session:
        reply = kit.initialize_reply(session, features=("progress", "project-root", "cancel"))
    assert reply["error"]["data"]["code"] == "required-feature-missing"


def test_the_initialize_reply_requires_artifacts_and_lists_rich_unfold(kit: Kit) -> None:
    """C-24: ``rich-unfold`` is how a host learns that this provider takes the richer input."""
    assert kit.first_result()["features"] == {
        "required": ["artifacts"],
        "optional": ["progress", "cancel", "project-root", "rich-unfold"],
    }


def test_an_unknown_input_property_is_dropped_and_the_call_passes(kit: Kit, tmp_path: Path) -> None:
    step = write_step(folded(L_PART), tmp_path / "l.step")
    reply, _ = call(kit, {"step": str(step), "finish": "brushed"})
    assert reply["result"]["coverage"] == {"status": "pass"}


def test_a_bad_input_value_names_its_schema_path_in_the_error_detail(kit: Kit, tmp_path: Path) -> None:
    reply, _ = call(kit, {"step": str(tmp_path / "l.step"), "kFactor": 1.5})
    assert _error(reply)[0] == "invalid-params"
    detail = reply["error"]["data"]["detail"]
    assert detail["pointer"] == "/input/kFactor"
    assert detail["schemaPath"].endswith("CadAppUnfoldInput/properties/kFactor/maximum")


def test_the_kit_starts_the_manifests_own_command_with_this_interpreter_for_python() -> None:
    assert launch_command({"command": ["python", "-m", "benchhand_sheet_flatmat"]}) == [
        sys.executable,
        "-m",
        "benchhand_sheet_flatmat",
    ]
    assert launch_command({"command": ["sheet-flatmat", "serve"]}) == ["sheet-flatmat", "serve"]


def test_the_scratch_dxf_is_removed_when_closing_its_handle_fails(tmp_path: Path, monkeypatch) -> None:
    from benchhand_sheet_flatmat import provider

    real_close = os.close
    handles: list[int] = []

    def failing_close(handle: int) -> None:
        handles.append(handle)
        raise OSError("close failed")

    monkeypatch.setattr(provider.os, "close", failing_close)
    with pytest.raises(OSError, match="close failed"):
        provider.rendered_dxf(None, str(tmp_path))
    monkeypatch.undo()
    for handle in handles:
        real_close(handle)
    assert len(handles) == 1
    assert list(tmp_path.iterdir()) == []
