# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's model and the files beside it read once against the saved version's sha256, kernel-free (bead
bhn-zr467): the model is loaded from its verified copy, so a ``lib/`` helper it reads through ``__file__`` is the
saved bytes whatever the staged file holds once the copy is made, and a staged file that isn't the saved bytes is
``kernel.source_changed`` before any model code runs."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import inputs, sources
from benchhand_kernel.model import build_result
from benchhand_kernel.part import build_part

MODEL = (
    "from pathlib import Path\n\n\n"
    "def build(params):\n"
    "    return (Path(__file__).parents[2] / 'lib' / 'shade.txt').read_text()\n"
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _staged(tmp_path: Path) -> tuple[dict[str, Any], Path]:
    """A staged source with LMP-0004's model, which reads ``lib/shade.txt`` beside it, and its request."""
    root = tmp_path / "project" / "source"
    (root / "parts" / "LMP-0004").mkdir(parents=True)
    (root / "lib").mkdir()
    (root / "parts" / "LMP-0004" / "model.py").write_text(MODEL)
    (root / "lib" / "shade.txt").write_text("saved")
    files = {
        "parts/LMP-0004/model.py": _sha(MODEL.encode()),
        "lib/shade.txt": _sha(b"saved"),
    }
    request = {
        "pn": "LMP-0004",
        "model": str(root / "parts" / "LMP-0004" / "model.py"),
        "project_root": str(tmp_path / "project"),
        "sources": {"root": str(root), "files": files},
    }
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    return request, scratch


def test_the_model_runs_from_its_verified_copy_and_reads_the_saved_helper_after_the_staged_one_changes(
    tmp_path: Path,
) -> None:
    request, scratch = _staged(tmp_path)

    loaded = sources.staged_model(request, scratch)
    (Path(request["sources"]["root"]) / "lib" / "shade.txt").write_text("edited")

    assert loaded == sources.copy_of(request, scratch) == scratch / "source/parts/LMP-0004/model.py"
    assert build_result(loaded) == "saved"


@pytest.mark.parametrize(
    ("edit", "why"),
    [
        pytest.param(
            lambda root: (root / "lib" / "shade.txt").write_text("edited"), "hashes to", id="edited"
        ),
        pytest.param(lambda root: (root / "lib" / "shade.txt").unlink(), "is missing", id="removed"),
    ],
)
def test_a_staged_helper_that_isn_t_the_saved_bytes_is_source_changed_and_nothing_is_copied(
    tmp_path: Path, edit: Any, why: str
) -> None:
    request, scratch = _staged(tmp_path)
    edit(Path(request["sources"]["root"]))

    with pytest.raises(inputs.InputError) as refused:
        sources.staged_model(request, scratch)

    assert refused.value.code == sources.SOURCE_CHANGED
    assert why in str(refused.value)
    assert not (scratch / "source/lib/shade.txt").exists()


def test_a_model_that_isn_t_among_the_sources_is_source_changed(tmp_path: Path) -> None:
    request, scratch = _staged(tmp_path)
    del request["sources"]["files"]["parts/LMP-0004/model.py"]

    with pytest.raises(inputs.InputError) as refused:
        sources.staged_model(request, scratch)

    assert refused.value.code == sources.SOURCE_CHANGED


def test_a_request_with_no_sources_loads_the_model_from_its_path(tmp_path: Path) -> None:
    request, scratch = _staged(tmp_path)
    del request["sources"]

    assert sources.staged_model(request, scratch) == Path(request["model"])


def test_the_worker_fails_a_part_whose_staged_helper_changed_before_any_model_code_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker's ``build_part`` reads the sources before it imports the kernel or runs the model: an edited helper
    fails the part with ``kernel.source_changed``, which the core reports as ``build.source_changed``."""
    request, scratch = _staged(tmp_path)
    monkeypatch.chdir(scratch)
    (Path(request["sources"]["root"]) / "lib" / "shade.txt").write_text("edited")
    request |= {
        "kernel": "cadquery",
        "out_dir": str(tmp_path),
        **{role: str(tmp_path / f"out.{role}") for role in ("step", "glb", "record")},
    }

    result = build_part(request)

    assert (result["ok"], result["error"]["code"]) == (False, sources.SOURCE_CHANGED)
