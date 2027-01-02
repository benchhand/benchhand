# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record of each provider's last environment, as a plain doctor reads it (bead bhn-kv5q6). The CLI's own
regressions, a warm-up in one host and a plain doctor in another, are in ``packages/benchhand/tests/
test_cli_setup.py``; these cover what the record refuses to credit."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import ProviderManifest
from benchhand_core.providers.environments.builder import BuildRequest, EnvironmentBuilder, ResolvedBuild
from benchhand_core.providers.environments.key import EnvironmentKey
from benchhand_core.providers.environments.record import (
    MAX_RECORD_BYTES,
    declared_inputs,
    record_path,
    recorded_environment,
    write_record,
)
from benchhand_core.providers.environments.store import FILES_FOLDER, environments_folder, write_marker

KEY = EnvironmentKey("a" * 64)
PINNED = "b" * 64


def manifest(
    dependencies: tuple[str, ...] = ("synthpkg",),
    *,
    locked: bool = True,
    files: list[dict[str, str]] | None = None,
) -> ProviderManifest:
    environment: dict[str, Any] = {
        "kind": "uv",
        "requires-python": ">=3.11",
        "dependencies": list(dependencies),
    }
    if files:
        environment["files"] = files
    if locked:
        environment["lock"] = {"path": "locks/requirements.txt", "sha256": "c" * 64}
    return ProviderManifest.model_validate(
        {
            "name": "beta",
            "version": "1.0.0",
            "protocol": {"min": 1, "max": 1},
            "kinds": ["solver"],
            "hooks": [{"kind": "solver", "id": "solve"}],
            "command": ["python", "provider.py"],
            "environment": environment,
            "needs": {"freecad": False, "chromium": False, "network": False},
        }
    )


def built(cache: Path, key: EnvironmentKey = KEY) -> Path:
    """A finished folder of ``key`` in ``cache``: its marker, as a build leaves it."""
    folder = environments_folder(cache) / key.digest
    folder.mkdir(parents=True)
    write_marker(folder, key)
    return folder


def test_a_record_of_a_finished_folder_reads_built_with_when_and_whether_the_provider_is_locked(
    tmp_path: Path,
) -> None:
    built(tmp_path)
    for locked in (True, False):
        declared = manifest(locked=locked)
        write_record(tmp_path, "beta", KEY, declared_inputs(declared))
        found = recorded_environment(tmp_path, declared)
        assert (found.state, found.locked) == ("built", locked)
        assert found.at is not None and found.at.endswith("Z")


def test_a_record_whose_manifest_inputs_changed_reads_changed(tmp_path: Path) -> None:
    built(tmp_path)
    write_record(tmp_path, "beta", KEY, declared_inputs(manifest()))
    assert recorded_environment(tmp_path, manifest(("synthpkg", "other"))).state == "changed"


def test_no_record_or_a_record_of_a_folder_gone_or_refused_reads_absent(tmp_path: Path) -> None:
    declared = manifest()
    assert recorded_environment(tmp_path, declared).state == "absent"
    write_record(tmp_path, "beta", KEY, declared_inputs(declared))
    assert recorded_environment(tmp_path, declared).state == "absent"  # the key's folder isn't there
    folder = environments_folder(tmp_path) / KEY.digest
    folder.mkdir(parents=True)
    assert (
        recorded_environment(tmp_path, declared).state == "absent"
    )  # a folder without its marker isn't finished


def test_a_folder_whose_pinned_file_changed_is_not_credited_from_its_record(tmp_path: Path) -> None:
    """The record credits a folder only as a launch would reuse it: each pinned file still hashes to its sha256."""
    declared = manifest(
        files=[{"name": "data.bin", "url": "https://example.test/data.bin", "sha256": PINNED}]
    )
    folder = built(tmp_path)
    (folder / FILES_FOLDER).mkdir()
    (folder / FILES_FOLDER / "data.bin").write_bytes(b"not the pinned bytes")
    write_record(tmp_path, "beta", KEY, declared_inputs(declared))
    assert recorded_environment(tmp_path, declared).state == "absent"


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"{", "the provider's record isn't JSON"),
        (b"x" * (MAX_RECORD_BYTES + 1), f"the provider's record is larger than {MAX_RECORD_BYTES} bytes"),
        (
            json.dumps(
                {"provider": "other", "key": "a" * 64, "inputs": "b" * 64, "at": "2027-01-02T00:00:00Z"}
            ).encode(),
            "the provider's record isn't one this benchhand writes",
        ),
        (
            json.dumps(
                {"provider": "beta", "key": "../x", "inputs": "b" * 64, "at": "2027-01-02T00:00:00Z"}
            ).encode(),
            "the provider's record isn't one this benchhand writes",
        ),
    ],
    ids=["not-json", "oversize", "another-provider", "key-not-a-digest"],
)
def test_a_record_that_isnt_one_reads_unreadable_with_its_reason(
    tmp_path: Path, content: bytes, reason: str
) -> None:
    path = record_path(tmp_path, "beta")
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    found = recorded_environment(tmp_path, manifest())
    assert (found.state, found.reason) == ("unreadable", reason)


def test_a_link_in_the_records_place_is_not_followed(tmp_path: Path) -> None:
    built(tmp_path)
    target = tmp_path / "elsewhere.json"
    write_record(tmp_path, "beta", KEY, declared_inputs(manifest()))
    record_path(tmp_path, "beta").rename(target)
    record_path(tmp_path, "beta").symlink_to(target)
    found = recorded_environment(tmp_path, manifest())
    assert (found.state, found.reason) == ("unreadable", "the provider's record isn't a regular file")


def test_a_write_leaves_no_temporary_file_and_replaces_the_record_whole(tmp_path: Path) -> None:
    write_record(tmp_path, "beta", KEY, "d" * 64)
    write_record(tmp_path, "beta", EnvironmentKey("e" * 64), "d" * 64)
    assert [each.name for each in record_path(tmp_path, "beta").parent.iterdir()] == ["beta.json"]
    assert json.loads(record_path(tmp_path, "beta").read_text())["key"] == "e" * 64


def test_the_builder_hands_out_a_found_environment_when_its_record_cant_be_written(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The record is derivable: a write that fails is logged, and the environment is still handed out."""
    builder = EnvironmentBuilder("uv", tmp_path)
    built(tmp_path)
    (tmp_path / "env-records").write_text("a file where the folder goes")
    request = BuildRequest("beta", ">=3.11", ("synthpkg",), inputs="d" * 64)
    resolved = ResolvedBuild(request, KEY, "", "python", ())
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        found = builder.found(resolved)
    assert found is not None and found.key == KEY
    assert "the environment record of provider beta can't be written" in caplog.text
