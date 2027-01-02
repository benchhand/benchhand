# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The receipt of each provider's last environment, as a plain doctor reads it (bead bhn-kv5q6). The CLI's own
regressions, a warm-up in one host and a plain doctor in another, are in ``packages/benchhand/tests/
test_cli_setup.py``; these cover what the receipt refuses to credit."""

from __future__ import annotations

import errno
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import ProviderManifest
from benchhand_core.providers.environments import record as record_module
from benchhand_core.providers.environments import store
from benchhand_core.providers.environments.builder import BuildRequest, EnvironmentBuilder, ResolvedBuild
from benchhand_core.providers.environments.key import EnvironmentKey, PinnedFileRef, pinned_files
from benchhand_core.providers.environments.record import (
    MAX_RECORD_BYTES,
    RECORDS_FOLDER,
    declared_inputs,
    record_path,
    recorded_environment,
    write_record,
)
from benchhand_core.providers.environments.store import (
    FILES_FOLDER,
    MARKER_FILE,
    environments_folder,
    write_marker,
)

KEY = EnvironmentKey("a" * 64)
DATA = b"the pinned bytes"
PIN = {"name": "data.bin", "url": "https://example.test/data.bin", "sha256": hashlib.sha256(DATA).hexdigest()}
STAMP = "2027-01-02T00:00:00Z"


def manifest(
    dependencies: tuple[str, ...] = ("synthpkg",),
    *,
    locked: bool = True,
    files: list[dict[str, str]] | None = None,
    program: str = "python",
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
            "command": [program, "provider.py"],
            "environment": environment,
            "needs": {"freecad": False, "chromium": False, "network": False},
        }
    )


def built(cache: Path, key: EnvironmentKey = KEY, *, data: bytes | None = None) -> Path:
    """A finished ``uv`` folder of ``key`` in ``cache`` with the least a launch needs: ``bin/python``, as ``uv venv``
    leaves it, the pinned ``data.bin`` with ``data``, and the marker, which a build writes last."""
    folder = environments_folder(cache) / key.digest
    (folder / "bin").mkdir(parents=True)
    (folder / "bin" / "python").write_bytes(b"#!/bin/sh\n")
    if data is not None:
        (folder / FILES_FOLDER).mkdir()
        (folder / FILES_FOLDER / "data.bin").write_bytes(data)
    write_marker(folder, key)
    return folder


def record(cache: Path, declared: ProviderManifest, key: EnvironmentKey = KEY) -> None:
    write_record(cache, "beta", key, declared_inputs(declared), pinned_files(declared))


def receipt(**members: Any) -> bytes:
    document = {"provider": "beta", "key": "a" * 64, "inputs": "b" * 64, "files": [], "at": STAMP, **members}
    return json.dumps(document).encode()


def place(cache: Path, content: bytes) -> None:
    path = record_path(cache, "beta")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_a_receipt_of_a_usable_folder_reads_built_with_when_and_whether_the_provider_is_locked(
    tmp_path: Path,
) -> None:
    built(tmp_path)
    for locked in (True, False):
        declared = manifest(locked=locked)
        record(tmp_path, declared)
        found = recorded_environment(tmp_path, declared)
        assert (found.state, found.locked, found.reason) == ("built", locked, None)
        assert found.at is not None and found.at.endswith("Z")


def test_a_receipt_whose_manifest_inputs_changed_reads_changed(tmp_path: Path) -> None:
    built(tmp_path)
    record(tmp_path, manifest())
    assert recorded_environment(tmp_path, manifest(("synthpkg", "other"))).state == "changed"


def test_a_manifest_that_adds_or_changes_a_pin_reads_changed_against_the_receipts_own_pins(
    tmp_path: Path,
) -> None:
    """Review of PR #1862: the folder was checked against the manifest's current pins, so a new or changed pin made
    an intact old build read not built. It is checked against the pins it was built with, then reads changed."""
    before = manifest(files=[PIN])
    built(tmp_path, data=DATA)
    record(tmp_path, before)
    added = manifest(files=[PIN, {**PIN, "name": "more.bin"}])
    changed = manifest(files=[{**PIN, "sha256": "d" * 64}])
    assert [recorded_environment(tmp_path, each).state for each in (before, added, changed)] == [
        "built",
        "changed",
        "changed",
    ]


def test_no_receipt_or_a_receipt_of_a_keyed_folder_removed_whole_reads_absent(tmp_path: Path) -> None:
    declared = manifest()
    assert recorded_environment(tmp_path, declared).state == "absent"
    folder = built(tmp_path)
    record(tmp_path, declared)
    for path in sorted(folder.rglob("*"), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()
    folder.rmdir()
    assert recorded_environment(tmp_path, declared).state == "absent"


@pytest.mark.parametrize(
    ("damage", "program", "reason"),
    [
        ("interpreter", "python", "the environment has no bin/python"),
        ("dangling", "python", "the environment has no bin/python"),
        ("program", "provider-run", "the environment has no bin/provider-run"),
        ("marker", "python", "the folder has no marker"),
    ],
    ids=["no-interpreter", "dangling-interpreter", "no-program", "no-marker"],
)
def test_a_folder_a_launch_wouldnt_use_reads_broken_with_why_and_is_left_as_it_is(
    tmp_path: Path, damage: str, program: str, reason: str
) -> None:
    """Review of PR #1862 (P1): a partial cache cleanup that removes ``bin/python`` or leaves its link dangling kept
    the marker, so the receipt read built while a launch refused. The launcher's own program check decides now."""
    declared = manifest(program=program)
    folder = built(tmp_path)
    record(tmp_path, declared)
    python = folder / "bin" / "python"
    if damage in ("interpreter", "dangling"):
        python.unlink()
    if damage == "dangling":
        python.symlink_to(tmp_path / "gone")
    if damage == "marker":
        (folder / MARKER_FILE).unlink()
    before = sorted(str(each) for each in tmp_path.rglob("*"))
    found = recorded_environment(tmp_path, declared)
    assert (found.state, found.reason) == ("broken", reason)
    assert sorted(str(each) for each in tmp_path.rglob("*")) == before  # nothing repaired or rewritten


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"not the pinned bytes", "the pinned file data.bin no longer hashes to its sha256"),
        (DATA + b"x" * 64, "the pinned file data.bin is larger than a download keeps"),
    ],
    ids=["changed-bytes", "over-the-cap"],
)
def test_a_pinned_file_that_changed_or_outgrew_the_download_cap_reads_broken(
    tmp_path: Path, data: bytes, reason: str
) -> None:
    declared = manifest(files=[PIN])
    built(tmp_path, data=data)
    record(tmp_path, declared)
    found = recorded_environment(tmp_path, declared, max_file_bytes=32)
    assert (found.state, found.reason) == ("broken", reason)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"{", "the provider's record isn't JSON with each member once"),
        (b"x" * (MAX_RECORD_BYTES + 1), f"the provider's record is larger than {MAX_RECORD_BYTES} bytes"),
        (receipt(provider="other"), "the provider's record isn't one this benchhand writes"),
        (receipt(key="../x"), "the provider's record isn't one this benchhand writes"),
        (receipt(key="a" * 64 + "\n"), "the provider's record isn't one this benchhand writes"),
        (receipt(at=STAMP + "\n"), "the provider's record isn't one this benchhand writes"),
        (receipt(extra=1), "the provider's record isn't one this benchhand writes"),
        (
            receipt()[:-1] + b', "key": "' + b"a" * 64 + b'"}',
            "the provider's record isn't JSON with each member once",
        ),
    ],
    ids=[
        "not-json",
        "oversize",
        "another-provider",
        "key-not-a-digest",
        "key-newline",
        "at-newline",
        "extra",
        "twice",
    ],
)
def test_a_receipt_that_isnt_one_reads_broken_with_its_reason(
    tmp_path: Path, content: bytes, reason: str
) -> None:
    built(tmp_path)
    place(tmp_path, content)
    found = recorded_environment(tmp_path, manifest())
    assert (found.state, found.reason) == ("broken", reason)


def test_a_link_in_the_receipts_place_is_not_followed(tmp_path: Path) -> None:
    built(tmp_path)
    target = tmp_path / "elsewhere.json"
    record(tmp_path, manifest())
    record_path(tmp_path, "beta").rename(target)
    record_path(tmp_path, "beta").symlink_to(target)
    found = recorded_environment(tmp_path, manifest())
    assert (found.state, found.reason) == ("broken", "the provider's record isn't a regular file")


def test_a_linked_records_folder_is_neither_read_nor_written_through(tmp_path: Path) -> None:
    """Review of PR #1862: an accidental link at ``env-records`` redirected a warm-up's writes outside the cache."""
    cache, elsewhere = tmp_path / "cache", tmp_path / "elsewhere"
    built(cache)
    elsewhere.mkdir()
    (cache / RECORDS_FOLDER).symlink_to(elsewhere)
    with pytest.raises(OSError, match="a link or not a folder"):
        record(cache, manifest())
    assert list(elsewhere.iterdir()) == []
    (elsewhere / "beta.json").write_bytes(receipt(inputs=declared_inputs(manifest())))
    found = recorded_environment(cache, manifest())
    assert (found.state, found.reason) == (
        "broken",
        f"the environment store's {RECORDS_FOLDER} isn't a folder",
    )


def test_a_receipt_or_marker_that_cant_be_read_reads_unreadable_not_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unavailable evidence is told apart from a missing or broken environment: an access error reads unreadable."""
    built(tmp_path)
    record(tmp_path, manifest())

    def denied(*_: object) -> bytes:
        raise PermissionError(errno.EACCES, "Permission denied")

    with monkeypatch.context() as patched:
        patched.setattr(record_module, "read_file_at", denied)
        found = recorded_environment(tmp_path, manifest())
    assert (found.state, found.reason) == (
        "unreadable",
        "the provider's record can't be read: Permission denied",
    )
    monkeypatch.setattr(store, "read_root_file", denied)
    found = recorded_environment(tmp_path, manifest())
    assert (found.state, found.reason) == ("unreadable", "the marker can't be read")


def test_a_write_leaves_no_temporary_file_and_replaces_the_receipt_whole(tmp_path: Path) -> None:
    files = (PinnedFileRef("data.bin", "f" * 64),)
    write_record(tmp_path, "beta", KEY, "d" * 64)
    write_record(tmp_path, "beta", EnvironmentKey("e" * 64), "d" * 64, files)
    assert [each.name for each in record_path(tmp_path, "beta").parent.iterdir()] == ["beta.json"]
    document = json.loads(record_path(tmp_path, "beta").read_text())
    assert (document["key"], document["files"]) == ("e" * 64, [{"name": "data.bin", "sha256": "f" * 64}])


def test_the_builder_hands_out_a_found_environment_when_its_receipt_cant_be_written(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The receipt is derivable: a write that fails is logged, and the environment is still handed out."""
    builder = EnvironmentBuilder("uv", tmp_path)
    built(tmp_path)
    (tmp_path / RECORDS_FOLDER).write_text("a file where the folder goes")
    request = BuildRequest("beta", ">=3.11", ("synthpkg",), inputs="d" * 64)
    resolved = ResolvedBuild(request, KEY, "", "python", ())
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        found = builder.found(resolved)
    assert found is not None and found.key == KEY
    assert "the environment record of provider beta can't be written" in caplog.text
