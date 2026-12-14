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
import zipfile
from pathlib import Path

import pytest
from benchhand_provider.digest import CodeDigestError, code_digest


def _tree(root: Path, files: dict[str, bytes]) -> Path:
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def test_a_fixed_tree_and_env_key_give_the_known_digest(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"b.txt": b"beta", "a/x.txt": b"alpha"})
    digest = code_digest([root], "env-1")
    assert digest == "faa47758763b7bedf9920d53c01d65a10eee821fec2e10777afbf4b6f94fdce0"


def test_the_digest_does_not_depend_on_where_the_root_is(tmp_path: Path) -> None:
    files = {"b.txt": b"beta", "a/x.txt": b"alpha"}
    first, second = _tree(tmp_path / "one", files), _tree(tmp_path / "deeper" / "two", files)
    assert code_digest([first], "env-1") == code_digest([second], "env-1")


def test_a_relative_path_in_two_roots_lists_both_files_in_root_order(tmp_path: Path) -> None:
    first = _tree(tmp_path / "first", {"shared.py": b"one"})
    second = _tree(tmp_path / "second", {"shared.py": b"two"})
    assert (
        code_digest([first, second], "k")
        == "3a03fc4cf926a9bdbd08a76695c3e4286741c6f0a242af89f64cded735b9878e"
    )
    assert (
        code_digest([second, first], "k")
        == "42640fb61281bd3871117b84bc5b8077663caab17a54aa480ad5811198970ba3"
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


def test_a_file_moved_from_one_root_to_another_changes_the_digest(tmp_path: Path) -> None:
    held = _tree(tmp_path / "held", {"helper.py": b"H"})
    empty = _tree(tmp_path / "empty", {})
    empty.mkdir(exist_ok=True)
    assert (
        code_digest([held, empty], "k") == "7757908302827ef781fb447d23219cb3be235d78ff7334274d556d6717cfa695"
    )
    assert (
        code_digest([empty, held], "k") == "309de46995237bc9d162c2723cfe3710f4102a7d51c126aea5d7803b1d9a25e6"
    )


def test_pycache_folders_and_the_files_in_them_are_left_out(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x", "pkg/b.py": b"y"})
    before = code_digest([root], "k")
    _tree(root, {"__pycache__/a.cpython-311.pyc": b"1", "pkg/__pycache__/b.cpython-311.pyc": b"2"})
    assert code_digest([root], "k") == before


@pytest.mark.parametrize("name", ["helper.pyc", "pkg/helper.pyc"])
def test_a_sourceless_pyc_outside_pycache_has_no_digest(tmp_path: Path, name: str) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x", "pkg/__init__.py": b""})
    _tree(root, {name: b"compiled"})
    with pytest.raises(CodeDigestError, match="sourceless"):
        code_digest([root], "k")


def test_a_link_to_a_file_in_the_root_counts_by_its_path_and_its_targets_bytes(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"impl_a.py": b"impl_a", "impl_b.py": b"impl_b"})
    (root / "helper.py").symlink_to("impl_a.py")
    assert code_digest([root], "k") == "8c35fe2db05ddd144755bcba2deb9328a8f1a04b02ad30dea4d65d2cebf53a2b"
    (root / "helper.py").unlink()
    (root / "helper.py").symlink_to("impl_b.py")
    assert code_digest([root], "k") == "d239db1dea14deea69bc0cc359f3733827127811ca8a34abd50dc3acf76f6a9f"


def test_a_link_leading_outside_the_root_has_no_digest(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x"})
    target = _tree(tmp_path / "elsewhere", {"t.py": b"t"})
    (root / "link.py").symlink_to(target / "t.py")
    with pytest.raises(CodeDigestError, match="link"):
        code_digest([root], "k")


def test_a_dangling_link_has_no_digest(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x"})
    (root / "link.py").symlink_to("gone.py")
    with pytest.raises(CodeDigestError, match="link"):
        code_digest([root], "k")


def test_a_link_to_a_folder_has_no_digest(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {"a.py": b"x", "real/b.py": b"y"})
    (root / "linked").symlink_to("real", target_is_directory=True)
    with pytest.raises(CodeDigestError, match="folder"):
        code_digest([root], "k")


def test_a_missing_root_has_no_digest(tmp_path: Path) -> None:
    with pytest.raises(CodeDigestError, match="scan"):
        code_digest([tmp_path / "missing"], "k")


def test_a_root_inside_a_zip_archive_has_no_digest(tmp_path: Path) -> None:
    archive = tmp_path / "provider.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("pkg/__init__.py", "")
    with pytest.raises(CodeDigestError, match="scan"):
        code_digest([archive / "pkg"], "k")


def test_an_environment_key_with_nul_is_refused(tmp_path: Path) -> None:
    root = _tree(tmp_path / "code", {})
    root.mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="NUL"):
        code_digest([root], "a\0b")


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


def test_a_root_that_is_a_link_loop_has_no_digest(tmp_path: Path) -> None:
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    with pytest.raises(CodeDigestError):
        code_digest([loop], "k")


def test_a_folder_that_cannot_be_searched_has_no_digest(tmp_path: Path) -> None:
    root = tmp_path / "root"
    hidden = root / "hidden"
    hidden.mkdir(parents=True)
    (hidden / "mod.py").write_text("x = 1\n", encoding="utf-8")
    hidden.chmod(0o444)
    try:
        with pytest.raises(CodeDigestError):
            code_digest([root], "k")
    finally:
        hidden.chmod(0o755)
