# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The file route gives a blob in bounded chunks, never whole, and only the blob the version's tree names (bead
bhn-eqnlo; ADR-0026 bounded I/O).

Every case is a public GET to the real host. The bound is asserted where the route reads git's pipe; a failed or
substituted read is asserted on what the client gets: a body that breaks before its last byte is never a whole one."""

from __future__ import annotations

import http.client
import os
import shutil
import stat
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from benchhand_core.preview import api_files
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from project.save_support import World, saved, world

pytestmark = pytest.mark.enable_socket

CHUNK = 4096
SIZE = CHUNK * 5 + 123
MODEL = "parts/P-0001/model.py"
"""A small file the save commits, as the bracket project writes it."""
BIG = "".join(f"line {index:06d}\n" for index in range(SIZE // 12 + 1)).encode()[:SIZE]


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[World, int]]:
    project = world(tmp_path_factory.mktemp("stream"))
    (project.folder / "spec.md").write_bytes(BIG)
    project.git("add", "-A")
    saved(project.save("a big file", version="0.1.0"))
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    try:
        yield project, int(host.url.rsplit(":", 1)[1].rstrip("/"))
    finally:
        host.stop()
        thread.join(10)


def _get(port: int, path: str, method: str = "GET") -> tuple[int, bytes, dict[str, str]]:
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=30)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        return response.status, response.read(), {k.lower(): v for k, v in response.getheaders()}
    finally:
        connection.close()


class _Counting:
    """A child's stdout that records the size of every read that gives bytes."""

    def __init__(self, inner: object, sizes: list[int]) -> None:
        self._inner = inner
        self._sizes = sizes

    def read(self, count: int) -> bytes:
        data = self._inner.read(count)  # type: ignore[attr-defined]
        if data:
            self._sizes.append(len(data))
        return data  # type: ignore[no-any-return]

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


@pytest.fixture
def pipe(monkeypatch: pytest.MonkeyPatch) -> tuple[list[int], list[list[str]]]:
    """The sizes of the reads of git's pipe and the commands the route started, for the test's GETs."""
    sizes: list[int] = []
    spawned: list[list[str]] = []

    class Spied(subprocess.Popen):  # type: ignore[type-arg]
        def __init__(self, command: list[str], **kwargs: object) -> None:
            spawned.append(command)
            super().__init__(command, **kwargs)  # type: ignore[call-overload]
            self.stdout = _Counting(self.stdout, sizes)  # type: ignore[assignment]

    spied = SimpleNamespace(Popen=Spied, DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE)
    monkeypatch.setattr(api_files, "subprocess", spied)
    return sizes, spawned


def test_a_file_larger_than_a_chunk_is_exact_and_read_from_git_in_bounded_reads(
    project: tuple[World, int], pipe: tuple[list[int], list[list[str]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_files, "CHUNK_BYTES", CHUNK)

    status, body, headers = _get(project[1], "/api/files/0.1.0/spec.md")

    sizes = pipe[0]
    assert status == 200, body[:400]
    assert body == BIG
    assert headers["content-length"] == str(SIZE)
    assert max(sizes) <= CHUNK
    assert len(sizes) >= SIZE // CHUNK + 1
    assert sum(sizes) == SIZE


def test_a_head_request_gives_the_length_and_starts_no_git(
    project: tuple[World, int], pipe: tuple[list[int], list[list[str]]]
) -> None:
    status, body, headers = _get(project[1], "/api/files/0.1.0/spec.md", "HEAD")

    assert (status, body, headers["content-length"]) == (200, b"", str(SIZE))
    assert pipe[1] == []


def test_a_replacement_ref_does_not_change_the_bytes_given(project: tuple[World, int]) -> None:
    world, port = project
    saved_bytes = (world.folder / MODEL).read_bytes()
    original = world.git("hash-object", str(world.folder / MODEL)).strip()
    twin = world.root / "same-length"
    twin.write_bytes(bytes(reversed(saved_bytes)))
    assert twin.read_bytes() != saved_bytes
    twin_id = world.git("hash-object", "-w", str(twin)).strip()
    twin.unlink()
    world.git("replace", original, twin_id)
    try:
        status, body, headers = _get(port, f"/api/files/0.1.0/{MODEL}")
    finally:
        world.git("replace", "-d", original)

    assert status == 200, body[:400]
    assert body == saved_bytes
    assert headers["content-length"] == str(len(saved_bytes))


def _fake_git(directory: Path, monkeypatch: pytest.MonkeyPatch, *, keep: int, status: int) -> None:
    """Put a ``git`` first on PATH that runs the real one but cuts its ``cat-file`` output to ``keep`` bytes and
    ends with ``status``."""
    real = shutil.which("git")
    assert real is not None
    script = directory / "git"
    script.write_text(
        '#!/bin/sh\ncase " $* " in\n *" cat-file "*) "$REAL_GIT" "$@" | head -c "$FAKE_KEEP"; exit "$FAKE_STATUS" ;;\n'
        'esac\nexec "$REAL_GIT" "$@"\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("REAL_GIT", real)
    monkeypatch.setenv("FAKE_KEEP", str(keep))
    monkeypatch.setenv("FAKE_STATUS", str(status))
    monkeypatch.setenv("PATH", f"{directory}:{os.environ['PATH']}")


@pytest.mark.parametrize(
    ("keep", "status"),
    [(SIZE - 10, 0), (SIZE, 3), (SIZE - 1, 3)],
    ids=["short with exit 0", "exact length with a failing exit", "short with a failing exit"],
)
def test_a_git_that_gives_the_wrong_count_or_fails_never_completes_the_body(
    project: tuple[World, int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keep: int, status: int
) -> None:
    _fake_git(tmp_path, monkeypatch, keep=keep, status=status)

    with pytest.raises((http.client.IncompleteRead, ConnectionError)):
        _get(project[1], "/api/files/0.1.0/spec.md")


def test_a_blob_the_repository_cannot_give_is_refused_before_any_body(project: tuple[World, int]) -> None:
    world, port = project
    oid = world.git("hash-object", str(world.folder / MODEL)).strip()
    loose = world.root / ".git" / "objects" / oid[:2] / oid[2:]
    assert loose.is_file(), "the saved blob is a loose object"
    data = loose.read_bytes()
    loose.unlink()
    try:
        status, body, headers = _get(port, f"/api/files/0.1.0/{MODEL}")
    finally:
        loose.write_bytes(data)
        loose.chmod(0o444)

    assert status == 500, body[:400]
    assert headers["content-length"] == str(len(body))
