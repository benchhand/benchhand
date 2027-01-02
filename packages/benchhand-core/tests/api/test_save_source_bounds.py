# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A named save bounds the glob matches together (bead bhn-f0ap2), through the shipped registry and chain on the lamp.

``lib/**``, ``assets/**``, ``explorations/**`` and ``[source] extra`` each keep a cap on one file; together they are
bounded too, in files and in bytes. A save past either is ``save.source_too_large`` with the fix, before any of them
is read, and nothing is saved. A match is read only while it keeps the stamp its size was counted by, so one that
grows after the count is counted again. The tests shrink both bounds to a few files and bytes, and record each body
the save reads."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project import capture, source_read
from benchhand_core.project.ulid import new_ulid
from project.save_support import saved, world

from api.test_build_tools import Server, make_server

CODE = "save.source_too_large"
MOST_BYTES = 8
MOST_FILES = 3


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    lamp = world(tmp_path, lamp=True)
    found = make_server(tmp_path, lamp, saved(lamp.save("the lamp")).version)
    monkeypatch.setattr(capture, "GLOB_SOURCE_CAP_BYTES", MOST_BYTES)
    monkeypatch.setattr(capture, "GLOB_SOURCE_MAX_FILES", MOST_FILES)
    try:
        yield found
    finally:
        found.close()


@pytest.fixture
def bodies(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The path of each file body a read takes, in order."""
    read: list[str] = []
    bounded = source_read._bounded

    def recorded(fd: int, path: str, cap: int) -> bytes:
        read.append(path)
        return bounded(fd, path, cap)

    monkeypatch.setattr(source_read, "_bounded", recorded)
    return read


def _save(server: Server) -> dict[str, Any]:
    return server.call("version.save", {"op_id": new_ulid(), "message": "assets"})


def _versions(server: Server) -> list[str]:
    answer = server.call("version.list", {})
    assert answer["status"] == "ok", answer
    return [each["version"] for each in answer["payload"]["versions"]]


def _refused(answer: dict[str, Any]) -> dict[str, Any]:
    assert answer["status"] == "error", answer
    [finding] = [each for each in answer["findings"] if each["code"] == CODE]
    assert "narrow [source] extra" in finding["action"]
    return finding


def _assets(server: Server) -> Path:
    folder = server.folder / "assets" / "bulk"
    folder.mkdir(parents=True)
    return folder


def test_a_save_at_the_bytes_of_the_glob_matches_saves_and_one_past_is_refused_before_it_reads_any(
    server: Server, bodies: list[str]
) -> None:
    """bhn-f0ap2: two matches of four bytes are at the bound, and save; one byte more refuses the save before the
    body of any match is read, names the bound and the fix, and saves nothing."""
    assets = _assets(server)
    (assets / "a.bin").write_bytes(b"aaaa")
    (assets / "b.bin").write_bytes(b"bbbb")
    assert _save(server)["status"] == "ok"
    before = _versions(server)
    (assets / "b.bin").write_bytes(b"bbbbb")
    bodies.clear()

    finding = _refused(_save(server))

    assert f"{MOST_BYTES:,} bytes" in finding["message"]
    assert [path for path in bodies if path.startswith("assets/")] == []
    assert _versions(server) == before


@pytest.mark.parametrize("export", ["a.bin", "b.bin"], ids=["read-first", "read-last"])
def test_a_match_that_grows_after_the_count_is_counted_again_and_its_new_body_never_read(
    export: str, server: Server, bodies: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """GPT r1 on PR #1840: a CAD export that finishes growing after the save counted it isn't read at its new size
    on the old count. Its stamp moved, so the attempt starts again, counts nine bytes and refuses, and no version
    is saved. Grown, the match read first still fits the bytes left, so only its stamp stops its read; the one read
    last doesn't, so the bytes read stop it too."""
    assets = _assets(server)
    (assets / "a.bin").write_bytes(b"aaaa")
    (assets / "b.bin").write_bytes(b"bbbb")
    before = _versions(server)
    counted = capture._Capture._bound_globbed
    grown: list[int] = []

    def then_grow(run: Any, globbed: Any) -> Any:
        stamps = counted(run, globbed)
        if not grown:
            with (assets / export).open("ab") as file:
                file.write(b"x")
                os.fsync(file.fileno())
            grown.append(len(bodies))
        return stamps

    monkeypatch.setattr(capture._Capture, "_bound_globbed", then_grow)

    _refused(_save(server))

    assert grown, "the save never counted the matches"
    assert f"assets/bulk/{export}" not in bodies[grown[0] :]
    assert _versions(server) == before


def test_a_save_at_the_files_of_the_glob_matches_saves_and_one_more_is_refused(server: Server) -> None:
    """bhn-f0ap2: a folder of assets at the bound saves; one file more is refused."""
    assets = _assets(server)
    for index in range(MOST_FILES):
        (assets / f"{index}.txt").write_bytes(b"")
    assert _save(server)["status"] == "ok"
    (assets / "one-more.txt").write_bytes(b"")

    finding = _refused(_save(server))

    assert f"more than {MOST_FILES:,} files" in finding["message"]


def test_the_walk_stops_at_the_files_of_the_glob_matches_before_it_lists_the_rest(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GPT r1 on PR #1840: a huge exported tree is never listed whole. Two folders each past the bound: the walk
    refuses inside the first it enters and never opens the second."""
    assets = _assets(server)
    for folder in ("first", "second"):
        (assets / folder).mkdir()
        for index in range(MOST_FILES + 1):
            (assets / folder / f"{index}.txt").write_bytes(b"")
    opened: list[str] = []
    open_folder = capture._open_folder

    def recorded(parent: int, name: str, path: str) -> int:
        opened.append(path)
        return open_folder(parent, name, path)

    monkeypatch.setattr(capture, "_open_folder", recorded)

    _refused(_save(server))

    entered = {path for path in opened if path in ("assets/bulk/first", "assets/bulk/second")}
    assert len(entered) == 1, opened


def test_a_draft_takes_the_glob_matches_past_the_bound(server: Server) -> None:
    """GPT r1 on PR #1840: the bound is a named save's. A draft, as an autosave takes it, captures every match past
    it, so an excess never stops the autosave that keeps the user's work."""
    from benchhand_core.project.drafts import Drafted, take_draft  # noqa: PLC0415 - the draft path alone
    from benchhand_core.project.open import Opened, open_project  # noqa: PLC0415

    assets = _assets(server)
    for index in range(MOST_FILES + 1):
        (assets / f"{index}.bin").write_bytes(b"xxxx")
    opened = open_project(server.folder)
    assert isinstance(opened, Opened), opened

    drafted = take_draft(opened)

    assert isinstance(drafted, Drafted), drafted
    assert drafted.captured is not None
    held = {
        path for path, file in drafted.captured.files.items() if file is not None and "assets/bulk/" in path
    }
    assert len(held) == MOST_FILES + 1, sorted(held)
