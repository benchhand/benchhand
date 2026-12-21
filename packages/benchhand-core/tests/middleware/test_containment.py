# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``open_contained`` opens a reported file only inside an allowed root and only when it is a regular file
(spec 011, FR-065; ADR-0026): the project, ``user-config``, ``package`` and ``provider`` roots, a path that
climbs out of them refused, and a FIFO or a folder refused without blocking."""

from __future__ import annotations

import dataclasses
import errno
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.middleware import containment
from benchhand_core.middleware.containment import (
    InputOutsideRoots,
    NamedRoot,
    check_contained,
    contained_name,
    open_contained,
)
from benchhand_core.middleware.findings import PROVENANCE_INPUT_OUTSIDE_ROOTS
from benchhand_core.middleware.step import CallContext, Surface


@pytest.fixture
def roots(tmp_path: Path) -> dict[str, Path]:
    folders = {name: tmp_path / name for name in ("project", "user", "package", "provider", "elsewhere")}
    for folder in folders.values():
        folder.mkdir()
    return folders


@pytest.fixture
def context(roots: dict[str, Path]) -> CallContext:
    return CallContext(
        project_root=roots["project"],
        session_id="session",
        call_id="call-1",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=roots["user"],
        package_roots=(roots["package"],),
        provider_roots=(roots["provider"],),
    )


def opened(given: str | Path, context: CallContext) -> tuple[NamedRoot | None, str, bytes]:
    contained = open_contained(given, context)
    with contained.handle as handle:
        return contained.root, contained.path, handle.read()


def test_a_relative_path_is_taken_from_the_project_folder(
    roots: dict[str, Path], context: CallContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    (roots["project"] / "design").mkdir()
    (roots["project"] / "design" / "a.md").write_bytes(b"a")
    monkeypatch.chdir(roots["elsewhere"])

    assert opened("design/a.md", context) == (None, "design/a.md", b"a")


@pytest.mark.parametrize(
    ("name", "root"),
    [("user", NamedRoot.user_config), ("package", NamedRoot.package), ("provider", NamedRoot.provider)],
)
def test_an_absolute_path_under_a_named_root_is_named_by_that_root(
    roots: dict[str, Path], context: CallContext, name: str, root: NamedRoot
) -> None:
    (roots[name] / "sub").mkdir()
    (roots[name] / "sub" / "b.toml").write_bytes(b"b")
    # a provider folder is a provider's package, so its files are named from the package's name on
    path = "provider/sub/b.toml" if root is NamedRoot.provider else "sub/b.toml"

    assert opened(roots[name] / "sub" / "b.toml", context) == (root, path, b"b")
    check_contained(root, path, context)


def provider_packages(tmp_path: Path, *packages: str) -> CallContext:
    """A context whose ``provider`` folders are ``packages``, each ``<site-packages>/<package>`` with a ``m.toml``
    that holds its own text, and whose project is empty."""
    folders = []
    for package in packages:
        folder = tmp_path / package
        folder.mkdir(parents=True)
        (folder / "m.toml").write_text(package)
        folders.append(folder)
    (tmp_path / "project").mkdir()
    return CallContext(
        project_root=tmp_path / "project",
        session_id="session",
        call_id="call-1",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        provider_roots=tuple(folders),
    )


def test_one_relative_path_in_two_provider_packages_gives_two_inputs_and_each_name_finds_its_own_file(
    tmp_path: Path,
) -> None:
    # bead bhn-92fxb: the provider package folders of purelib and platlib each hold m.toml
    both = provider_packages(tmp_path, "purelib/acme", "platlib/plat")

    assert opened(tmp_path / "purelib/acme/m.toml", both) == (
        NamedRoot.provider,
        "acme/m.toml",
        b"purelib/acme",
    )
    assert opened(tmp_path / "platlib/plat/m.toml", both) == (
        NamedRoot.provider,
        "plat/m.toml",
        b"platlib/plat",
    )
    check_contained(NamedRoot.provider, "acme/m.toml", both)
    check_contained(NamedRoot.provider, "plat/m.toml", both)
    (tmp_path / "platlib/plat/m.toml").unlink()
    # the name finds platlib's file or none: never purelib's file of the same relative path
    with pytest.raises(FileNotFoundError):
        check_contained(NamedRoot.provider, "plat/m.toml", both)


def test_a_name_two_provider_packages_hold_a_file_for_is_refused_both_to_open_and_to_look_up(
    tmp_path: Path,
) -> None:
    both = provider_packages(tmp_path, "purelib/acme", "platlib/acme")

    for site in ("purelib", "platlib"):
        with pytest.raises(InputOutsideRoots) as refused:
            open_contained(tmp_path / site / "acme" / "m.toml", both)
        assert refused.value.finding.code == PROVENANCE_INPUT_OUTSIDE_ROOTS
    with pytest.raises(InputOutsideRoots):
        check_contained(NamedRoot.provider, "acme/m.toml", both)


def test_a_name_two_package_folders_hold_a_file_for_is_refused_and_one_only_one_holds_is_found(
    tmp_path: Path,
) -> None:
    first, second = tmp_path / "benchhand", tmp_path / "builtin"
    for folder in (first, second):
        folder.mkdir()
        (folder / "same.toml").write_text(folder.name)
    (second / "own.toml").write_text("own")
    both = CallContext(
        project_root=None,
        session_id="session",
        call_id="call-1",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        package_roots=(first, second),
    )

    with pytest.raises(InputOutsideRoots):
        check_contained(NamedRoot.package, "same.toml", both)
    with pytest.raises(InputOutsideRoots):
        open_contained(first / "same.toml", both)
    assert opened(second / "own.toml", both) == (NamedRoot.package, "own.toml", b"own")
    check_contained(NamedRoot.package, "own.toml", both)


def test_a_provider_name_that_no_provider_package_holds_is_refused(tmp_path: Path) -> None:
    context = provider_packages(tmp_path, "purelib/acme")
    (tmp_path / "purelib" / "other").mkdir()
    (tmp_path / "purelib" / "other" / "m.toml").write_text("other")

    for name in ("other/m.toml", "m.toml", "acme/../other/m.toml"):
        with pytest.raises(InputOutsideRoots):
            check_contained(NamedRoot.provider, name, context)
    with pytest.raises(InputOutsideRoots):
        open_contained(tmp_path / "purelib" / "other" / "m.toml", context)


def test_where_roots_nest_the_project_names_the_file(roots: dict[str, Path], context: CallContext) -> None:
    nested = roots["project"] / "config"
    nested.mkdir()
    (nested / "c.toml").write_bytes(b"c")
    within = CallContext(**{**vars(context), "user_config_root": nested})

    assert opened(nested / "c.toml", within) == (None, "config/c.toml", b"c")


def test_a_link_that_resolves_inside_its_root_is_followed(
    roots: dict[str, Path], context: CallContext
) -> None:
    (roots["user"] / "real.toml").write_bytes(b"real")
    (roots["user"] / "link.toml").symlink_to("real.toml")

    assert opened(roots["user"] / "link.toml", context) == (NamedRoot.user_config, "real.toml", b"real")


@pytest.mark.parametrize("how", ["climbing", "absolute", "link"])
def test_a_path_that_leaves_every_root_is_refused(
    roots: dict[str, Path], context: CallContext, how: str
) -> None:
    (roots["elsewhere"] / "secret.txt").write_bytes(b"secret")
    given = {
        "climbing": "../elsewhere/secret.txt",
        "absolute": str(roots["elsewhere"] / "secret.txt"),
        "link": "out.txt",
    }[how]
    (roots["project"] / "out.txt").symlink_to(roots["elsewhere"] / "secret.txt")

    with pytest.raises(InputOutsideRoots) as refused:
        open_contained(given, context)

    assert refused.value.finding.code == PROVENANCE_INPUT_OUTSIDE_ROOTS
    assert str(roots["elsewhere"]) not in refused.value.finding.message


def test_a_relative_path_with_no_project_is_refused(roots: dict[str, Path], context: CallContext) -> None:
    without = CallContext(**{**vars(context), "project_root": None})

    with pytest.raises(InputOutsideRoots):
        open_contained("design/a.md", without)


FIFO_OPEN = """
import sys
from pathlib import Path
from benchhand_core.middleware.containment import InputOutsideRoots, open_contained
from benchhand_core.middleware.step import CallContext, Surface

context = CallContext(
    project_root=Path(sys.argv[1]), session_id="s", call_id="c", benchhand_version="0", surface=Surface.cli
)
try:
    open_contained("pipe", context)
except InputOutsideRoots as refused:
    print(refused.finding.code)
"""


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_fifo_with_no_writer_is_refused_without_blocking(roots: dict[str, Path]) -> None:
    os.mkfifo(roots["project"] / "pipe")

    # A blocking open waits for a writer forever; the timeout fails the test instead of hanging it.
    done = subprocess.run(
        [sys.executable, "-c", FIFO_OPEN, str(roots["project"])],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )

    assert done.stdout.strip() == PROVENANCE_INPUT_OUTSIDE_ROOTS


def test_the_handle_reads_the_file_it_opened_after_an_ordinary_replacement(
    roots: dict[str, Path], context: CallContext
) -> None:
    part = roots["project"] / "part.yaml"
    part.write_bytes(b"opened")

    contained = open_contained("part.yaml", context)
    with contained.handle as handle:
        replacement = roots["project"] / "replacement"
        replacement.write_bytes(b"replaced")
        replacement.replace(part)
        assert handle.read() == b"opened"


def test_a_relative_path_through_a_link_into_another_root_is_named_by_that_root(
    roots: dict[str, Path], context: CallContext
) -> None:
    (roots["user"] / "settings.toml").write_bytes(b"user")
    (roots["project"] / "config").symlink_to(roots["user"])

    assert opened("config/settings.toml", context) == (NamedRoot.user_config, "settings.toml", b"user")


def _is_closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError as error:
        return error.errno == errno.EBADF
    return False


def test_a_failed_file_object_before_it_takes_the_descriptor_closes_it(
    roots: dict[str, Path], context: CallContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    (roots["project"] / "a.md").write_bytes(b"a")
    offered: list[int] = []

    def refuse(fd: int, *arguments: Any, **keywords: Any) -> Any:
        offered.append(fd)
        raise OSError(errno.ENOMEM, "no file object")

    monkeypatch.setattr(containment, "FileIO", refuse)
    with pytest.raises(OSError, match="no file object"):
        open_contained("a.md", context)

    assert len(offered) == 1
    assert _is_closed(offered[0])


def test_a_failure_after_the_file_object_owns_the_descriptor_closes_it_once(
    roots: dict[str, Path], context: CallContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    (roots["project"] / "a.md").write_bytes(b"a")
    real_close = os.close
    closed: list[int] = []
    owned: list[int] = []
    raws: list[Any] = []

    def refuse_buffer(raw: Any) -> Any:
        owned.append(raw.fileno())
        raws.append(raw)
        raise OSError(errno.ENOMEM, "no buffer")

    def spy_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(containment, "BufferedReader", refuse_buffer)
    monkeypatch.setattr(os, "close", spy_close)
    with pytest.raises(OSError, match="no buffer"):
        open_contained("a.md", context)

    assert len(owned) == 1
    assert raws[0].closed
    assert _is_closed(owned[0])
    assert owned[0] not in closed, "closed a descriptor its file object owns"


def test_a_folder_is_refused(roots: dict[str, Path], context: CallContext) -> None:
    (roots["project"] / "design").mkdir()

    with pytest.raises(InputOutsideRoots):
        open_contained("design", context)


def test_a_missing_file_inside_a_root_is_not_found(context: CallContext) -> None:
    with pytest.raises(FileNotFoundError):
        open_contained("gone.md", context)


def test_check_contained_requires_the_exact_path_its_root_names(
    roots: dict[str, Path], context: CallContext
) -> None:
    (roots["user"] / "real.toml").write_bytes(b"real")
    (roots["user"] / "link.toml").symlink_to("real.toml")

    check_contained(NamedRoot.user_config, "real.toml", context)
    with pytest.raises(InputOutsideRoots):
        check_contained(NamedRoot.user_config, "link.toml", context)


def test_a_package_folder_moved_away_and_left_as_a_link_is_refused_by_the_name_lookup_as_by_the_open(
    roots: dict[str, Path], context: CallContext
) -> None:
    verified = roots["package"].resolve()
    context = dataclasses.replace(context, package_roots=(verified,))
    moved_to = roots["elsewhere"] / "package"
    verified.rename(moved_to)
    verified.symlink_to(moved_to)
    (moved_to / "table.yaml").write_text("rows: []\n")

    with pytest.raises(InputOutsideRoots):
        open_contained(verified / "table.yaml", context)
    with pytest.raises(InputOutsideRoots) as refused:
        contained_name(verified / "table.yaml", context)
    assert "no longer resolves" in refused.value.finding.message
