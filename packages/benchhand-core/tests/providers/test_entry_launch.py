# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``uv`` provider's entry-point launch as the host credits it (``providers/environments/entry.py``, bead
bhn-3wzdq, PR #1379 review r1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.providers.environments import entry
from benchhand_core.providers.environments.entry import honours_safe_path, launched_module, module_owned

ENTRY = ("python", "-m", "benchhand_kernel")


@pytest.mark.parametrize(
    ("command", "module"),
    [
        (ENTRY, "benchhand_kernel"),
        (("python3", "-m", "benchhand_kernel"), "benchhand_kernel"),
        (("python", "-m", "benchhand_kernel", "--mode"), None),
        (("python", "-I", "-m", "benchhand_kernel"), None),
        (("python", "run_kernel.py"), None),
        (("/usr/bin/python", "-m", "benchhand_kernel"), None),
        ((), None),
    ],
)
def test_only_a_bare_python_dash_m_launch_names_a_module(
    command: tuple[str, ...], module: str | None
) -> None:
    assert launched_module(command) == module


@pytest.mark.parametrize(
    ("target", "honoured"),
    [
        (("3.11.0", "linux-x86_64"), True),
        (("3.12.7", "linux-x86_64"), True),
        (("3.10.14", "linux-x86_64"), False),
        (("unknown", "linux-x86_64"), False),
        (None, False),
    ],
)
def test_the_project_root_is_kept_off_the_import_path_only_where_python_honours_it(
    target: tuple[str, str] | None, honoured: bool
) -> None:
    """``PYTHONSAFEPATH`` needs CPython 3.11: an older interpreter ignores it and imports from the project root."""
    assert honours_safe_path(ENTRY, target) is honoured
    assert not honours_safe_path(("python", "run_kernel.py"), target)


def _installed(environment: Path, dist: str, files: dict[str, str]) -> None:
    info = environment / "lib" / "python3.12" / "site-packages" / f"{dist}-1.0.dist-info"
    info.mkdir(parents=True)
    for name, text in files.items():
        (info / name).write_text(text)


@pytest.mark.parametrize(
    ("files", "owned"),
    [
        (
            {"RECORD": "benchhand_kernel/__init__.py,sha256=x,1\nbenchhand_kernel/__main__.py,sha256=y,1\n"},
            True,
        ),
        ({"RECORD": "benchhand_kernel.py,sha256=x,1\n"}, True),
        ({"RECORD": "other_kernel/__init__.py,sha256=x,1\n", "top_level.txt": "benchhand_kernel\n"}, True),
        (
            {"RECORD": "other_kernel/__init__.py,sha256=x,1\n../../../bin/benchhand_kernel,sha256=z,1\n"},
            False,
        ),
        ({}, False),
    ],
    ids=["a package", "a module file", "top_level.txt", "another module", "no files"],
)
def test_the_distribution_named_for_the_module_must_list_it(
    tmp_path: Path, files: dict[str, str], owned: bool
) -> None:
    _installed(tmp_path, "benchhand_kernel", files)
    _installed(tmp_path, "kernel_impl", {"RECORD": "benchhand_kernel/__init__.py,sha256=x,1\n"})

    assert module_owned(tmp_path, "benchhand_kernel") is owned


def test_a_record_past_the_bound_establishes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record = "benchhand_kernel/__init__.py,sha256=x,1\n"
    _installed(tmp_path, "benchhand_kernel", {"RECORD": record})
    assert module_owned(tmp_path, "benchhand_kernel")
    monkeypatch.setattr(entry, "RECORD_MAX_BYTES", len(record) - 1)

    assert not module_owned(tmp_path, "benchhand_kernel")
