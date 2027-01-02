# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A save bounds the glob matches together (bead bhn-f0ap2), through the shipped registry and chain on the lamp.

``lib/**``, ``assets/**``, ``explorations/**`` and ``[source] extra`` each keep a cap on one file; together they are
bounded too, in files and in bytes. A save past either is ``save.source_too_large`` with the fix, before any file is
read, and nothing is saved. What a read of the project reads without a save stays tolerant.

About 1 s: one lamp save, 10,001 empty files, and sparse files that the save never reads, as its stat is enough."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project.capture import GLOB_SOURCE_CAP_BYTES, GLOB_SOURCE_MAX_FILES, SOURCE_CAP_BYTES
from benchhand_core.project.ulid import new_ulid
from project.save_support import saved, world

from api.test_build_tools import Server, make_server

CODE = "save.source_too_large"
BIG_FILES = GLOB_SOURCE_CAP_BYTES // SOURCE_CAP_BYTES + 1
"""Files of ``SOURCE_CAP_BYTES`` that together pass the bound: each is within its own cap."""


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    lamp = world(tmp_path, lamp=True)
    found = make_server(tmp_path, lamp, saved(lamp.save("the lamp")).version)
    try:
        yield found
    finally:
        found.close()


def _save(server: Server) -> dict[str, Any]:
    return server.call("version.save", {"op_id": new_ulid(), "message": "assets"})


def _versions(server: Server) -> list[str]:
    answer = server.call("version.list", {})
    assert answer["status"] == "ok", answer
    return [each["version"] for each in answer["payload"]["versions"]]


def test_a_save_past_the_bytes_of_the_glob_matches_is_refused_before_it_reads_any_and_keeps_no_version(
    server: Server,
) -> None:
    """bhn-f0ap2: eleven files of the per-file cap, each within it, are more than a save captures together. The
    sparse files are never read: the save refuses on their sizes, names the bound and the fix, and saves nothing;
    with the files removed it saves."""
    before = _versions(server)
    assets = server.folder / "assets" / "bulk"
    assets.mkdir(parents=True)
    for index in range(BIG_FILES):
        with (assets / f"model-{index:02}.bin").open("wb") as file:
            file.truncate(SOURCE_CAP_BYTES)

    refused = _save(server)

    assert refused["status"] == "error", refused
    [finding] = [each for each in refused["findings"] if each["code"] == CODE]
    assert f"{GLOB_SOURCE_CAP_BYTES:,} bytes" in finding["message"]
    assert "narrow [source] extra" in finding["action"]
    assert _versions(server) == before
    shutil.rmtree(assets)
    assert _save(server)["status"] == "ok"


def test_a_save_past_the_files_of_the_glob_matches_is_refused_and_one_at_the_bound_is_saved(
    server: Server,
) -> None:
    """bhn-f0ap2: a folder of assets holds one file more than a save captures together; at the bound it saves."""
    assets = server.folder / "assets" / "bulk"
    assets.mkdir(parents=True)
    for index in range(GLOB_SOURCE_MAX_FILES):
        (assets / f"{index:05}.txt").write_bytes(b"")
    assert _save(server)["status"] == "ok"
    (assets / "one-more.txt").write_bytes(b"")

    refused = _save(server)

    assert refused["status"] == "error", refused
    [finding] = [each for each in refused["findings"] if each["code"] == CODE]
    assert f"{GLOB_SOURCE_MAX_FILES + 1:,} files" in finding["message"]
    assert "narrow [source] extra" in finding["action"]
