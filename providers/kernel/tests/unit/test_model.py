# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Loading a part's ``model.py`` (spec 016, FR-020; bead bhn-75lt9), kernel-free: the loader builds from the bytes
the file holds now. The kernel suites (``tests/kernel/test_build.py``) hold the rest of the model contract, as each
adapter applies it."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from benchhand_kernel.model import ModelError, build_result, load_model

MODEL = "PARAMS = {{'width': {width}}}\n\n\ndef build(params):\n    return params['width']\n"


def test_an_edit_that_keeps_the_size_and_the_modification_time_still_changes_what_is_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A same-size edit within one timestamp, such as two saves in one second: a timestamp-checked bytecode cache
    would return the first build. The loader writes no cache, so the folder holds only the model afterwards."""
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    path = tmp_path / "model.py"
    fixed = 1_700_000_000_000_000_000
    path.write_text(MODEL.format(width=20), encoding="utf-8")
    os.utime(path, ns=(fixed, fixed))

    first = build_result(path)
    path.write_text(MODEL.format(width=30), encoding="utf-8")
    os.utime(path, ns=(fixed, fixed))
    second = build_result(path)

    assert (first, second) == (20, 30)
    assert sorted(each.name for each in tmp_path.iterdir()) == ["model.py"]


def test_a_model_that_cannot_be_read_names_its_file(tmp_path: Path) -> None:
    path = tmp_path / "absent" / "model.py"

    with pytest.raises(ModelError) as refused:
        build_result(path)

    assert str(refused.value) == f"{path}: it can't be read: No such file or directory"


def test_a_model_given_a_relative_path_keeps_its_module_metadata_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A direct caller may pass a relative path: the module still carries a spec, a loader and an absolute
    ``__file__`` for the resolved file, as an import would set them, and ``build`` sees them."""
    (tmp_path / "model.py").write_text(
        "PARAMS = {}\n\n\ndef build(params):\n    return __spec__.origin, __loader__.path, __file__\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    module = load_model(Path("model.py"))
    absolute = str(tmp_path.resolve() / "model.py")

    assert (module.__spec__.origin, module.__spec__.name) == (absolute, module.__name__)
    assert (module.__loader__.path, module.__file__) == (absolute, absolute)
    assert build_result(Path("model.py")) == (absolute, absolute, absolute)
