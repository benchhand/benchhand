# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's code digest (spec 010 FR-029, research R14).

The reference oracle ``reference/skills/cad-record/tests/test_store.py:90`` (digests name explicit files)
becomes "the digest covers the listed roots only". The once-per-process count and the ``initialize`` reply are
in ``test_runtime.py``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from benchhand_provider.digest import code_digest


def _tree(root: Path, files: dict[str, bytes]) -> Path:
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def test_a_fixed_tree_and_env_key_give_the_known_digest(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"b.txt": b"beta", "a/x.txt": b"alpha"})
    digest = code_digest([root], "env-1")
    assert digest == "274914c07f8b2c38df5cab6521d27656f69fb27eef5ac4d09e8ca170f058515c"


def test_the_digest_does_not_depend_on_where_the_root_is(tmp_path: Path) -> None:
    files = {"b.txt": b"beta", "a/x.txt": b"alpha"}
    first, second = _tree(tmp_path / "one", files), _tree(tmp_path / "deeper" / "two", files)
    assert code_digest([first], "env-1") == code_digest([second], "env-1")


def test_a_relative_path_in_two_roots_lists_both_files_in_root_order(tmp_path: Path) -> None:
    first = _tree(tmp_path / "first", {"shared.py": b"one"})
    second = _tree(tmp_path / "second", {"shared.py": b"two"})
    assert (
        code_digest([first, second], "k")
        == "2dca9d599cd9063f370e3c77245ecac1e2b71b986e9063d3f0b198005ed4a387"
    )
    assert (
        code_digest([second, first], "k")
        == "b343def899e317be8a3d9937aed18e84a9556c239549555113e08d90e1b521ea"
    )


def test_a_root_named_twice_counts_once(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x"})
    assert code_digest([root, root], "k") == code_digest([root], "k")


def test_a_file_added_outside_the_code_roots_leaves_the_digest_unchanged(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x"})
    before = code_digest([root], "k")
    _tree(tmp_path, {"sibling.py": b"y"})
    _tree(tmp_path / "other", {"b.py": b"z"})
    assert code_digest([root], "k") == before


def test_a_file_added_inside_a_code_root_changes_the_digest(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x"})
    before = code_digest([root], "k")
    _tree(root, {"sub/b.py": b"y"})
    assert code_digest([root], "k") != before


def test_a_changed_byte_inside_a_code_root_changes_the_digest(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x = 1"})
    before = code_digest([root], "k")
    (root / "a.py").write_bytes(b"x = 2")
    assert code_digest([root], "k") != before


def test_a_changed_environment_key_changes_the_digest(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x"})
    assert code_digest([root], "env-1") != code_digest([root], "env-2")


def test_pycache_folders_and_pyc_files_are_left_out(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x", "pkg/b.py": b"y"})
    before = code_digest([root], "k")
    _tree(root, {"__pycache__/a.cpython-311.pyc": b"1", "pkg/__pycache__/b.cpython-311.pyc": b"2"})
    _tree(root, {"stray.pyc": b"3", "pkg/other.pyc": b"4"})
    assert code_digest([root], "k") == before


def test_a_symbolic_link_is_not_a_regular_file_and_is_left_out(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x"})
    before = code_digest([root], "k")
    target = _tree(tmp_path / "elsewhere", {"t.py": b"t"})
    (root / "link.py").symlink_to(target / "t.py")
    (root / "linked").symlink_to(target, target_is_directory=True)
    assert code_digest([root], "k") == before


def test_the_default_roots_of_a_module_run_with_dash_m_are_its_top_level_package(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "top/__init__.py": b"",
            "top/sub/__init__.py": b"",
            "top/sub/entry.py": b"""
from benchhand_provider.digest import default_code_roots
print(*default_code_roots(), sep="\\n")
""",
        },
    )
    result = subprocess.run(
        [sys.executable, "-m", "top.sub.entry"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert result.stdout.splitlines() == [str(tmp_path / "top")]
