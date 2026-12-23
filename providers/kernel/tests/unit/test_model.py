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
from benchhand_kernel.model import ModelError, ParameterMissing, Parameters, build_result, call, load_model

MODEL = "def build(params):\n    return {width}\n"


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
        "def build(params):\n    return __spec__.origin, __loader__.path, __file__\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    module = load_model(Path("model.py"))
    absolute = str(tmp_path.resolve() / "model.py")

    assert (module.__spec__.origin, module.__spec__.name) == (absolute, module.__name__)
    assert (module.__loader__.path, module.__file__) == (absolute, absolute)
    assert build_result(Path("model.py")) == (absolute, absolute, absolute)


def _model(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "model.py"
    path.write_text(body, encoding="utf-8")
    return path


def test_build_gets_exactly_the_parameters_given_and_no_params_default(tmp_path: Path) -> None:
    """TOML is authoritative (design-v8.7 §2 Parameters): a model's own ``PARAMS`` never sits under them."""
    path = _model(
        tmp_path, "PARAMS = {'width': 20.0, 'depth': 5.0}\n\n\ndef build(params):\n    return dict(params)\n"
    )

    assert build_result(path, {"width": 30.0}) == {"width": 30.0}


def test_a_parameter_read_but_not_given_is_parameters_missing_even_when_the_hook_catches_it(
    tmp_path: Path,
) -> None:
    caught = "def build(params):\n    try:\n        return params['text_size']\n    except KeyError:\n        return 8.0\n"

    with pytest.raises(ParameterMissing) as missing:
        build_result(_model(tmp_path, caught), {"engraving": "LMP"})

    assert (missing.value.code, missing.value.name) == ("parameters.missing", "text_size")


def test_the_parameters_no_hook_read_are_unused(tmp_path: Path) -> None:
    module = load_model(
        _model(tmp_path, "def build(params):\n    return params['width'] + params.get('depth', 0)\n")
    )
    given = {"width": 1.0, "depth": 2.0, "height": 3.0, "engraving": "LMP"}
    params = Parameters(given)

    assert call(module, "build", params) == 3.0
    assert params.unused(given) == ["engraving", "height"]


@pytest.mark.parametrize(
    "read",
    [
        "params.get('width', 10)",
        "params.get('width')",
        "params.setdefault('width', 10)",
        "params.pop('width', 10)",
    ],
)
def test_a_read_with_a_fallback_of_a_parameter_not_given_is_parameters_missing(
    tmp_path: Path, read: str
) -> None:
    """A model never supplies its own default for what TOML lacks (design-v8.7 §2 Parameters); ``in`` stays a
    question of presence."""
    path = _model(tmp_path, f"def build(params):\n    assert 'depth' not in params\n    return {read}\n")

    with pytest.raises(ParameterMissing) as missing:
        build_result(path, {"height": 3.0})
    given = build_result(path, {"width": 12.0})

    assert (missing.value.code, missing.value.name, given) == ("parameters.missing", "width", 12.0)
