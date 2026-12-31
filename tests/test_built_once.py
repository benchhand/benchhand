# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shared build of the root tests (``built_once_support``, ``celcheck_support``): it is made once for one state
of its inputs, and an input that changed is never answered with the build of the old one."""

from __future__ import annotations

import shutil
import stat
import subprocess
from pathlib import Path

import celcheck_support
import pytest
from built_once_support import built_once, inputs_digest

NEEDS_GO = pytest.mark.skipif(shutil.which("go") is None, reason="needs go (mise install)")
GO_MODULE = "module fixture\n\ngo 1.21\n"
GO_MAIN = 'package main\n\nimport "fmt"\n\nfunc main() { fmt.Print("%s") }\n'


def test_the_digest_of_the_inputs_changes_with_an_edit_a_rename_and_a_new_file(tmp_path: Path) -> None:
    first = tmp_path / "a.go"
    first.write_text("one")
    digests = [inputs_digest(tmp_path, [first])]
    first.write_text("two")
    digests.append(inputs_digest(tmp_path, [first]))
    renamed = first.rename(tmp_path / "b.go")
    digests.append(inputs_digest(tmp_path, [renamed]))
    (tmp_path / "c.go").write_text("more")
    digests.append(inputs_digest(tmp_path, [renamed, tmp_path / "c.go"]))

    assert len(set(digests)) == len(digests)
    assert inputs_digest(tmp_path, [renamed, tmp_path / "c.go"]) == digests[-1]


def test_a_build_is_made_once_published_whole_and_read_only(tmp_path_factory: pytest.TempPathFactory) -> None:
    made: list[Path] = []

    def build(folder: Path) -> None:
        made.append(folder)
        folder.mkdir()
        (folder / "tool").write_text("built")

    first = built_once(tmp_path_factory, "once-whole", build)
    again = built_once(tmp_path_factory, "once-whole", build)

    assert (
        first == again and len(made) == 1 and made[0] != first
    )  # built in a folder of its own, then renamed
    assert (first / "tool").read_text() == "built"
    assert not [path for path in (first, first / "tool") if path.stat().st_mode & stat.S_IWUSR]
    assert not made[0].exists()


def test_a_build_that_raised_leaves_nothing_the_next_asker_takes(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    attempts: list[Path] = []

    def broken(folder: Path) -> None:
        attempts.append(folder)
        folder.mkdir()
        (folder / "partial").write_text("half")
        raise RuntimeError("the build failed")

    with pytest.raises(RuntimeError):
        built_once(tmp_path_factory, "once-broken", broken)

    def whole(folder: Path) -> None:
        attempts.append(folder)
        folder.mkdir()
        (folder / "tool").write_text("built")

    taken = built_once(tmp_path_factory, "once-broken", whole)

    assert [each.name for each in taken.iterdir()] == ["tool"]
    assert len(attempts) == 2 and attempts[0] != attempts[1] and not attempts[0].exists()


@NEEDS_GO
def test_a_go_source_edited_after_the_first_build_is_built_again_for_the_next_asker(
    tmp_path_factory: pytest.TempPathFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second module to ask for the compile tool, after a ``*.go`` file changed, runs the changed binary."""
    source = tmp_path / "celcheck"
    source.mkdir()
    (source / "go.mod").write_text(GO_MODULE)
    (source / "go.sum").write_text("")
    (source / "main.go").write_text(GO_MAIN % "old")
    monkeypatch.setattr(celcheck_support, "CELCHECK_SOURCE", source)
    monkeypatch.setattr(celcheck_support, "EMBEDDED", source / "embedded")

    def ran(binary: Path) -> str:
        return subprocess.run([str(binary)], capture_output=True, text=True, check=True).stdout

    first = celcheck_support.shared_celcheck(tmp_path_factory)
    assert ran(first) == "old"
    assert celcheck_support.shared_celcheck(tmp_path_factory) == first  # unchanged inputs: the same build

    (source / "main.go").write_text(GO_MAIN % "new")
    second = celcheck_support.shared_celcheck(tmp_path_factory)

    assert second != first
    assert ran(second) == "new"
    assert ran(first) == "old"
