# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The file route gives a blob in bounded chunks, never whole (bead bhn-eqnlo; ADR-0026 bounded I/O).

The bytes come over HTTP from the real host. The bound is asserted on structure: each chunk the route reads from git
is at most the chunk size, and a file several chunks long takes several reads."""

from __future__ import annotations

import http.client
import threading
from collections.abc import Iterator

import pytest
from benchhand_core.preview import api_files
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from project.save_support import World, saved, world

pytestmark = pytest.mark.enable_socket

CHUNK = 4096
SIZE = CHUNK * 5 + 123
BIG = "".join(f"line {index:06d}\n" for index in range(SIZE // 12 + 1)).encode()[:SIZE]


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[World, int]]:
    project = world(tmp_path_factory.mktemp("stream"))
    (project.folder / "spec.md").write_bytes(BIG)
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


def test_a_file_larger_than_a_chunk_is_exact_and_read_in_bounded_chunks(
    project: tuple[World, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    sizes: list[int] = []
    real = api_files._blob_chunks

    def spy(*args: object) -> Iterator[bytes]:
        for chunk in real(*args):  # type: ignore[arg-type]
            sizes.append(len(chunk))
            yield chunk

    monkeypatch.setattr(api_files, "CHUNK_BYTES", CHUNK)
    monkeypatch.setattr(api_files, "_blob_chunks", spy)

    status, body, headers = _get(project[1], "/api/files/0.1.0/spec.md")

    assert status == 200, body[:400]
    assert body == BIG
    assert headers["content-length"] == str(SIZE)
    assert max(sizes) <= CHUNK
    assert len(sizes) >= SIZE // CHUNK + 1
    assert sum(sizes) == SIZE


def test_a_head_request_gives_the_length_and_reads_no_chunk(
    project: tuple[World, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[int] = []
    real = api_files._blob_chunks

    def spy(*args: object) -> Iterator[bytes]:
        for chunk in real(*args):  # type: ignore[arg-type]
            reads.append(len(chunk))
            yield chunk

    monkeypatch.setattr(api_files, "_blob_chunks", spy)

    status, body, headers = _get(project[1], "/api/files/0.1.0/spec.md", "HEAD")

    assert (status, body, headers["content-length"]) == (200, b"", str(SIZE))
    assert reads == []
