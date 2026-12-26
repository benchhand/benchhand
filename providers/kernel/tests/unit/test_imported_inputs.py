# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the worker refuses of a part imported as STEP before its STEP reader runs, kernel-free (PR #1412 review r1):
a request with no ``sources``, a STEP file over the read bound or outside the project, a STEP file reached through
a link, and an output that would write over or remove the imported file. Each refusal leaves the imported file's
bytes as they were."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import destinations, inputs, sources
from benchhand_kernel.part import build_part

PN = "IMP-0001"
STEP_BYTES = (
    b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n/* the vendor's bracket */\nENDSEC;\nEND-ISO-10303-21;\n"
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _imported(tmp_path: Path) -> tuple[dict[str, Any], Path]:
    """The worker request of :data:`PN`, imported from ``parts/<PN>/part.step`` of a staged source, its outputs below
    ``out/``, and the scratch folder it runs in."""
    project = tmp_path / "project"
    root = project / "source"
    folder = root / "parts" / PN
    folder.mkdir(parents=True)
    (folder / "part.step").write_bytes(STEP_BYTES)
    out = project / "out"
    (out / "parts" / PN).mkdir(parents=True)
    scratch = out / "scratch" / PN
    scratch.mkdir(parents=True)
    request = {
        "pn": PN,
        "name": PN,
        "model": str(folder / "part.step"),
        "model_format": "step",
        "kernel": "cadquery",
        "project_root": str(project),
        "out_dir": str(out),
        "expected_solids": 1,
        "sources": {"root": str(root), "files": {f"parts/{PN}/part.step": _sha(STEP_BYTES)}},
        **{role: str(out / "parts" / PN / f"part.{role}") for role in ("step", "glb", "record")},
    }
    return request, scratch


@pytest.mark.parametrize("digest", ["valid", "bad"])
def test_an_output_at_the_imported_step_is_refused_and_the_step_keeps_its_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, digest: str
) -> None:
    """PR #1412 review r1, P0: ``outputs.step`` set to the imported file would have the AP242 writer write over it,
    and with a bad digest the failed part's cleanup would remove it. Both are refused before anything is read or
    written, and the file keeps its bytes."""
    request, scratch = _imported(tmp_path)
    monkeypatch.chdir(scratch)
    request["step"] = request["model"]
    if digest == "bad":
        request["sources"]["files"][f"parts/{PN}/part.step"] = "0" * 64

    result = build_part(request)

    assert (result["ok"], result["error"]["code"]) == (False, destinations.DESTINATION_REFUSED), result
    assert Path(request["model"]).read_bytes() == STEP_BYTES


@pytest.mark.parametrize(
    ("where", "why"),
    [
        pytest.param(lambda out, _model: out.parent / "elsewhere.step", "isn't below", id="outside-outDir"),
        pytest.param(
            lambda out, _model: out / "parts" / PN / "part.glb", "another of its outputs", id="shared"
        ),
    ],
)
def test_an_output_outside_out_dir_or_shared_with_another_output_is_refused(
    tmp_path: Path, where: Any, why: str
) -> None:
    request, _ = _imported(tmp_path)
    request["step"] = str(where(Path(request["out_dir"]), Path(request["model"])))

    refused = destinations.refusal(request)

    assert refused is not None
    assert why in refused


def test_an_output_that_already_holds_a_file_is_refused_and_kept(tmp_path: Path) -> None:
    request, _ = _imported(tmp_path)
    Path(request["glb"]).write_bytes(b"someone's file")

    refused = destinations.refusal(request)

    assert refused is not None
    assert "already holds a file" in refused
    assert Path(request["glb"]).read_bytes() == b"someone's file"


def test_a_step_request_with_no_sources_is_refused_before_its_file_is_parsed(tmp_path: Path) -> None:
    """PR #1412 review r1, P1: with no ``sources`` the STEP file went from its path straight to OCCT, with no size,
    regular-file or project-root check."""
    request, scratch = _imported(tmp_path)
    del request["sources"]

    with pytest.raises(inputs.InputError) as refused:
        sources.staged_model(request, scratch)

    assert refused.value.code == sources.SOURCE_CHANGED
    assert "names no sources" in str(refused.value)


def test_a_script_request_with_no_sources_still_loads_its_model_from_its_path(tmp_path: Path) -> None:
    request, scratch = _imported(tmp_path)
    del request["sources"]
    request["model_format"] = "script"

    assert sources.staged_model(request, scratch) == Path(request["model"])


def test_an_imported_step_over_the_read_bound_is_refused_before_it_is_parsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request, scratch = _imported(tmp_path)
    monkeypatch.setattr(inputs, "MAX_BYTES", len(STEP_BYTES) - 1)

    with pytest.raises(inputs.InputError) as refused:
        sources.staged_model(request, scratch)

    assert refused.value.code == inputs.INPUT_TOO_LARGE
    assert not (scratch / sources.COPY_DIR).exists()


def test_an_imported_step_whose_sources_are_outside_the_project_is_refused_before_it_is_parsed(
    tmp_path: Path,
) -> None:
    request, scratch = _imported(tmp_path)
    request["project_root"] = str(tmp_path / "another-project")

    with pytest.raises(inputs.InputError) as refused:
        sources.staged_model(request, scratch)

    assert refused.value.code == inputs.INPUT_OUTSIDE
    assert not (scratch / sources.COPY_DIR).exists()


def test_an_imported_step_that_is_a_link_to_a_saved_sibling_is_refused_and_the_sibling_isn_t_read(
    tmp_path: Path,
) -> None:
    """PR #1412 review r1, P0: the declared path is the part's identity, so a link there to another file the saved
    version lists is refused, never read in its place."""
    request, scratch = _imported(tmp_path)
    declared = Path(request["model"])
    sibling = declared.with_name("alternate.step")
    sibling.write_bytes(b"ISO-10303-21; another solid\n")
    declared.unlink()
    declared.symlink_to(sibling.name)
    request["sources"]["files"] = {
        f"parts/{PN}/part.step": _sha(sibling.read_bytes()),
        f"parts/{PN}/alternate.step": _sha(sibling.read_bytes()),
    }

    with pytest.raises(inputs.InputError) as refused:
        sources.staged_model(request, scratch)

    assert refused.value.code == inputs.INPUT_UNREADABLE
    assert "through a link" in str(refused.value)


def test_a_failed_part_keeps_an_output_destination_saved_after_the_vacancy_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1412 review r2, P0: a file saved at a requested output after the vacancy check, by anything but the part,
    is not the part's to remove when it fails before writing a byte."""
    request, scratch = _imported(tmp_path)
    monkeypatch.chdir(scratch)

    def saved_then_failed(_request: dict[str, Any], _scratch: Path) -> Path:
        Path(request["glb"]).write_bytes(b"saved meanwhile")
        raise inputs.InputError(sources.SOURCE_CHANGED, "the source changed")

    monkeypatch.setattr(sources, "staged_model", saved_then_failed)

    result = build_part(request)

    assert result["ok"] is False
    assert result["error"]["code"] == sources.SOURCE_CHANGED
    assert Path(request["glb"]).read_bytes() == b"saved meanwhile"
