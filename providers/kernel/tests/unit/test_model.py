# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Loading a part's ``model.py`` (spec 016, FR-020; bead bhn-75lt9), kernel-free: the loader builds from the bytes
the file holds now. The kernel suites (``tests/kernel/test_build.py``) hold the rest of the model contract, as each
adapter applies it."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import pytest
from benchhand_kernel.model import (
    ModelError,
    build_result,
    forget_loaded,
    load_model,
    loaded_sha256,
    local_imports,
)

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


def test_the_loaded_digest_is_of_the_bytes_compiled_not_of_the_file_saved_after(tmp_path: Path) -> None:
    """Review P1, FR-020: ``loaded_sha256`` names the source the model was compiled from. A save after the load
    doesn't change it, a second load of other bytes leaves no one source to name, and ``forget_loaded`` clears it
    before the next part."""
    path = tmp_path / "model.py"
    compiled = b"PARAMS = {}\n\n\ndef build(params):\n    return 1\n"
    path.write_bytes(compiled)
    forget_loaded()

    load_model(path)
    path.write_bytes(compiled.replace(b"return 1", b"return 2"))

    assert loaded_sha256(path) == hashlib.sha256(compiled).hexdigest()
    load_model(path)
    assert loaded_sha256(path) is None  # two loads of different bytes name no one source
    forget_loaded()
    assert loaded_sha256(path) is None


def test_a_models_import_of_a_helper_beside_it_resolves_from_its_own_folder_and_is_forgotten_after(
    tmp_path: Path,
) -> None:
    """Review P0, FR-020: inside ``local_imports`` a model imports the helper beside it, from its own folder, with
    no bytecode written; after it the folder leaves the path and the helper is forgotten, so the next part's helper
    of the same name is its own."""
    built = []
    for value in (1, 2):
        folder = tmp_path / f"part-{value}"
        folder.mkdir()
        (folder / "helper.py").write_text(f"VALUE = {value}\n", encoding="utf-8")
        model = folder / "model.py"
        model.write_text(
            "from helper import VALUE\n\nPARAMS = {}\n\n\ndef build(params):\n    return VALUE\n"
        )
        with local_imports(folder):
            built.append(build_result(model))
        assert str(folder) not in sys.path
        assert "helper" not in sys.modules
        assert sorted(each.name for each in folder.iterdir()) == ["helper.py", "model.py"]

    assert built == [1, 2]
